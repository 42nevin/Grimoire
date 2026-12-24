//! Single-owner `LeaseNameLock` (`Mutex<LeasePhase>`) off-reactor lease staging/cleanup,
//! fresh-leader stale-lease recovery, and startup-only `0700` `quarantine/` isolation.

use std::ffi::{OsStr, OsString};
use std::fs;
use std::io::{self, Write};
use std::os::fd::{AsRawFd, OwnedFd, RawFd};
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde_json::{Value, json};
use tokio::sync::oneshot;

use crate::os;

pub const SCHEMA_VERSION: u64 = 1;
pub const LEASE_PREP_TIMEOUT_PREFIX: &str = "prep_timeout:";
const MAX_LEASE_READ_BYTES: usize = 64 * 1024;
const LEASE_WORKER_STACK: usize = 65_536;
const QUARANTINE_DIR_NAME: &str = "quarantine";

#[allow(dead_code)]
pub fn is_prep_timeout_err(err: &str) -> bool {
    err.starts_with(LEASE_PREP_TIMEOUT_PREFIX)
}

pub struct LeasePlan {
    pub lease_dir: PathBuf,
    pub tmp_name: OsString,
    pub final_name: OsString,
}

struct LeaseCustody {
    dir_fd: OwnedFd,
    lock_fd: OwnedFd,
    identity: Option<(u64, u64)>,
    published: bool,
}

impl LeaseCustody {
    fn resolve_identity(&mut self) -> io::Result<(u64, u64)> {
        if let Some(pair) = self.identity {
            return Ok(pair);
        }
        let st = os::fstat(self.lock_fd.as_raw_fd())?;
        self.identity = Some((st.dev, st.ino));
        Ok((st.dev, st.ino))
    }
}

enum LeasePhase {
    Init,
    Active(LeaseCustody),
    SealedAborted(Option<LeaseCustody>),
    Cleaned,
}

pub struct LeaseShared {
    pub plan: LeasePlan,
    never_grant: AtomicBool,
    child_stopped: AtomicBool,
    name_lock: Mutex<LeasePhase>,
    #[cfg(test)]
    inject_unlink_eio_once: AtomicBool,
}

fn unlink_verified_locked(
    dir_fd: RawFd,
    name: &OsStr,
    expected_dev: u64,
    expected_ino: u64,
    #[cfg(test)] inject_eio: Option<&AtomicBool>,
) -> io::Result<()> {
    match os::fstatat_nofollow(dir_fd, name) {
        Ok(cur) if cur.dev == expected_dev && cur.ino == expected_ino => {
            #[cfg(test)]
            if inject_eio.is_some_and(|flag| flag.swap(false, Ordering::SeqCst)) {
                return Err(io::Error::from_raw_os_error(libc::EIO));
            }
            match os::unlinkat(dir_fd, name) {
                Ok(()) => Ok(()),
                Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
                Err(e) => Err(e),
            }
        }
        Ok(_) => Err(io::Error::other("lease_identity_changed_on_unlink")),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
    }
}

impl LeaseShared {
    #[cfg(test)]
    pub fn inject_unlink_eio_once(&self) {
        self.inject_unlink_eio_once.store(true, Ordering::SeqCst);
    }

    fn unlink_custody_locked(&self, c: &mut LeaseCustody, check_both: bool) -> io::Result<()> {
        let (dev, ino) = c.resolve_identity()?;
        let names = if c.published {
            [&self.plan.final_name, &self.plan.tmp_name]
        } else {
            [&self.plan.tmp_name, &self.plan.final_name]
        };
        let count = if check_both { 2 } else { 1 };
        let mut res = Ok(());
        for name in &names[..count] {
            let r = unlink_verified_locked(
                c.dir_fd.as_raw_fd(),
                name,
                dev,
                ino,
                #[cfg(test)]
                Some(&self.inject_unlink_eio_once),
            );
            res = res.and(r);
        }
        res
    }

    /// Unified off-reactor retirement under `name_lock` for normal (`abort = false`) and abort
    /// (`abort = true`) cleanup. Unlinks only verified owned inodes while `lock_fd` stays locked,
    /// explicitly unlocks before closing on confirmed cleanup, and retains lock on uncertainty.
    pub fn retire_off_reactor(&self, abort: bool) -> io::Result<()> {
        if abort {
            self.never_grant.store(true, Ordering::SeqCst);
        }
        let stopped = !abort || self.child_stopped.load(Ordering::SeqCst);
        let mut g = self.name_lock.lock().expect("lease name_lock");
        let cur = std::mem::replace(&mut *g, LeasePhase::Init);
        let (mut custody, retain_active) = match cur {
            LeasePhase::Cleaned => {
                *g = LeasePhase::Cleaned;
                return Ok(());
            }
            LeasePhase::Active(c) if abort || c.published => (Some(c), !abort),
            LeasePhase::SealedAborted(opt) if abort => (opt, false),
            LeasePhase::Init if abort => (None, false),
            other => {
                *g = other;
                return Ok(());
            }
        };
        if !stopped {
            *g = LeasePhase::SealedAborted(custody);
            return Err(io::Error::other(
                "child stop unconfirmed; retaining lease lock",
            ));
        }
        let Some(ref mut c) = custody else {
            *g = LeasePhase::SealedAborted(None);
            return Ok(());
        };
        match self.unlink_custody_locked(c, abort) {
            Ok(()) => {
                *g = LeasePhase::Cleaned;
                let _ = os::flock_unlock(c.lock_fd.as_raw_fd());
                drop(custody);
                Ok(())
            }
            Err(e) => {
                *g = if retain_active {
                    LeasePhase::Active(custody.expect("checked"))
                } else {
                    LeasePhase::SealedAborted(custody)
                };
                Err(e)
            }
        }
    }

    fn dispatch_retire(self: &Arc<Self>, abort: bool) -> oneshot::Receiver<io::Result<()>> {
        let shared = Arc::clone(self);
        let (tx, rx) = oneshot::channel();
        let _ = std::thread::Builder::new()
            .name("hx-settle-io".to_owned())
            .stack_size(LEASE_WORKER_STACK)
            .spawn(move || {
                let _ = tx.send(shared.retire_off_reactor(abort));
            });
        rx
    }
}

pub struct LeaseHandle {
    shared: Arc<LeaseShared>,
}

impl LeaseHandle {
    #[allow(dead_code)]
    pub fn lease_name(&self) -> &OsStr {
        &self.shared.plan.final_name
    }

    pub fn dispatch_off_reactor_unlink(&self) -> oneshot::Receiver<io::Result<()>> {
        self.shared.dispatch_retire(false)
    }
}

pub struct PendingLease {
    pub shared: Arc<LeaseShared>,
    pub rx: oneshot::Receiver<Result<LeaseHandle, String>>,
}

impl PendingLease {
    pub fn mark_aborted(&self) {
        self.shared.never_grant.store(true, Ordering::SeqCst);
    }

    pub fn signal_child_stopped(&self) {
        self.shared.child_stopped.store(true, Ordering::SeqCst);
    }

    pub fn dispatch_off_reactor_abort_cleanup(&self) -> oneshot::Receiver<io::Result<()>> {
        self.shared.dispatch_retire(true)
    }
}

#[cfg(test)]
#[derive(Default)]
struct LeaseStageTestHooks {
    after_tmp_open_before_flock: Option<Arc<dyn Fn() + Send + Sync>>,
    after_openat_before_write: Option<Arc<dyn Fn() + Send + Sync>>,
    after_write_before_name_lock: Option<Arc<dyn Fn() + Send + Sync>>,
    mid_dir_fsync_after_rename: Option<Arc<dyn Fn() + Send + Sync>>,
    fail_flock_eio: bool,
    fail_writer_clone_emfile: bool,
    fail_dir_fsync_eio: bool,
    skip_initial_fstat: bool,
}

#[cfg(test)]
std::thread_local! {
    static NEXT_STAGE_HOOKS: std::cell::RefCell<LeaseStageTestHooks> =
        std::cell::RefCell::new(LeaseStageTestHooks::default());
}

#[cfg(test)]
pub fn spawn_lease_stager(
    lease_dir: PathBuf,
    wrapper_pid: i32,
    child_pid: i32,
    command: Vec<OsString>,
) -> PendingLease {
    spawn_lease_stager_until(
        lease_dir,
        wrapper_pid,
        child_pid,
        command,
        Instant::now() + Duration::from_secs(5),
    )
}

pub fn spawn_lease_stager_until(
    lease_dir: PathBuf,
    wrapper_pid: i32,
    child_pid: i32,
    command: Vec<OsString>,
    prep_deadline: Instant,
) -> PendingLease {
    #[cfg(test)]
    let hooks = NEXT_STAGE_HOOKS.with(|c| c.take());
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or(Duration::ZERO)
        .as_nanos();
    let stem = format!("{nanos}-{wrapper_pid}-{}", os::random_hex(8));
    let shared = Arc::new(LeaseShared {
        plan: LeasePlan {
            lease_dir,
            tmp_name: OsString::from(format!(".{stem}.tmp")),
            final_name: OsString::from(format!("{stem}.lease.json")),
        },
        never_grant: AtomicBool::new(false),
        child_stopped: AtomicBool::new(false),
        name_lock: Mutex::new(LeasePhase::Init),
        #[cfg(test)]
        inject_unlink_eio_once: AtomicBool::new(false),
    });
    let (tx, rx) = oneshot::channel();
    let shared_clone = Arc::clone(&shared);
    let _ = std::thread::Builder::new()
        .name("hx-lease".to_owned())
        .stack_size(LEASE_WORKER_STACK)
        .spawn(move || {
            let res = run_lease_stage(
                &shared_clone,
                wrapper_pid,
                child_pid,
                &command,
                prep_deadline,
                #[cfg(test)]
                hooks,
            );
            let _ = tx.send(res);
        });
    PendingLease { shared, rx }
}

fn run_lease_stage(
    shared: &Arc<LeaseShared>,
    wrapper_pid: i32,
    child_pid: i32,
    command: &[OsString],
    prep_deadline: Instant,
    #[cfg(test)] mut hooks: LeaseStageTestHooks,
) -> Result<LeaseHandle, String> {
    if shared.never_grant.load(Ordering::SeqCst) {
        return Err("lease staging aborted before identity verification".to_owned());
    }
    if child_pid <= 1 {
        return Err("refusing lease for invalid child_pid <= 1".to_owned());
    }
    let boot_id = os::capture_boot_id()
        .filter(|b| !b.trim().is_empty())
        .ok_or_else(|| "boot_id unavailable; refusing unverified lease publication".to_owned())?;
    let my_uid = os::geteuid();

    let leader = loop {
        if shared.never_grant.load(Ordering::SeqCst) {
            return Err("lease staging aborted before identity verification".to_owned());
        }
        match os::process_identity(child_pid) {
            Some(id) if id.is_zombie => {
                return Err("child exited before lease identity verification".to_owned());
            }
            Some(id) if id.pgid == child_pid && id.uid == my_uid && id.birth_us > 0 => break id,
            _ if !matches!(os::waitid_nowait(child_pid), Ok(None)) => {
                return Err("child exited before lease identity verification".to_owned());
            }
            _ => {}
        }
        if Instant::now() >= prep_deadline {
            return Err(format!(
                "{LEASE_PREP_TIMEOUT_PREFIX} leader PGID/UID/birth unverified before prep deadline"
            ));
        }
        std::thread::sleep(Duration::from_micros(200));
    };

    os::mkdir_p_mode_700(&shared.plan.lease_dir).map_err(|e| format!("lease mkdir failed: {e}"))?;
    let dir_fd = os::open_private_dir_nofollow(&shared.plan.lease_dir)
        .map_err(|e| format!("lease open_private_dir failed: {e}"))?;

    // Enroll pinned locked FD + dir_fd under name_lock immediately after flock, before fstat/dup.
    let (writer_fd, dir_fd_for_write) = {
        let mut g = shared.name_lock.lock().expect("lease name_lock");
        if matches!(*g, LeasePhase::SealedAborted(_) | LeasePhase::Cleaned)
            || shared.never_grant.load(Ordering::SeqCst)
        {
            return Err("lease staging aborted before temp create".to_owned());
        }
        let tmp_fd = os::openat_nofollow(
            dir_fd.as_raw_fd(),
            &shared.plan.tmp_name,
            libc::O_CREAT | libc::O_RDWR | libc::O_EXCL,
            0o600,
        )
        .map_err(|e| format!("lease tmp openat failed: {e}"))?;
        #[cfg(test)]
        if let Some(h) = hooks.after_tmp_open_before_flock.take() {
            h();
        }
        #[cfg(test)]
        let flock_res = if hooks.fail_flock_eio {
            Err(io::Error::from_raw_os_error(libc::EIO))
        } else {
            os::flock_ex_nb(tmp_fd.as_raw_fd())
        };
        #[cfg(not(test))]
        let flock_res = os::flock_ex_nb(tmp_fd.as_raw_fd());
        let locked = flock_res.map_err(|e| format!("lease flock failed: {e}"));
        if !matches!(locked, Ok(true)) {
            if let Ok(st) = os::fstat(tmp_fd.as_raw_fd()) {
                let _ = unlink_verified_locked(
                    dir_fd.as_raw_fd(),
                    &shared.plan.tmp_name,
                    st.dev,
                    st.ino,
                    #[cfg(test)]
                    None,
                );
            }
            return Err(locked
                .err()
                .unwrap_or_else(|| "lease flock returned EWOULDBLOCK on fresh temp file".into()));
        }
        *g = LeasePhase::Active(LeaseCustody {
            dir_fd,
            lock_fd: tmp_fd,
            identity: None,
            published: false,
        });
        let LeasePhase::Active(ref mut c) = *g else {
            unreachable!()
        };
        #[cfg(test)]
        let do_fstat = !hooks.skip_initial_fstat;
        #[cfg(not(test))]
        let do_fstat = true;
        if do_fstat && let Ok(st) = os::fstat(c.lock_fd.as_raw_fd()) {
            c.identity = Some((st.dev, st.ino));
        }
        #[cfg(test)]
        if hooks.fail_writer_clone_emfile {
            return Err(format!(
                "lease writer clone failed: {}",
                io::Error::from_raw_os_error(libc::EMFILE)
            ));
        }
        let writer_fd = c
            .lock_fd
            .try_clone()
            .map_err(|e| format!("lease writer clone failed: {e}"))?;
        let dir_fd_for_write = c
            .dir_fd
            .try_clone()
            .map_err(|e| format!("lease dir_fd clone failed: {e}"))?;
        (writer_fd, dir_fd_for_write)
    };

    #[cfg(test)]
    if let Some(h) = hooks.after_openat_before_write.take() {
        h();
    }

    let payload = lease_line(
        json!({
            "schema_version": SCHEMA_VERSION,
            "boot_id": boot_id,
            "wrapper_pid": wrapper_pid,
            "child_pid": child_pid,
            "pgid": child_pid,
            "uid": leader.uid,
            "leader_birth_us": leader.birth_us,
            "child_lstart_utc": os::format_lstart_utc(leader.start_sec),
            "command": [],
            "started_at_utc": os::utc_iso8601_now(),
        }),
        command,
    )?;

    os::write_all_raw(writer_fd.as_raw_fd(), &payload)
        .and_then(|()| os::fsync_fd(writer_fd.as_raw_fd()))
        .map_err(|e| format!("lease write/fsync failed: {e}"))?;
    drop(writer_fd);

    #[cfg(feature = "fault-inject")]
    if let Ok(raw) = std::env::var("HEADLESS_TEST_LEASE_STALL_MS")
        && let Ok(ms) = raw.trim().parse::<u64>()
        && ms > 0
    {
        std::thread::sleep(Duration::from_millis(ms));
    }

    #[cfg(test)]
    if let Some(h) = hooks.after_write_before_name_lock.take() {
        h();
    }

    {
        let mut g = shared.name_lock.lock().expect("lease name_lock");
        if shared.never_grant.load(Ordering::SeqCst) {
            return Err("lease staging aborted before renameat_noreplace".to_owned());
        }
        match *g {
            LeasePhase::Active(ref mut c) if !c.published => {
                let (dev, ino) = c
                    .resolve_identity()
                    .map_err(|e| format!("lease lock fstat failed: {e}"))?;
                let cur = os::fstatat_nofollow(c.dir_fd.as_raw_fd(), &shared.plan.tmp_name)
                    .map_err(|e| format!("lease stage stat failed: {e}"))?;
                if !cur.is_reg() || cur.dev != dev || cur.ino != ino {
                    return Err("lease stage inode mismatch before publish".to_owned());
                }
                os::renameat_noreplace(
                    c.dir_fd.as_raw_fd(),
                    &shared.plan.tmp_name,
                    c.dir_fd.as_raw_fd(),
                    &shared.plan.final_name,
                )
                .map_err(|e| format!("lease renameat_noreplace failed: {e}"))?;
                c.published = true;
            }
            _ => return Err("lease staging aborted before commit lock".to_owned()),
        }
    }

    #[cfg(test)]
    if let Some(h) = hooks.mid_dir_fsync_after_rename.take() {
        h();
    }

    #[cfg(test)]
    if hooks.fail_dir_fsync_eio {
        return Err(format!(
            "lease dir fsync failed: {}",
            io::Error::from_raw_os_error(libc::EIO)
        ));
    }
    os::fsync_fd(dir_fd_for_write.as_raw_fd())
        .map_err(|e| format!("lease dir fsync failed: {e}"))?;
    drop(dir_fd_for_write);
    if shared.never_grant.load(Ordering::SeqCst) {
        return Err("lease staging aborted during dir fsync".to_owned());
    }
    Ok(LeaseHandle {
        shared: Arc::clone(shared),
    })
}

/// Serialize compact lease JSON + LF strictly bounded to `<= MAX_LEASE_READ_BYTES` (`65_536 B`).
pub(crate) fn lease_line(mut identity: Value, argv: &[OsString]) -> Result<Vec<u8>, String> {
    let Some(obj) = identity.as_object_mut() else {
        return Err("lease identity must be a JSON object".to_owned());
    };
    obj.insert("command".to_owned(), json!([]));
    let base_bytes = serde_json::to_vec(&identity)
        .map_err(|e| format!("serialize base lease identity failed: {e}"))?;
    let Some(mut remaining) = MAX_LEASE_READ_BYTES.checked_sub(base_bytes.len().saturating_add(1))
    else {
        return Err("lease identity alone exceeds 64 KiB cap".to_owned());
    };

    let mut collected = Vec::with_capacity(argv.len());
    let mut fits = true;
    for (idx, raw_arg) in argv.iter().enumerate() {
        let sep = usize::from(idx > 0);
        let lossy = raw_arg.to_string_lossy();
        let need = if lossy.len().saturating_add(2 + sep) > remaining {
            usize::MAX
        } else {
            serde_json::to_string(lossy.as_ref())
                .map_err(|e| format!("serialize command arg failed: {e}"))?
                .len()
                .saturating_add(sep)
        };
        if need > remaining {
            fits = false;
            break;
        }
        remaining -= need;
        collected.push(lossy.into_owned());
    }
    if fits && !collected.is_empty() {
        identity["command"] = json!(collected);
    }

    let mut line =
        serde_json::to_vec(&identity).map_err(|e| format!("serialize lease failed: {e}"))?;
    line.push(b'\n');
    if line.len() > MAX_LEASE_READ_BYTES {
        return Err("serialized lease exceeds 64 KiB cap".to_owned());
    }
    Ok(line)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum ReadLeaseError {
    TooLarge,
    Io,
}

pub(crate) fn read_all_fd(fd: RawFd) -> Result<Vec<u8>, ReadLeaseError> {
    let mut out = Vec::new();
    let mut chunk = [0u8; 8192];
    loop {
        match os::read_raw(fd, &mut chunk) {
            Ok(0) => return Ok(out),
            Ok(n) => {
                if out.len().saturating_add(n) > MAX_LEASE_READ_BYTES {
                    return Err(ReadLeaseError::TooLarge);
                }
                out.extend_from_slice(&chunk[..n]);
            }
            Err(_) => return Err(ReadLeaseError::Io),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum LeaderCheck {
    Matched,
    Absent,
    Zombie,
    Mismatch(&'static str),
}

fn verify_live_leader(
    pgid: i32,
    expected_uid: u32,
    expected_birth_us: u64,
    identity_fn: &mut dyn FnMut(i32) -> Option<os::ProcessIdentity>,
) -> LeaderCheck {
    match identity_fn(pgid) {
        None => LeaderCheck::Absent,
        Some(l) if l.is_zombie => LeaderCheck::Zombie,
        Some(l) if l.uid != expected_uid => LeaderCheck::Mismatch("uid_mismatch"),
        Some(l) if l.pgid != pgid => LeaderCheck::Mismatch("unverified_group_identity"),
        Some(l) if l.birth_us != expected_birth_us => LeaderCheck::Mismatch("birth_mismatch"),
        Some(_) => LeaderCheck::Matched,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum ReapGraceResult {
    EmptiedDuringGrace,
    EmptiedAfterSigkill,
    AbortedLeaderLost,
    AbortedPidReused,
    StillAliveUnverified,
}

fn wait_pgid_empty(
    pgid: i32,
    timeout: Duration,
    list_pgid_fn: &mut dyn FnMut(i32) -> Vec<i32>,
) -> bool {
    let is_empty = |f: &mut dyn FnMut(i32) -> Vec<i32>| !os::pgid_alive(pgid) && f(pgid).is_empty();
    if let Some(deadline) = Instant::now().checked_add(timeout) {
        while !is_empty(list_pgid_fn) {
            if Instant::now() >= deadline {
                break;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
    }
    is_empty(list_pgid_fn)
}

/// Escalate a freshly verified PGID (`SIGTERM`, poll up to `--kill-grace`, re-verify the exact
/// same live non-zombie leader predicate before `SIGKILL`; zero member-snapshot substitute).
pub(crate) fn kill_pgid_with_grace_verified(
    pgid: i32,
    expected_uid: u32,
    expected_leader_birth_us: u64,
    kill_grace_s: f64,
    list_pgid_fn: &mut dyn FnMut(i32) -> Vec<i32>,
    identity_fn: &mut dyn FnMut(i32) -> Option<os::ProcessIdentity>,
    kill_pgid_fn: &mut dyn FnMut(i32, i32) -> io::Result<()>,
) -> ReapGraceResult {
    let _ = kill_pgid_fn(pgid, libc::SIGTERM);
    let grace = Duration::try_from_secs_f64(kill_grace_s.max(0.0))
        .unwrap_or_else(|_| Duration::from_millis(250));
    if wait_pgid_empty(pgid, grace, list_pgid_fn) {
        return ReapGraceResult::EmptiedDuringGrace;
    }
    match verify_live_leader(pgid, expected_uid, expected_leader_birth_us, identity_fn) {
        LeaderCheck::Matched => {}
        LeaderCheck::Absent | LeaderCheck::Zombie => return ReapGraceResult::AbortedLeaderLost,
        LeaderCheck::Mismatch(_) => return ReapGraceResult::AbortedPidReused,
    }
    let _ = kill_pgid_fn(pgid, libc::SIGKILL);
    if wait_pgid_empty(pgid, Duration::from_millis(500), list_pgid_fn) {
        ReapGraceResult::EmptiedAfterSigkill
    } else {
        ReapGraceResult::StillAliveUnverified
    }
}

#[cfg(target_os = "macos")]
fn reap_pgid_candidates(pgid: i32) -> Vec<i32> {
    os::list_pgid_candidates(pgid)
}
#[cfg(target_os = "linux")]
fn reap_pgid_candidates(_: i32) -> Vec<i32> {
    Vec::new()
}

fn pid_positively_absent(pid: i32) -> bool {
    os::kill_child(pid, 0).is_err_and(|e| e.raw_os_error() == Some(libc::ESRCH))
}

fn pgid_owned_alive(pgid: i32) -> bool {
    os::kill_pgid(pgid, 0).is_ok()
}

fn reap_summary(reaped: Vec<Value>, active: Vec<Value>, unresolved: Vec<Value>) -> (Value, i32) {
    let rc = i32::from(!unresolved.is_empty());
    (
        json!({"schema_version": SCHEMA_VERSION, "reaped": reaped, "active": active, "skipped_recycled": [], "unresolved": unresolved}),
        rc,
    )
}

#[cfg(test)]
std::thread_local! {
    static INJECT_QUARANTINE_SYNC_EIO: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

fn quarantine_locked_lease(
    dir_fd: RawFd,
    name: &OsStr,
    expected_dev: u64,
    expected_ino: u64,
    my_uid: u32,
) -> Result<(), &'static str> {
    let q_name = OsStr::new(QUARANTINE_DIR_NAME);
    let created = match os::mkdirat_mode(dir_fd, q_name, 0o700) {
        Ok(()) => true,
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => false,
        Err(_) => return Err("quarantine_dir_failed"),
    };
    let q_fd = os::openat_dir_nofollow(dir_fd, q_name).map_err(|_| "quarantine_dir_failed")?;
    let q_st = os::fstat(q_fd.as_raw_fd()).map_err(|_| "quarantine_dir_failed")?;
    if !q_st.is_dir() || q_st.uid != my_uid {
        return Err("quarantine_dir_failed");
    }
    if created {
        os::fchmod_fd(q_fd.as_raw_fd(), 0o700).map_err(|_| "quarantine_dir_failed")?;
    } else if (q_st.mode & 0o777) != 0o700 {
        return Err("quarantine_dir_insecure");
    }
    match os::fstatat_nofollow(dir_fd, name) {
        Ok(cur) if cur.dev == expected_dev && cur.ino == expected_ino => {}
        Ok(_) => return Err("lease_identity_changed_on_quarantine"),
        Err(_) => return Err("quarantine_move_failed"),
    }
    match os::renameat_noreplace(dir_fd, name, q_fd.as_raw_fd(), name) {
        Ok(()) => {
            #[cfg(test)]
            if INJECT_QUARANTINE_SYNC_EIO.with(|c| c.replace(false)) {
                return Err("quarantine_sync_failed");
            }
            os::fsync_fd(q_fd.as_raw_fd())
                .and_then(|()| os::fsync_fd(dir_fd))
                .map_err(|_| "quarantine_sync_failed")
        }
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => Err("quarantine_collision"),
        Err(_) => Err("quarantine_move_failed"),
    }
}

fn scan_quarantine_entries(dir_fd: RawFd, unresolved: &mut Vec<Value>) {
    let mut q_names = match os::openat_dir_nofollow(dir_fd, OsStr::new(QUARANTINE_DIR_NAME)) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => return,
        res => match res.and_then(|q_fd| os::dir_names(&q_fd)) {
            Ok(names) => names,
            Err(_) => {
                unresolved
                    .push(json!({"lease": QUARANTINE_DIR_NAME, "reason": "quarantine_unreadable"}));
                return;
            }
        },
    };
    q_names.sort();
    for q_name in q_names {
        unresolved.push(json!({
            "lease": format!("{QUARANTINE_DIR_NAME}/{}", q_name.to_string_lossy()),
            "reason": "quarantined",
        }));
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ReapMode {
    Explicit,
    Startup,
}

struct FlockUnlockGuard(RawFd);
impl Drop for FlockUnlockGuard {
    fn drop(&mut self) {
        let _ = os::flock_unlock(self.0);
    }
}

struct ParsedLease<'a> {
    boot_id: &'a str,
    pgid: i32,
    uid: u32,
    birth_us: u64,
    explicit_leader: bool,
}

fn parse_lease_record(val: &Value) -> Result<ParsedLease<'_>, (Option<Value>, &'static str)> {
    let obj = val.as_object().ok_or((None, "invalid_schema"))?;
    let schema_exact = match obj.get("schema_version") {
        Some(sv) if sv.as_u64() == Some(SCHEMA_VERSION) => true,
        Some(_) => return Err((None, "invalid_schema")),
        None => false,
    };
    let boot_id = obj
        .get("boot_id")
        .and_then(Value::as_str)
        .filter(|b| !b.trim().is_empty());
    let pgid = obj
        .get("pgid")
        .and_then(Value::as_i64)
        .filter(|&p| p > 1 && p <= i64::from(i32::MAX))
        .map(|p| p as i32);
    let birth_us = obj
        .get("leader_birth_us")
        .and_then(Value::as_u64)
        .filter(|&b| b > 0);
    let uid = obj
        .get("uid")
        .and_then(Value::as_u64)
        .filter(|&u| u <= u64::from(u32::MAX))
        .map(|u| u as u32);
    let (Some(boot_id), Some(pgid), Some(birth_us), Some(uid)) = (boot_id, pgid, birth_us, uid)
    else {
        return Err((
            Some(obj.get("pgid").cloned().unwrap_or(Value::Null)),
            "missing_or_invalid_identity",
        ));
    };
    let child_pid = obj.get("child_pid");
    if child_pid.is_some_and(|v| v.as_i64() != Some(i64::from(pgid))) {
        return Err((Some(json!(pgid)), "missing_or_invalid_identity"));
    }
    Ok(ParsedLease {
        boot_id,
        pgid,
        uid,
        birth_us,
        explicit_leader: schema_exact && child_pid.and_then(Value::as_i64) == Some(i64::from(pgid)),
    })
}

struct ReapOps<'a> {
    list_pgid: &'a mut dyn FnMut(i32) -> Vec<i32>,
    identity: &'a mut dyn FnMut(i32) -> Option<os::ProcessIdentity>,
    kill_pgid: &'a mut dyn FnMut(i32, i32) -> io::Result<()>,
    pid_absent: &'a mut dyn FnMut(i32) -> bool,
    pgid_owned: &'a mut dyn FnMut(i32) -> bool,
}

enum EntryOutcome {
    Skip,
    Active,
    Reaped { pgid: i32, live: bool },
    Unresolved(Option<Value>, &'static str),
}

fn open_and_lock_regular(dir_fd: RawFd, name: &OsStr) -> Result<(OwnedFd, u64, u64), EntryOutcome> {
    let check_reg = |r: io::Result<os::FileStat>, allow_not_found: bool| match r {
        Ok(st) if st.is_reg() => Ok(st),
        Ok(_) => Err(EntryOutcome::Unresolved(None, "non_regular_lease_file")),
        Err(e) if allow_not_found && e.kind() == io::ErrorKind::NotFound => Err(EntryOutcome::Skip),
        Err(_) => Err(EntryOutcome::Unresolved(None, "corrupt_or_unreadable")),
    };
    check_reg(os::fstatat_nofollow(dir_fd, name), true)?;
    let fd = match os::openat_nofollow(dir_fd, name, libc::O_RDONLY | libc::O_NONBLOCK, 0) {
        Ok(f) => f,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(EntryOutcome::Skip),
        Err(e) if e.raw_os_error() == Some(libc::ELOOP) => {
            return Err(EntryOutcome::Unresolved(None, "non_regular_lease_file"));
        }
        Err(_) => return Err(EntryOutcome::Unresolved(None, "corrupt_or_unreadable")),
    };
    check_reg(os::fstat(fd.as_raw_fd()), false)?;
    match os::flock_ex_nb(fd.as_raw_fd()) {
        Ok(false) => return Err(EntryOutcome::Active),
        Err(_) => return Err(EntryOutcome::Unresolved(None, "corrupt_or_unreadable")),
        Ok(true) => {}
    }
    match check_reg(os::fstat(fd.as_raw_fd()), false) {
        Ok(st) if st.nlink > 0 => Ok((fd, st.dev, st.ino)),
        other => {
            let _ = os::flock_unlock(fd.as_raw_fd());
            Err(other.err().unwrap_or(EntryOutcome::Skip))
        }
    }
}

fn reap_one_entry(
    dir_fd: RawFd,
    name: &OsStr,
    host_boot_id: Option<&str>,
    my_uid: u32,
    kill_grace: f64,
    mode: ReapMode,
    ops: &mut ReapOps<'_>,
) -> EntryOutcome {
    let (fd, locked_dev, locked_ino) = match open_and_lock_regular(dir_fd, name) {
        Ok(v) => v,
        Err(outcome) => return outcome,
    };
    let _flock_guard = FlockUnlockGuard(fd.as_raw_fd());

    let Some(val) = read_all_fd(fd.as_raw_fd())
        .ok()
        .and_then(|raw| std::str::from_utf8(&raw).ok().map(str::to_owned))
        .and_then(|txt| serde_json::from_str::<Value>(&txt).ok())
    else {
        return EntryOutcome::Unresolved(None, "corrupt_or_unreadable");
    };
    let rec = match parse_lease_record(&val) {
        Ok(r) => r,
        Err((pg, reason)) => return EntryOutcome::Unresolved(pg, reason),
    };
    let pg = Some(json!(rec.pgid));
    let Some(cur_boot) = host_boot_id else {
        return EntryOutcome::Unresolved(pg, "boot_id_unavailable");
    };
    if rec.boot_id != cur_boot {
        return EntryOutcome::Unresolved(pg, "different_boot");
    }
    if rec.uid != my_uid {
        return EntryOutcome::Unresolved(pg, "uid_mismatch");
    }

    let alive = !(ops.list_pgid)(rec.pgid).is_empty() || os::pgid_alive(rec.pgid);
    if alive {
        match verify_live_leader(rec.pgid, my_uid, rec.birth_us, ops.identity) {
            LeaderCheck::Matched => {}
            LeaderCheck::Absent => {
                if mode == ReapMode::Startup
                    && rec.explicit_leader
                    && (ops.pid_absent)(rec.pgid)
                    && (ops.pgid_owned)(rec.pgid)
                {
                    return match quarantine_locked_lease(
                        dir_fd, name, locked_dev, locked_ino, my_uid,
                    ) {
                        Ok(()) => EntryOutcome::Skip,
                        Err(reason) => EntryOutcome::Unresolved(pg, reason),
                    };
                }
                return EntryOutcome::Unresolved(pg, "unverified_group_identity");
            }
            LeaderCheck::Zombie => return EntryOutcome::Unresolved(pg, "zombie_leader_identity"),
            LeaderCheck::Mismatch(reason) => return EntryOutcome::Unresolved(pg, reason),
        }

        match kill_pgid_with_grace_verified(
            rec.pgid,
            my_uid,
            rec.birth_us,
            kill_grace,
            ops.list_pgid,
            ops.identity,
            ops.kill_pgid,
        ) {
            ReapGraceResult::EmptiedDuringGrace | ReapGraceResult::EmptiedAfterSigkill => {}
            ReapGraceResult::AbortedLeaderLost => {
                return EntryOutcome::Unresolved(pg, "mid_grace_leader_lost");
            }
            ReapGraceResult::AbortedPidReused => {
                return EntryOutcome::Unresolved(pg, "mid_grace_pid_reuse_detected");
            }
            ReapGraceResult::StillAliveUnverified => {
                return EntryOutcome::Unresolved(pg, "reap_unverified_or_alive");
            }
        }
    }

    match unlink_verified_locked(
        dir_fd,
        name,
        locked_dev,
        locked_ino,
        #[cfg(test)]
        None,
    ) {
        Ok(()) => EntryOutcome::Reaped {
            pgid: rec.pgid,
            live: alive,
        },
        Err(_) => EntryOutcome::Unresolved(pg, "lease_unlink_failed"),
    }
}

fn reap_stale_mode(lease_dir: &Path, kill_grace: f64, mode: ReapMode) -> (Value, i32) {
    reap_stale_with(
        lease_dir,
        kill_grace,
        mode,
        &mut ReapOps {
            list_pgid: &mut reap_pgid_candidates,
            identity: &mut os::process_identity,
            kill_pgid: &mut os::kill_pgid,
            pid_absent: &mut pid_positively_absent,
            pgid_owned: &mut pgid_owned_alive,
        },
    )
}

pub fn reap_stale_sync(lease_dir: &Path, kill_grace: f64) -> (Value, i32) {
    reap_stale_mode(lease_dir, kill_grace, ReapMode::Explicit)
}

pub fn reap_stale_startup_sync(lease_dir: &Path, kill_grace: f64) -> (Value, i32) {
    reap_stale_mode(lease_dir, kill_grace, ReapMode::Startup)
}

fn reap_stale_with(
    lease_dir: &Path,
    kill_grace: f64,
    mode: ReapMode,
    ops: &mut ReapOps<'_>,
) -> (Value, i32) {
    let dir_err = |reason: &str, msg: String| {
        let _ = writeln!(
            io::stderr(),
            "[headless-exec] reap-stale-leases error: {msg}"
        );
        reap_summary(
            Vec::new(),
            Vec::new(),
            vec![json!({"lease": lease_dir.display().to_string(), "reason": reason})],
        )
    };
    let dir_fd = match os::open_private_dir_nofollow(lease_dir) {
        Ok(fd) => fd,
        Err(e) if e.kind() == io::ErrorKind::NotFound => match fs::symlink_metadata(lease_dir) {
            Err(e2) if e2.kind() == io::ErrorKind::NotFound => {
                return reap_summary(Vec::new(), Vec::new(), Vec::new());
            }
            _ => {
                return dir_err(
                    "dangling_or_unreadable_lease_dir",
                    format!("dangling or unreadable lease dir {}", lease_dir.display()),
                );
            }
        },
        Err(e) => {
            return dir_err(
                "lease_dir_unreadable",
                format!("cannot open lease dir {}: {e}", lease_dir.display()),
            );
        }
    };
    let mut all_names = match os::dir_names(&dir_fd) {
        Ok(all) => all,
        Err(e) => {
            return dir_err(
                "lease_dir_scan_failed",
                format!("failed to scan lease dir {}: {e}", lease_dir.display()),
            );
        }
    };
    all_names.sort();

    let (mut reaped, mut active, mut unresolved) = (Vec::new(), Vec::new(), Vec::new());
    let host_boot_id = os::capture_boot_id();
    let my_uid = os::geteuid();

    for name in all_names {
        let bytes = name.as_bytes();
        if bytes == QUARANTINE_DIR_NAME.as_bytes() {
            if mode == ReapMode::Explicit {
                scan_quarantine_entries(dir_fd.as_raw_fd(), &mut unresolved);
            }
            continue;
        }
        if bytes.starts_with(b".") || !bytes.ends_with(b".json") {
            continue;
        }
        let lease_name = name.to_string_lossy().into_owned();
        match reap_one_entry(
            dir_fd.as_raw_fd(),
            &name,
            host_boot_id.as_deref(),
            my_uid,
            kill_grace,
            mode,
            ops,
        ) {
            EntryOutcome::Skip => {}
            EntryOutcome::Active => active.push(json!({"lease": lease_name})),
            EntryOutcome::Reaped { pgid, live } => {
                reaped.push(json!({"lease": lease_name, "pgid": pgid, "reaped_live": live}));
            }
            EntryOutcome::Unresolved(pgid, reason) => {
                let mut row = json!({"lease": lease_name, "reason": reason});
                if let Some(p) = pgid {
                    row["pgid"] = p;
                }
                unresolved.push(row);
            }
        }
    }

    reap_summary(reaped, active, unresolved)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::process::CommandExt;
    use std::sync::atomic::AtomicUsize;
    use std::sync::mpsc;

    fn spawn_lease_stager_inner(
        lease_dir: PathBuf,
        wrapper_pid: i32,
        child_pid: i32,
        command: Vec<OsString>,
        prep_deadline: Instant,
        hooks: LeaseStageTestHooks,
    ) -> PendingLease {
        NEXT_STAGE_HOOKS.with(|c| *c.borrow_mut() = hooks);
        spawn_lease_stager_until(lease_dir, wrapper_pid, child_pid, command, prep_deadline)
    }

    fn make_gate() -> (
        mpsc::Receiver<()>,
        mpsc::SyncSender<()>,
        Arc<dyn Fn() + Send + Sync>,
    ) {
        let (etx, erx) = mpsc::sync_channel::<()>(1);
        let (rtx, rrx) = mpsc::sync_channel::<()>(1);
        let m = Mutex::new(Some(rrx));
        let h = Arc::new(move || {
            let _ = etx.try_send(());
            if let Some(rx) = m.lock().unwrap().take() {
                let _ = rx.recv_timeout(Duration::from_secs(2));
            }
        });
        (erx, rtx, h)
    }

    fn write_test_lease(path: &Path, boot_id: &str, pgid: i32, uid: u32, birth_us: u64) {
        let rec = json!({
            "schema_version": SCHEMA_VERSION,
            "boot_id": boot_id,
            "wrapper_pid": 999_998,
            "child_pid": pgid,
            "pgid": pgid,
            "uid": uid,
            "leader_birth_us": birth_us,
            "child_lstart_utc": "Mon Jan 1 00:00:00 2026",
            "command": ["/bin/sleep", "30"],
            "started_at_utc": "2026-01-01T00:00:00Z",
        });
        fs::write(path, format!("{rec}\n")).unwrap();
    }

    /// Barrier-tests cancellation on a REAL gated child with a no-exec marker at (a) post-openat
    /// pre-write, (b) post-write pre-LeaseNameLock, and (c) mid-fsync(dir_fd) post-renameat_noreplace,
    /// plus writer-clone EMFILE and unlink EIO retry without dropping flock early.
    #[test]
    fn oracle_c3a_lease_single_owner_barriers_no_orphan_final() {
        for mode in [0u8, 1, 2] {
            let dir = std::env::temp_dir().join(format!("hx-c3a-{mode}-{}", os::random_hex(6)));
            os::mkdir_p_mode_700(&dir).unwrap();
            let marker = dir.join("executed.marker");

            let mut child = std::process::Command::new("/bin/sh")
                .args([
                    "-c",
                    "IFS= read -r line; [ \"$line\" = G ] && touch \"$1\" && sleep 30",
                    "sh",
                    marker.to_str().unwrap(),
                ])
                .stdin(std::process::Stdio::piped())
                .process_group(0)
                .spawn()
                .unwrap();
            let gate_w = child.stdin.take().unwrap();
            let cpid = child.id() as i32;
            let t0 = Instant::now();
            while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
                std::thread::sleep(Duration::from_millis(1));
            }

            let (erx, rtx, hook) = make_gate();
            let hooks = match mode {
                0 => LeaseStageTestHooks {
                    after_openat_before_write: Some(hook),
                    ..Default::default()
                },
                1 => LeaseStageTestHooks {
                    after_write_before_name_lock: Some(hook),
                    ..Default::default()
                },
                _ => LeaseStageTestHooks {
                    mid_dir_fsync_after_rename: Some(hook),
                    ..Default::default()
                },
            };

            let pending = spawn_lease_stager_inner(
                dir.clone(),
                os::getpid(),
                cpid,
                vec![OsString::from("/bin/sh")],
                Instant::now() + Duration::from_secs(5),
                hooks,
            );
            erx.recv_timeout(Duration::from_secs(2)).unwrap();

            let target_path = if mode == 2 {
                dir.join(&pending.shared.plan.final_name)
            } else {
                dir.join(&pending.shared.plan.tmp_name)
            };
            assert!(target_path.exists(), "mode {mode}: staged file missing");
            let witness =
                os::open_raw_nofollow(&target_path, libc::O_RDONLY | libc::O_NONBLOCK, 0).unwrap();
            assert_eq!(
                os::flock_ex_nb(witness.as_raw_fd()).unwrap(),
                false,
                "mode {mode}: flock MUST remain held before child stop"
            );

            pending.mark_aborted();
            drop(gate_w);
            assert!(
                pending.shared.retire_off_reactor(true).is_err(),
                "mode {mode}: cleanup MUST refuse while child_stopped is false"
            );
            assert_eq!(
                os::flock_ex_nb(witness.as_raw_fd()).unwrap(),
                false,
                "mode {mode}: flock MUST remain held until child stop is confirmed"
            );
            let _ = os::kill_pgid(cpid, libc::SIGKILL);
            let _ = child.wait();
            assert!(!os::pgid_alive(cpid));
            assert!(!marker.exists(), "mode {mode}: target must NEVER execute");

            pending.signal_child_stopped();
            pending
                .dispatch_off_reactor_abort_cleanup()
                .blocking_recv()
                .unwrap()
                .unwrap();
            drop(witness);

            let _ = rtx.try_send(());
            assert!(pending.rx.blocking_recv().unwrap().is_err());
            assert!(!marker.exists());
            assert!(!dir.join(&pending.shared.plan.tmp_name).exists());
            assert!(!dir.join(&pending.shared.plan.final_name).exists());
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);
        }

        // Writer clone EMFILE + missing initial fstat + unlink EIO retry + explicit unlock verification.
        {
            let dir = std::env::temp_dir().join(format!("hx-c3a-emfile-{}", os::random_hex(6)));
            os::mkdir_p_mode_700(&dir).unwrap();
            let marker = dir.join("executed.marker");

            let mut child = std::process::Command::new("/bin/sh")
                .args([
                    "-c",
                    "IFS= read -r line; [ \"$line\" = G ] && touch \"$1\" && sleep 30",
                    "sh",
                    marker.to_str().unwrap(),
                ])
                .stdin(std::process::Stdio::piped())
                .process_group(0)
                .spawn()
                .unwrap();
            let gate_w = child.stdin.take().unwrap();
            let cpid = child.id() as i32;
            let t0 = Instant::now();
            while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
                std::thread::sleep(Duration::from_millis(1));
            }

            let pending = spawn_lease_stager_inner(
                dir.clone(),
                os::getpid(),
                cpid,
                vec![OsString::from("/bin/sh")],
                Instant::now() + Duration::from_secs(5),
                LeaseStageTestHooks {
                    fail_writer_clone_emfile: true,
                    skip_initial_fstat: true,
                    ..Default::default()
                },
            );

            let shared = Arc::clone(&pending.shared);
            assert!(pending.rx.blocking_recv().unwrap().is_err());
            let tmp_path = dir.join(&shared.plan.tmp_name);
            assert!(
                tmp_path.exists(),
                "tmp file MUST remain pinned after EMFILE"
            );
            let witness =
                os::open_raw_nofollow(&tmp_path, libc::O_RDONLY | libc::O_NONBLOCK, 0).unwrap();
            assert_eq!(os::flock_ex_nb(witness.as_raw_fd()).unwrap(), false);

            shared.never_grant.store(true, Ordering::SeqCst);
            drop(gate_w);
            let _ = os::kill_pgid(cpid, libc::SIGKILL);
            let _ = child.wait();
            assert!(!os::pgid_alive(cpid));
            assert!(!marker.exists());
            shared.child_stopped.store(true, Ordering::SeqCst);

            shared.inject_unlink_eio_once();
            let eio_res = shared.retire_off_reactor(true);
            assert!(eio_res.is_err_and(|e| e.raw_os_error() == Some(libc::EIO)));
            assert_eq!(os::flock_ex_nb(witness.as_raw_fd()).unwrap(), false);

            shared.retire_off_reactor(true).unwrap();
            assert!(!dir.join(&shared.plan.tmp_name).exists());
            assert!(!dir.join(&shared.plan.final_name).exists());
            assert_eq!(
                os::flock_ex_nb(witness.as_raw_fd()).unwrap(),
                true,
                "independent flock MUST become obtainable immediately after confirmed cleanup"
            );
            drop(witness);
            assert!(!marker.exists());
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);
        }
    }

    /// Reap stops immediately on empty PGID during grace (< 80 ms, 0 SIGKILL) and re-verifies
    /// the fresh live non-zombie leader predicate before SIGKILL (0 SIGKILL on PID reuse or leader loss).
    #[test]
    fn oracle_c3c_reap_stale_stops_on_empty_and_aborts_on_pid_reuse() {
        let mut child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
            std::thread::sleep(Duration::from_millis(1));
        }
        let id = os::process_identity(cpid).unwrap();
        let reaper_j = std::thread::spawn(move || {
            let _ = child.wait();
        });

        let sigkill_count = AtomicUsize::new(0);
        let t_start = Instant::now();
        let res = kill_pgid_with_grace_verified(
            cpid,
            id.uid,
            id.birth_us,
            0.5,
            &mut reap_pgid_candidates,
            &mut os::process_identity,
            &mut |pg, sig| {
                if sig == libc::SIGKILL {
                    sigkill_count.fetch_add(1, Ordering::SeqCst);
                }
                os::kill_pgid(pg, sig)
            },
        );
        let dt = t_start.elapsed();
        reaper_j.join().unwrap();
        assert_eq!(res, ReapGraceResult::EmptiedDuringGrace);
        assert_eq!(sigkill_count.load(Ordering::SeqCst), 0);
        assert!(dt < Duration::from_millis(80), "grace took {dt:?}");

        // Part B: mid-grace PID reuse -> 0 SIGKILL, retained, rc=1.
        let dir = std::env::temp_dir().join(format!("hx-c3c-reuse-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();
        let fake_pgid = os::getpid();
        let boot_id = os::capture_boot_id().unwrap();
        let my_uid = os::geteuid();
        let lease_file = dir.join("recycled.lease.json");
        write_test_lease(&lease_file, &boot_id, fake_pgid, my_uid, 111_111);

        let sigkill_count2 = AtomicUsize::new(0);
        let mut calls = 0usize;
        let (summary, rc) = reap_stale_with(
            &dir,
            0.015,
            ReapMode::Explicit,
            &mut ReapOps {
                list_pgid: &mut |pg| vec![pg],
                identity: &mut |pg| {
                    calls += 1;
                    Some(os::ProcessIdentity {
                        pid: pg,
                        ppid: 1,
                        pgid: pg,
                        uid: my_uid,
                        birth_us: if calls <= 1 { 111_111 } else { 999_999 },
                        start_sec: 0,
                        start_usec: 0,
                        status: 0,
                        is_zombie: false,
                        comm: "recycled".to_owned(),
                    })
                },
                kill_pgid: &mut |_pg, sig| {
                    if sig == libc::SIGKILL {
                        sigkill_count2.fetch_add(1, Ordering::SeqCst);
                    }
                    Ok(())
                },
                pid_absent: &mut |_| false,
                pgid_owned: &mut |_| true,
            },
        );
        assert_eq!(rc, 1, "PID reuse must return rc=1: {summary}");
        assert_eq!(sigkill_count2.load(Ordering::SeqCst), 0);
        assert!(lease_file.exists());
        assert!(
            summary["unresolved"]
                .as_array()
                .unwrap()
                .iter()
                .any(|u| { u["reason"].as_str() == Some("mid_grace_pid_reuse_detected") })
        );
        let _ = fs::remove_dir_all(&dir);
    }

    /// Mid-grace leader loss (disappearing or becoming zombie while survivors remain) MUST abort
    /// escalation with 0 SIGKILL, retain the lease, and return rc=1 (no member-snapshot fallback).
    #[test]
    fn mid_grace_leader_loss_and_zombie_refuse_sigkill() {
        let boot_id = os::capture_boot_id().unwrap();
        let my_uid = os::geteuid();
        let fake_pgid = os::getpid();

        for become_zombie in [false, true] {
            let dir = std::env::temp_dir()
                .join(format!("hx-midloss-{become_zombie}-{}", os::random_hex(6)));
            os::mkdir_p_mode_700(&dir).unwrap();
            let lease_file = dir.join("leader_lost.lease.json");
            write_test_lease(&lease_file, &boot_id, fake_pgid, my_uid, 222_222);

            let sigterm_count = AtomicUsize::new(0);
            let sigkill_count = AtomicUsize::new(0);
            let mut calls = 0usize;
            let (summary, rc) = reap_stale_with(
                &dir,
                0.015,
                ReapMode::Explicit,
                &mut ReapOps {
                    list_pgid: &mut |pg| vec![pg, pg + 1],
                    identity: &mut |pg| {
                        calls += 1;
                        if calls == 1 {
                            Some(os::ProcessIdentity {
                                pid: pg,
                                ppid: 1,
                                pgid: pg,
                                uid: my_uid,
                                birth_us: 222_222,
                                start_sec: 0,
                                start_usec: 0,
                                status: 0,
                                is_zombie: false,
                                comm: "leader".to_owned(),
                            })
                        } else if become_zombie {
                            Some(os::ProcessIdentity {
                                pid: pg,
                                ppid: 1,
                                pgid: pg,
                                uid: my_uid,
                                birth_us: 222_222,
                                start_sec: 0,
                                start_usec: 0,
                                status: 5,
                                is_zombie: true,
                                comm: "leader".to_owned(),
                            })
                        } else {
                            None
                        }
                    },
                    kill_pgid: &mut |_pg, sig| {
                        if sig == libc::SIGTERM {
                            sigterm_count.fetch_add(1, Ordering::SeqCst);
                        } else if sig == libc::SIGKILL {
                            sigkill_count.fetch_add(1, Ordering::SeqCst);
                        }
                        Ok(())
                    },
                    pid_absent: &mut |_| !become_zombie,
                    pgid_owned: &mut |_| true,
                },
            );
            assert_eq!(rc, 1, "expected rc=1: {summary}");
            assert_eq!(sigterm_count.load(Ordering::SeqCst), 1);
            assert_eq!(sigkill_count.load(Ordering::SeqCst), 0);
            assert!(lease_file.exists());
            assert!(
                summary["unresolved"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|u| { u["reason"].as_str() == Some("mid_grace_leader_lost") })
            );
            let _ = fs::remove_dir_all(&dir);
        }
    }

    /// Startup quarantine moves only positively verified leaderless records into 0700 quarantine/
    /// without replacement, skips them on subsequent startups, retains unknown/hidden/collisions in
    /// place, and explicit --reap counts quarantine + unresolved with rc=1 and zero signals.
    #[test]
    fn startup_quarantine_vs_explicit_reap_and_collision_guards() {
        let dir = std::env::temp_dir().join(format!("hx-quarantine-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();
        let boot_id = os::capture_boot_id().unwrap();
        let my_uid = os::geteuid();
        let fake_pgid = os::getpid();

        let leaderless = dir.join("orphan.lease.json");
        let unknown = dir.join("corrupt.lease.json");
        let hidden = dir.join(".hidden.lease.json");
        write_test_lease(&leaderless, &boot_id, fake_pgid, my_uid, 333_333);
        fs::write(&unknown, "{not valid json\n").unwrap();
        write_test_lease(&hidden, &boot_id, fake_pgid, my_uid, 333_333);

        let signals = AtomicUsize::new(0);
        let run_q = |mode: ReapMode| {
            reap_stale_with(
                &dir,
                0.05,
                mode,
                &mut ReapOps {
                    list_pgid: &mut |pg| vec![pg + 1],
                    identity: &mut |_| None,
                    kill_pgid: &mut |_, _| {
                        signals.fetch_add(1, Ordering::SeqCst);
                        Ok(())
                    },
                    pid_absent: &mut |_| true,
                    pgid_owned: &mut |_| true,
                },
            )
        };

        let (exp0, rc_exp0) = run_q(ReapMode::Explicit);
        assert_eq!(rc_exp0, 1);
        assert_eq!(signals.load(Ordering::SeqCst), 0);
        assert!(leaderless.exists());
        assert!(!dir.join("quarantine").exists());
        assert_eq!(exp0["unresolved"].as_array().unwrap().len(), 2);

        let (st1, rc_st1) = run_q(ReapMode::Startup);
        assert_eq!(rc_st1, 1, "corrupt remains unresolved: {st1}");
        assert_eq!(signals.load(Ordering::SeqCst), 0);
        assert!(!leaderless.exists());
        let q_dir = dir.join("quarantine");
        assert!(q_dir.is_dir());
        assert_eq!(
            fs::metadata(&q_dir).unwrap().permissions().mode() & 0o777,
            0o700
        );
        assert!(q_dir.join("orphan.lease.json").exists());
        assert!(unknown.exists());
        assert!(hidden.exists());

        fs::remove_file(&unknown).unwrap();
        let (st2, rc_st2) = run_q(ReapMode::Startup);
        assert_eq!(rc_st2, 0, "later startup must skip quarantine: {st2}");
        assert_eq!(signals.load(Ordering::SeqCst), 0);

        let (exp1, rc_exp1) = run_q(ReapMode::Explicit);
        assert_eq!(rc_exp1, 1, "explicit reap must report quarantined: {exp1}");
        assert_eq!(signals.load(Ordering::SeqCst), 0);
        assert!(exp1["unresolved"].as_array().unwrap().iter().any(|u| {
            u["lease"].as_str() == Some("quarantine/orphan.lease.json")
                && u["reason"].as_str() == Some("quarantined")
        }));

        let orig_q_content = fs::read_to_string(q_dir.join("orphan.lease.json")).unwrap();
        write_test_lease(&leaderless, &boot_id, fake_pgid, my_uid, 444_444);
        let (st3, rc_st3) = run_q(ReapMode::Startup);
        assert_eq!(rc_st3, 1);
        assert!(leaderless.exists());
        assert_eq!(
            fs::read_to_string(q_dir.join("orphan.lease.json")).unwrap(),
            orig_q_content
        );
        assert!(
            st3["unresolved"]
                .as_array()
                .unwrap()
                .iter()
                .any(|u| { u["reason"].as_str() == Some("quarantine_collision") })
        );
        let _ = fs::remove_dir_all(&dir);
    }

    /// 65,537 B vs 65,536 B cap boundary, 70 KiB argv fallback, and escape expansion accounting.
    #[test]
    fn pass3_oracle_05_lease_cap_boundary_command_fallback_and_escape_accounting() {
        let dir1 = std::env::temp_dir().join(format!("hx-p3-05-cap-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir1).unwrap();
        let mut child1 = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid1 = child1.id() as i32;
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid1).ok() != Some(cpid1) {
            std::thread::sleep(Duration::from_millis(1));
        }

        let pending1 = spawn_lease_stager(
            dir1.clone(),
            os::getpid(),
            cpid1,
            vec![OsString::from("/bin/sleep"), OsString::from("30")],
        );
        let handle1 = pending1.rx.blocking_recv().unwrap().unwrap();
        let lease_file1 = dir1.join(handle1.lease_name());
        let lease_basename1 = handle1.lease_name().to_string_lossy().into_owned();
        let orig_bytes = fs::read(&lease_file1).unwrap();
        let _ = os::kill_pgid(cpid1, libc::SIGKILL);
        let _ = child1.wait();
        {
            let mut g = handle1.shared.name_lock.lock().unwrap();
            if let LeasePhase::Active(ref c) = *g {
                let _ = os::flock_unlock(c.lock_fd.as_raw_fd());
            }
            *g = LeasePhase::Cleaned;
        }
        drop(handle1);
        drop(pending1.shared);

        let mut padded = orig_bytes;
        let need_65537 = (MAX_LEASE_READ_BYTES + 1) - padded.len();
        padded.extend(std::iter::repeat_n(b' ', need_65537));
        assert_eq!(padded.len(), 65_537);
        fs::write(&lease_file1, &padded).unwrap();

        let fresh_fd =
            os::open_raw_nofollow(&lease_file1, libc::O_RDONLY | libc::O_NONBLOCK, 0).unwrap();
        assert_eq!(
            read_all_fd(fresh_fd.as_raw_fd()),
            Err(ReadLeaseError::TooLarge)
        );
        drop(fresh_fd);

        let (sum_over, rc_over) = reap_stale_sync(&dir1, 0.2);
        assert_eq!(rc_over, 1);
        assert!(sum_over["unresolved"].as_array().unwrap().iter().any(|e| {
            e["lease"].as_str() == Some(lease_basename1.as_str())
                && e["reason"].as_str() == Some("corrupt_or_unreadable")
        }));

        padded.pop();
        assert_eq!(padded.len(), 65_536);
        fs::write(&lease_file1, &padded).unwrap();
        let (sum_exact, rc_exact) = reap_stale_sync(&dir1, 0.2);
        assert_eq!(rc_exact, 0);
        assert_eq!(sum_exact["reaped"].as_array().unwrap().len(), 1);
        assert!(!lease_file1.exists());
        let _ = fs::remove_dir_all(&dir1);

        let base_id = json!({
            "schema_version": SCHEMA_VERSION,
            "boot_id": "test:boot",
            "wrapper_pid": 100,
            "child_pid": 200,
            "pgid": 200,
            "uid": 501,
            "leader_birth_us": 123456,
            "child_lstart_utc": "Mon Jan 1 00:00:00 2026",
            "command": [],
            "started_at_utc": "2026-01-01T00:00:00Z",
        });
        let expand_line = lease_line(base_id, &[OsString::from("\x00".repeat(20_000))]).unwrap();
        assert!(expand_line.len() <= MAX_LEASE_READ_BYTES);
        let expand_doc: Value = serde_json::from_slice(&expand_line).unwrap();
        assert_eq!(expand_doc["command"], json!([]));
    }

    /// No-replace publication: pre-existing file at `final_name` MUST NOT be overwritten,
    /// worker returns Err while keeping `tmp_name` locked until stop + retire.
    #[test]
    fn publication_uses_noreplace_and_preserves_existing_target() {
        let dir = std::env::temp_dir().join(format!("hx-noreplace-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();
        let mut child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
            std::thread::sleep(Duration::from_millis(1));
        }

        let (erx, rtx, hook) = make_gate();
        let pending = spawn_lease_stager_inner(
            dir.clone(),
            os::getpid(),
            cpid,
            vec![OsString::from("/bin/sleep"), OsString::from("30")],
            Instant::now() + Duration::from_secs(5),
            LeaseStageTestHooks {
                after_write_before_name_lock: Some(hook),
                ..Default::default()
            },
        );
        erx.recv_timeout(Duration::from_secs(2)).unwrap();

        let shared = Arc::clone(&pending.shared);
        let final_path = dir.join(&shared.plan.final_name);
        fs::write(&final_path, b"preexisting-foreign-sentinel\n").unwrap();
        let _ = rtx.try_send(());

        assert!(pending.rx.blocking_recv().unwrap().is_err());
        assert_eq!(
            fs::read(&final_path).unwrap(),
            b"preexisting-foreign-sentinel\n"
        );
        let tmp_path = dir.join(&shared.plan.tmp_name);
        assert!(tmp_path.exists());
        let witness =
            os::open_raw_nofollow(&tmp_path, libc::O_RDONLY | libc::O_NONBLOCK, 0).unwrap();
        assert_eq!(os::flock_ex_nb(witness.as_raw_fd()).unwrap(), false);

        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
        shared.child_stopped.store(true, Ordering::SeqCst);
        assert!(shared.retire_off_reactor(true).is_err());
        assert!(!tmp_path.exists());
        assert_eq!(
            fs::read(&final_path).unwrap(),
            b"preexisting-foreign-sentinel\n"
        );
        drop(witness);
        let _ = fs::remove_dir_all(&dir);
    }

    fn spawn_pgid_sleeper() -> (std::process::Child, i32) {
        let child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
            std::thread::sleep(Duration::from_millis(1));
        }
        (child, cpid)
    }

    /// Q #7: Directory fsync EIO during publish never grants a handle, and quarantine sync EIO
    /// never reports startup quarantine success.
    #[test]
    fn dir_and_quarantine_sync_eio_fail_closed() {
        let dir = std::env::temp_dir().join(format!("hx-sync-eio-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();
        let (mut child, cpid) = spawn_pgid_sleeper();

        let pending = spawn_lease_stager_inner(
            dir.clone(),
            os::getpid(),
            cpid,
            vec![OsString::from("/bin/sleep"), OsString::from("30")],
            Instant::now() + Duration::from_secs(5),
            LeaseStageTestHooks {
                fail_dir_fsync_eio: true,
                ..Default::default()
            },
        );
        let shared = Arc::clone(&pending.shared);
        let err = pending.rx.blocking_recv().unwrap().err().unwrap();
        assert!(err.contains("lease dir fsync failed"), "unexpected: {err}");

        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
        shared.child_stopped.store(true, Ordering::SeqCst);
        shared.retire_off_reactor(true).unwrap();
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);

        // Quarantine sync EIO must fail closed with rc=1 and unresolved "quarantine_sync_failed".
        let boot_id = os::capture_boot_id().unwrap();
        let my_uid = os::geteuid();
        let fake_pgid = os::getpid();
        write_test_lease(
            &dir.join("qsync.lease.json"),
            &boot_id,
            fake_pgid,
            my_uid,
            555_555,
        );
        INJECT_QUARANTINE_SYNC_EIO.with(|c| c.set(true));
        let (summary, rc) = reap_stale_with(
            &dir,
            0.05,
            ReapMode::Startup,
            &mut ReapOps {
                list_pgid: &mut |pg| vec![pg + 1],
                identity: &mut |_| None,
                kill_pgid: &mut |_, _| Ok(()),
                pid_absent: &mut |_| true,
                pgid_owned: &mut |_| true,
            },
        );
        assert_eq!(rc, 1, "quarantine sync EIO must fail closed: {summary}");
        assert!(
            summary["unresolved"]
                .as_array()
                .unwrap()
                .iter()
                .any(|u| u["reason"].as_str() == Some("quarantine_sync_failed")),
            "expected quarantine_sync_failed in {summary}"
        );
        let _ = fs::remove_dir_all(&dir);
    }

    /// Q #7: Non-0700 directories and symlinks are rejected on both publication and recovery.
    #[test]
    fn non_private_and_symlink_lease_dirs_rejected() {
        let base = std::env::temp_dir().join(format!("hx-dirpriv-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&base).unwrap();
        let wide = base.join("wide");
        fs::create_dir(&wide).unwrap();
        fs::set_permissions(&wide, fs::Permissions::from_mode(0o755)).unwrap();
        let real_priv = base.join("real_priv");
        os::mkdir_p_mode_700(&real_priv).unwrap();
        let sym = base.join("sym_link");
        std::os::unix::fs::symlink(&real_priv, &sym).unwrap();

        let (mut child, cpid) = spawn_pgid_sleeper();
        for bad in [&wide, &sym] {
            let pending = spawn_lease_stager(
                bad.clone(),
                os::getpid(),
                cpid,
                vec![OsString::from("/bin/sleep"), OsString::from("30")],
            );
            assert!(
                pending.rx.blocking_recv().unwrap().is_err(),
                "staging must reject {}",
                bad.display()
            );
            let (sum_exp, rc_exp) = reap_stale_sync(bad, 0.05);
            assert_eq!(
                rc_exp,
                1,
                "explicit reap must reject {}: {sum_exp}",
                bad.display()
            );
            let (sum_st, rc_st) = reap_stale_startup_sync(bad, 0.05);
            assert_eq!(
                rc_st,
                1,
                "startup reap must reject {}: {sum_st}",
                bad.display()
            );
        }
        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
        let _ = fs::remove_dir_all(&base);
    }

    /// Q #7: If the staged temp path is swapped to a different inode before commit, publication
    /// refuses to renameat_noreplace and leaves the foreign file untouched.
    #[test]
    fn changed_stage_inode_rejected_before_publish() {
        let dir = std::env::temp_dir().join(format!("hx-swap-pub-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();
        let (mut child, cpid) = spawn_pgid_sleeper();

        let (erx, rtx, hook) = make_gate();
        let pending = spawn_lease_stager_inner(
            dir.clone(),
            os::getpid(),
            cpid,
            vec![OsString::from("/bin/sleep"), OsString::from("30")],
            Instant::now() + Duration::from_secs(5),
            LeaseStageTestHooks {
                after_write_before_name_lock: Some(hook),
                ..Default::default()
            },
        );
        erx.recv_timeout(Duration::from_secs(2)).unwrap();

        let shared = Arc::clone(&pending.shared);
        let tmp_path = dir.join(&shared.plan.tmp_name);
        let final_path = dir.join(&shared.plan.final_name);
        fs::remove_file(&tmp_path).unwrap();
        fs::write(&tmp_path, b"foreign-swapped-stage\n").unwrap();
        let _ = rtx.try_send(());

        let err = pending.rx.blocking_recv().unwrap().err().unwrap();
        assert!(err.contains("inode mismatch"), "unexpected: {err}");
        assert!(
            !final_path.exists(),
            "foreign stage must NEVER be published"
        );
        assert_eq!(fs::read(&tmp_path).unwrap(), b"foreign-swapped-stage\n");

        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
        shared.child_stopped.store(true, Ordering::SeqCst);
        assert!(shared.retire_off_reactor(true).is_err());
        assert_eq!(fs::read(&tmp_path).unwrap(), b"foreign-swapped-stage\n");
        let _ = fs::remove_dir_all(&dir);
    }

    /// Q #7: On flock error after temp creation, cleanup verifies the owned inode before unlink
    /// and never unlinks a swapped-in foreign entry.
    #[test]
    fn flock_failure_never_unlinks_foreign_entry() {
        let dir = std::env::temp_dir().join(format!("hx-flock-swap-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();
        let (mut child, cpid) = spawn_pgid_sleeper();

        let (erx, rtx, hook) = make_gate();
        let pending = spawn_lease_stager_inner(
            dir.clone(),
            os::getpid(),
            cpid,
            vec![OsString::from("/bin/sleep"), OsString::from("30")],
            Instant::now() + Duration::from_secs(5),
            LeaseStageTestHooks {
                after_tmp_open_before_flock: Some(hook),
                fail_flock_eio: true,
                ..Default::default()
            },
        );
        erx.recv_timeout(Duration::from_secs(2)).unwrap();

        let tmp_path = dir.join(&pending.shared.plan.tmp_name);
        fs::remove_file(&tmp_path).unwrap();
        fs::write(&tmp_path, b"foreign-flock-target\n").unwrap();
        let _ = rtx.try_send(());

        let err = pending.rx.blocking_recv().unwrap().err().unwrap();
        assert!(err.contains("lease flock failed"), "unexpected: {err}");
        assert_eq!(
            fs::read(&tmp_path).unwrap(),
            b"foreign-flock-target\n",
            "flock failure MUST NEVER blindly unlink a foreign entry"
        );

        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
        let _ = fs::remove_dir_all(&dir);
    }

    /// Q Pass 2 #1: Delayed setsid()/PGID readiness past 100 ms succeeds when within prep_deadline.
    #[test]
    fn delayed_pgid_readiness_past_100ms_succeeds_within_prep_budget() {
        let dir = std::env::temp_dir().join(format!("hx-delay-pgid-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();

        // Starts in parent's PGID (!= cpid), waits 180 ms (> old 100 ms cap), then calls setsid().
        let mut child = std::process::Command::new("/usr/bin/env")
            .args([
                "perl",
                "-MPOSIX=setsid",
                "-e",
                "select(undef,undef,undef,0.18); setsid() > 0 or die $!; sleep 30",
            ])
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let t0 = Instant::now();

        let pending = spawn_lease_stager_until(
            dir.clone(),
            os::getpid(),
            cpid,
            vec![OsString::from("perl")],
            Instant::now() + Duration::from_secs(2),
        );
        let handle = pending
            .rx
            .blocking_recv()
            .unwrap()
            .expect("delayed PGID within prep_deadline must succeed");
        let elapsed = t0.elapsed();
        assert!(
            elapsed >= Duration::from_millis(140),
            "expected wait past 100 ms before setsid, got {elapsed:?}"
        );
        assert!(dir.join(handle.lease_name()).exists());

        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
        handle
            .dispatch_off_reactor_unlink()
            .blocking_recv()
            .unwrap()
            .unwrap();
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
        let _ = fs::remove_dir_all(&dir);
    }

    /// Q Pass 2 #1: Expiring prep_deadline while child is still alive pre-setsid returns distinct
    /// prep_timeout error (is_prep_timeout_err == true), whereas early child exit fails fast
    /// with is_prep_timeout_err == false.
    #[test]
    fn prep_deadline_expiry_returns_distinct_prep_timeout_error() {
        let dir = std::env::temp_dir().join(format!("hx-prep-exp-{}", os::random_hex(6)));
        os::mkdir_p_mode_700(&dir).unwrap();

        // Live child stays in parent's PGID (!= cpid) past prep_deadline.
        let mut live = std::process::Command::new("/bin/sleep")
            .arg("30")
            .spawn()
            .unwrap();
        let live_pid = live.id() as i32;
        let t0 = Instant::now();
        let pending = spawn_lease_stager_until(
            dir.clone(),
            os::getpid(),
            live_pid,
            vec![OsString::from("/bin/sleep")],
            Instant::now() + Duration::from_millis(140),
        );
        let err = pending.rx.blocking_recv().unwrap().err().unwrap();
        let dt = t0.elapsed();
        assert!(
            is_prep_timeout_err(&err),
            "expected prep_timeout error, got: {err}"
        );
        assert!(
            dt >= Duration::from_millis(120),
            "expired too early: {dt:?}"
        );
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
        let _ = os::kill_child(live_pid, libc::SIGKILL);
        let _ = live.wait();

        // Early child exit (zombie anchored by parent) fails fast with non-timeout error.
        let mut quick = std::process::Command::new("/usr/bin/false")
            .spawn()
            .unwrap();
        let quick_pid = quick.id() as i32;
        let t1 = Instant::now();
        let pending2 = spawn_lease_stager_until(
            dir.clone(),
            os::getpid(),
            quick_pid,
            vec![OsString::from("/usr/bin/false")],
            Instant::now() + Duration::from_secs(5),
        );
        let err2 = pending2.rx.blocking_recv().unwrap().err().unwrap();
        assert!(
            !is_prep_timeout_err(&err2),
            "early child exit must not be misclassified as prep_timeout: {err2}"
        );
        assert!(
            t1.elapsed() < Duration::from_secs(1),
            "early child exit waited too long: {:?}",
            t1.elapsed()
        );
        let _ = quick.wait();
        let _ = fs::remove_dir_all(&dir);
    }
}
