//! Single-owner lazy `64 KiB`-stack `hx-probe` forensics engine:
//! - One lazy in-process thread per invocation; zero helper binary or sweep thread.
//! - Generation-indexed captures with coalesced refreshes; `Mutex<ProbeControl>` serializes
//!   decision and sampler `os::ChildAnchor` ownership without blocking `SIGTERM` on spawn/I/O.
//! - Late sampler registration honors discard/stale generations immediately via `ChildAnchor`.
//! - Private `0700` `.forensics-staging-<pid>-<nonce>` and `0600` `tree.json` (`<= 256` same-UID
//!   members, basename-redacted, zero argv) + `0600` `stack.txt` (`<= 256 KiB`, distinguishing
//!   real frames, clipped, zero frames, and unavailable).
//! - Only matching timeout generation publishes after `SIGTERM`; unconfirmed cleanup stays latched.

#[cfg(target_os = "macos")]
use std::ffi::CString;
use std::ffi::{OsStr, OsString};
use std::future::{Future, poll_fn};
use std::io;
use std::os::fd::{AsRawFd, OwnedFd, RawFd};
#[cfg(target_os = "macos")]
use std::os::unix::ffi::OsStrExt;
use std::path::{Component, Path, PathBuf};
use std::pin::{Pin, pin};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::task::Poll;
use std::time::Duration;

use serde_json::{Value, json};
use tokio::signal::unix::Signal;
use tokio::sync::oneshot;
use tokio::time::Instant;

use crate::os;

pub const CENSUS_MEMBER_LIMIT: usize = 256;
pub const STACK_BYTE_LIMIT: usize = 256 * 1024;
const PROBE_WORKER_STACK: usize = 65_536;
const CLEAN_DISCARD_MAX_WAIT: Duration = Duration::from_millis(25);
static PROBE_THREAD_STARTS: AtomicUsize = AtomicUsize::new(0);
#[cfg(target_os = "macos")]
const SAMPLE_KILL_GRACE: Duration = Duration::from_millis(50);
#[cfg(target_os = "macos")]
const SAMPLE_REAP_CAP: Duration = Duration::from_millis(250);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum TerminalDecision {
    Publish(u64),
    Discard,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum StackStatus {
    RealFrames,
    Clipped,
    ZeroFrames,
    Unavailable(&'static str),
}

struct ProbeControl {
    armed_gen: Option<u64>,
    latest_gen: u64,
    terminal: Option<TerminalDecision>,
    sampler: Option<os::ChildAnchor>,
    unconfirmed_reason: Option<&'static str>,
}

impl ProbeControl {
    fn is_gen_active(&self, generation: u64) -> bool {
        match self.terminal {
            Some(TerminalDecision::Discard) => false,
            Some(TerminalDecision::Publish(p)) => p == generation && self.armed_gen == Some(p),
            None => self.armed_gen == Some(generation),
        }
    }

    fn cleanup(&self) -> ProbeCleanup {
        self.unconfirmed_reason
            .map_or(ProbeCleanup::Confirmed, ProbeCleanup::Unconfirmed)
    }
}

struct ProbeShared {
    ctrl: Mutex<ProbeControl>,
    cvar: Condvar,
    #[cfg(test)]
    sample_kill_count: std::sync::atomic::AtomicUsize,
    #[cfg(test)]
    last_sampler_status: Mutex<Option<os::WaitStatus>>,
    #[cfg(test)]
    generations_executed: Mutex<Vec<u64>>,
}

impl ProbeShared {
    fn kill_sampler(&self, g: &mut ProbeControl) {
        if let Some(ref mut a) = g.sampler
            && !a.is_consumed()
        {
            #[cfg(test)]
            self.sample_kill_count
                .fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            let _ = a.signal(libc::SIGKILL);
        }
    }

    fn is_gen_active(&self, generation: u64) -> bool {
        self.ctrl
            .lock()
            .expect("probe ctrl")
            .is_gen_active(generation)
    }

    fn note_unconfirmed(&self, reason: &'static str) {
        self.ctrl
            .lock()
            .expect("probe ctrl")
            .unconfirmed_reason
            .get_or_insert(reason);
    }

    fn update_and_kill(&self, f: impl FnOnce(&mut ProbeControl) -> bool) {
        let mut g = self.ctrl.lock().expect("probe ctrl");
        if f(&mut g) {
            self.kill_sampler(&mut g);
            self.cvar.notify_all();
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProbeFinalizeOutcome {
    pub published: Option<PathBuf>,
    pub cleanup: ProbeCleanup,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProbeCleanup {
    Confirmed,
    Unconfirmed(&'static str),
}

#[cfg(test)]
std::thread_local! {
    static TEST_FAIL_FSYNC: std::cell::Cell<Option<&'static str>> = const { std::cell::Cell::new(None) };
}

#[cfg(test)]
#[derive(Default)]
struct ProbeTestHooks {
    override_final_name: Option<OsString>,
    before_sample_spawn: Option<Arc<dyn Fn() + Send + Sync>>,
    #[cfg(target_os = "macos")]
    after_sample_spawn_before_register: Option<Arc<dyn Fn(i32) + Send + Sync>>,
    #[cfg(target_os = "macos")]
    during_sample_capture: Option<Arc<dyn Fn() + Send + Sync>>,
    #[cfg(target_os = "macos")]
    after_sample_reap_before_clear: Option<Arc<dyn Fn() + Send + Sync>>,
    at_staging_ready: Option<Arc<dyn Fn() + Send + Sync>>,
    before_discard_rmdir: Option<Arc<dyn Fn() + Send + Sync>>,
    fail_fsync_target: Option<&'static str>,
}

async fn await_worker_cancellable(
    rx: &mut oneshot::Receiver<ProbeFinalizeOutcome>,
    deadline: Instant,
    sigs: &mut [&mut Signal; 4],
) -> Result<Result<ProbeFinalizeOutcome, oneshot::error::RecvError>, Option<i32>> {
    const SIGS: [i32; 4] = [libc::SIGTERM, libc::SIGINT, libc::SIGHUP, libc::SIGQUIT];
    if Instant::now() >= deadline {
        return Err(None);
    }
    let mut sleep = pin!(tokio::time::sleep_until(deadline));
    poll_fn(|cx| {
        for (sig, s) in SIGS.into_iter().zip(sigs.iter_mut()) {
            if s.poll_recv(cx).is_ready() {
                return Poll::Ready(Err(Some(sig)));
            }
        }
        if let Poll::Ready(res) = Pin::new(&mut *rx).poll(cx) {
            return Poll::Ready(Ok(res));
        }
        if sleep.as_mut().poll(cx).is_ready() {
            return Poll::Ready(Err(None));
        }
        Poll::Pending
    })
    .await
}

pub struct ActiveProbe {
    shared: Arc<ProbeShared>,
    rx: Option<oneshot::Receiver<ProbeFinalizeOutcome>>,
}

impl ActiveProbe {
    /// Lazily spawn the single off-reactor `64 KiB`-stack `hx-probe` thread armed for `generation`.
    pub fn start(base_dir: &Path, pgid: i32, generation: u64) -> io::Result<Self> {
        Self::start_inner(
            base_dir,
            pgid,
            generation,
            #[cfg(test)]
            ProbeTestHooks::default(),
        )
    }

    fn start_inner(
        base_dir: &Path,
        pgid: i32,
        generation: u64,
        #[cfg(test)] hooks: ProbeTestHooks,
    ) -> io::Result<Self> {
        let shared = Arc::new(ProbeShared {
            ctrl: Mutex::new(ProbeControl {
                armed_gen: Some(generation),
                latest_gen: generation,
                terminal: None,
                sampler: None,
                unconfirmed_reason: None,
            }),
            cvar: Condvar::new(),
            #[cfg(test)]
            sample_kill_count: std::sync::atomic::AtomicUsize::new(0),
            #[cfg(test)]
            last_sampler_status: Mutex::new(None),
            #[cfg(test)]
            generations_executed: Mutex::new(Vec::new()),
        });
        let (tx, rx) = oneshot::channel();
        let (base_owned, sc) = (base_dir.to_path_buf(), Arc::clone(&shared));
        std::thread::Builder::new()
            .name("hx-probe".to_owned())
            .stack_size(PROBE_WORKER_STACK)
            .spawn(move || {
                let _ = tx.send(run_probe_worker(
                    &base_owned,
                    pgid,
                    &sc,
                    #[cfg(test)]
                    hooks,
                ));
            })?;
        PROBE_THREAD_STARTS.fetch_add(1, Ordering::SeqCst);
        Ok(Self {
            shared,
            rx: Some(rx),
        })
    }

    /// Arm a newer deadline generation on the existing `hx-probe` thread (`0 ms` reactor wait).
    pub fn refresh(&self, generation: u64) {
        self.shared.update_and_kill(|g| {
            if g.terminal.is_some() || generation <= g.latest_gen {
                return false;
            }
            g.latest_gen = generation;
            g.armed_gen = Some(generation);
            true
        });
    }

    /// Invalidate an armed generation on idle reset (`0 ms` reactor wait; worker stays reusable).
    pub fn discard_generation(&self, generation: u64) {
        self.shared.update_and_kill(|g| {
            if g.terminal.is_none() && g.armed_gen.is_some_and(|ag| ag <= generation) {
                g.armed_gen = None;
                return true;
            }
            false
        });
    }

    fn signal_discard_all(&self) {
        self.shared.update_and_kill(|g| {
            g.armed_gen = None;
            g.terminal = Some(TerminalDecision::Discard);
            true
        });
    }

    /// Unified signal-aware completion: `Some(gen)` publishes iff matching active generation;
    /// `None` (clean exit, cancellation, or stale timeout) discards within `CLEAN_DISCARD_MAX_WAIT`.
    pub async fn finalize_cancellable(
        mut self,
        publish_gen: Option<u64>,
        deadline: Instant,
        mut sigs: [&mut Signal; 4],
    ) -> (ProbeFinalizeOutcome, Option<i32>) {
        let none = |cleanup| ProbeFinalizeOutcome {
            published: None,
            cleanup,
        };
        let Some(mut rx) = self.rx.take() else {
            return (none(ProbeCleanup::Confirmed), None);
        };
        let eff_dl = publish_gen.map_or_else(
            || deadline.min(Instant::now() + CLEAN_DISCARD_MAX_WAIT),
            |_| deadline,
        );
        let mut phase1_dl = eff_dl;
        if let Some(gen_id) = publish_gen {
            let mut g = self.shared.ctrl.lock().expect("probe ctrl");
            if g.armed_gen == Some(gen_id) {
                g.terminal = Some(TerminalDecision::Publish(gen_id));
                phase1_dl = eff_dl
                    .checked_sub(Duration::from_millis(12))
                    .unwrap_or(eff_dl);
            } else {
                g.armed_gen = None;
                g.terminal = Some(TerminalDecision::Discard);
                self.shared.kill_sampler(&mut g);
            }
            self.shared.cvar.notify_all();
        } else {
            self.signal_discard_all();
            if let Ok(out) = rx.try_recv() {
                return (out, None);
            }
        }
        let mut res = await_worker_cancellable(&mut rx, phase1_dl, &mut sigs).await;
        if matches!(res, Err(None)) && phase1_dl < eff_dl {
            self.shared.update_and_kill(|_| true);
            res = await_worker_cancellable(&mut rx, eff_dl, &mut sigs).await;
        }
        match res {
            Ok(Ok(out)) => (out, None),
            Ok(Err(_)) => (
                none(ProbeCleanup::Unconfirmed(
                    "forensics probe channel closed before confirmation",
                )),
                None,
            ),
            Err(sig) => {
                self.signal_discard_all();
                let msg = if sig.is_some() {
                    "forensics probe cancelled by mid-settle signal; cleanup unconfirmed"
                } else {
                    "forensics probe exceeded settle cutoff; cleanup unconfirmed"
                };
                (none(ProbeCleanup::Unconfirmed(msg)), sig)
            }
        }
    }
}

impl Drop for ActiveProbe {
    fn drop(&mut self) {
        self.signal_discard_all();
    }
}

fn cleanup_staging(base_fd: RawFd, stage_fd: RawFd, stage_name: &OsStr) -> bool {
    for fname in ["tree.json", "stack.txt"] {
        if matches!(os::unlinkat(stage_fd, OsStr::new(fname)), Err(e) if e.kind() != io::ErrorKind::NotFound)
        {
            return false;
        }
    }
    !matches!(os::unlinkat_dir(base_fd, stage_name), Err(e) if e.kind() != io::ErrorKind::NotFound)
}

fn normalize_system_aliases(path: PathBuf) -> PathBuf {
    #[cfg(target_os = "macos")]
    for (alias, real) in [("/tmp", "/private/tmp"), ("/var", "/private/var")] {
        if let Ok(rest) = path.strip_prefix(alias) {
            return Path::new(real).join(rest);
        }
    }
    path
}

/// Open or create `base_dir` without following symlink components (macOS `/tmp` and `/var` normalized).
fn open_forensic_base_dir(base_dir: &Path) -> io::Result<OwnedFd> {
    if base_dir.as_os_str().is_empty() {
        return Err(io::Error::from(io::ErrorKind::InvalidInput));
    }
    let abs = if base_dir.is_absolute() {
        base_dir.to_path_buf()
    } else {
        std::env::current_dir()?.join(base_dir)
    };
    let mut cur = os::open_dir(Path::new("/"))?;
    for comp in normalize_system_aliases(abs).components() {
        let seg = match comp {
            Component::RootDir | Component::CurDir => continue,
            Component::Normal(s) => s,
            _ => return Err(io::Error::from(io::ErrorKind::InvalidInput)),
        };
        cur = match os::openat_dir_nofollow(cur.as_raw_fd(), seg) {
            Ok(fd) => fd,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                if let Err(me) = os::mkdirat_mode(cur.as_raw_fd(), seg, 0o700)
                    && me.kind() != io::ErrorKind::AlreadyExists
                {
                    return Err(me);
                }
                os::openat_dir_nofollow(cur.as_raw_fd(), seg)?
            }
            Err(e) => return Err(e),
        };
    }
    os::fstat(cur.as_raw_fd())?
        .is_dir()
        .then_some(cur)
        .ok_or_else(|| io::Error::other("forensic base is not a directory"))
}

fn run_probe_worker(
    base_dir: &Path,
    pgid: i32,
    shared: &ProbeShared,
    #[cfg(test)] mut hooks: ProbeTestHooks,
) -> ProbeFinalizeOutcome {
    #[cfg(test)]
    TEST_FAIL_FSYNC.with(|c| c.set(hooks.fail_fsync_target));
    let mut done_gen: u64 = 0;
    loop {
        let next_gen = {
            let mut g = shared.ctrl.lock().expect("probe ctrl");
            loop {
                match (g.terminal, g.armed_gen) {
                    (Some(TerminalDecision::Publish(p)), Some(ag)) if p == ag && p > done_gen => {
                        break p;
                    }
                    (Some(_), _) => {
                        return ProbeFinalizeOutcome {
                            published: None,
                            cleanup: g.cleanup(),
                        };
                    }
                    (None, Some(ag)) if ag > done_gen => break ag,
                    (None, _) => g = shared.cvar.wait(g).expect("probe cvar"),
                }
            }
        };
        done_gen = next_gen;
        if let Some(path) = run_single_generation(
            base_dir,
            pgid,
            next_gen,
            shared,
            #[cfg(test)]
            &mut hooks,
        ) {
            return ProbeFinalizeOutcome {
                published: Some(path),
                cleanup: shared.ctrl.lock().expect("probe ctrl").cleanup(),
            };
        }
    }
}

fn build_tree_census(pgid: i32) -> (Option<i32>, String) {
    let uid = os::geteuid();
    let mut members: Vec<_> = os::list_pgid_forensic_candidates(pgid, CENSUS_MEMBER_LIMIT)
        .into_iter()
        .filter_map(os::process_identity)
        .filter(|id| id.pgid == pgid && id.uid == uid)
        .collect();
    members.sort_by_key(|m| (m.pid != pgid, m.pid));
    let truncated = members.len() > CENSUS_MEMBER_LIMIT;
    members.truncate(CENSUS_MEMBER_LIMIT);
    let target_pid = members
        .iter()
        .find(|m| m.pid == pgid && !m.is_zombie)
        .map(|m| m.pid);
    let rows: Vec<Value> = members
        .iter()
        .map(|m| {
            let base = Path::new(&m.comm)
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or(&m.comm);
            json!({
                "pid": m.pid, "ppid": m.ppid, "pgid": m.pgid, "uid": m.uid,
                "start_utc": os::format_utc_iso8601(m.start_sec, m.start_usec.max(0) as u32),
                "basename": base.chars().take(256).collect::<String>(),
            })
        })
        .collect();
    (
        target_pid,
        format!(
            "{}\n",
            json!({ "pgid": pgid, "members": rows, "truncated": truncated })
        ),
    )
}

fn run_single_generation(
    base_dir: &Path,
    pgid: i32,
    my_gen: u64,
    shared: &ProbeShared,
    #[cfg(test)] hooks: &mut ProbeTestHooks,
) -> Option<PathBuf> {
    if !shared.is_gen_active(my_gen) {
        return None;
    }
    #[cfg(test)]
    shared.generations_executed.lock().unwrap().push(my_gen);

    let base_fd = open_forensic_base_dir(base_dir).ok()?;
    let nonce = os::random_hex(8);
    let stage_name = OsString::from(format!(".forensics-staging-{}-{nonce}", os::getpid()));
    #[cfg(test)]
    let final_name = hooks
        .override_final_name
        .take()
        .unwrap_or_else(|| OsString::from(format!("headless-forensics-{nonce}")));
    #[cfg(not(test))]
    let final_name = OsString::from(format!("headless-forensics-{nonce}"));

    os::mkdirat_mode(base_fd.as_raw_fd(), &stage_name, 0o700).ok()?;
    let Some(stage_fd) = os::openat_dir_nofollow(base_fd.as_raw_fd(), &stage_name)
        .ok()
        .filter(|fd| os::fstat(fd.as_raw_fd()).is_ok_and(|st| st.is_dir()))
    else {
        if matches!(os::unlinkat_dir(base_fd.as_raw_fd(), &stage_name), Err(e) if e.kind() != io::ErrorKind::NotFound)
        {
            shared.note_unconfirmed("probe staging dir created before open failed removal");
        }
        return None;
    };
    let _ = os::fchmod_fd(stage_fd.as_raw_fd(), 0o700);
    let (bfd, sfd) = (base_fd.as_raw_fd(), stage_fd.as_raw_fd());

    let run_hook = (|| -> Option<bool> {
        let (target_pid, tree_bytes) = build_tree_census(pgid);
        if !shared.is_gen_active(my_gen) {
            return Some(true);
        }
        if write_private_file_at(sfd, "tree.json", tree_bytes.as_bytes()).is_err() {
            return Some(false);
        }
        #[cfg(test)]
        if let Some(h) = hooks.before_sample_spawn.take() {
            h();
        }
        if !shared.is_gen_active(my_gen) {
            return Some(true);
        }
        let sample = target_pid.map_or_else(
            || StackSample::unavailable("no_live_same_uid_leader"),
            |tpid| {
                capture_stack_bounded(
                    tpid,
                    my_gen,
                    shared,
                    #[cfg(test)]
                    hooks,
                )
            },
        );
        if !sample.reap_confirmed {
            shared.note_unconfirmed("sample helper reap unconfirmed");
        }
        if !shared.is_gen_active(my_gen) {
            return Some(true);
        }
        let (_, stack) = build_stack_artifact(
            &sample.bytes,
            sample.truncated,
            sample.unavailable,
            target_pid,
        );
        if write_private_file_at(sfd, "stack.txt", &stack).is_err()
            || sync_staging_fd(sfd, "stage_dir").is_err()
        {
            return Some(false);
        }
        #[cfg(test)]
        if let Some(h) = hooks.at_staging_ready.take() {
            h();
        }
        let publish = {
            let mut g = shared.ctrl.lock().expect("probe ctrl");
            while g.terminal.is_none() && g.armed_gen == Some(my_gen) {
                g = shared.cvar.wait(g).expect("probe cvar");
            }
            matches!(g.terminal, Some(TerminalDecision::Publish(p)) if p == my_gen && g.armed_gen == Some(p))
        };
        if publish && os::renameat_noreplace(bfd, &stage_name, bfd, &final_name).is_ok() {
            return None;
        }
        Some(!publish)
    })();

    let Some(call_hook) = run_hook else {
        return Some(base_dir.join(&final_name));
    };
    #[cfg(test)]
    if call_hook && let Some(h) = hooks.before_discard_rmdir.as_deref() {
        h();
    }
    #[cfg(not(test))]
    let _ = call_hook;
    if !cleanup_staging(bfd, sfd, &stage_name) {
        shared.note_unconfirmed("failed to remove private forensics staging directory");
    }
    None
}

/// Distinguish actual call-stack frames from header/Thread_ preambles and Linux sentinels
/// strictly within the retained `<= STACK_BYTE_LIMIT` prefix.
pub(crate) fn has_real_stack_frames(raw: &[u8]) -> bool {
    let text = String::from_utf8_lossy(&raw[..raw.len().min(STACK_BYTE_LIMIT)]);
    let mut in_cg = false;
    for line in text.lines() {
        let t = line.trim();
        if t.is_empty() {
            continue;
        }
        if !in_cg {
            let linux_sym = t
                .strip_prefix("[<")
                .and_then(|s| s.split_once("] "))
                .map(|(_, r)| r.trim())
                .is_some_and(|s| !s.is_empty() && s != "0x0" && s != "0xffffffffffffffff");
            if linux_sym || (t.contains("+0x") && t.contains("/0x")) {
                return true;
            }
            in_cg = t == "Call graph:";
            continue;
        }
        if !line.starts_with([' ', '\t']) {
            in_cg = false;
            continue;
        }
        let body = line.trim_start_matches([' ', '\t', '+', '!', ':', '|']);
        let mut parts = body.split_whitespace();
        if let (Some(cnt), Some(sym)) = (parts.next(), parts.next())
            && !cnt.is_empty()
            && cnt.bytes().all(|b| b.is_ascii_digit())
            && !sym.starts_with("Thread_")
            && body
                .split_once("(in ")
                .and_then(|(_, r)| r.split_once(')'))
                .is_some_and(|(img, _)| !img.trim().is_empty())
        {
            return true;
        }
    }
    false
}

fn append_bounded_footer(raw: &[u8], footer: &str) -> Vec<u8> {
    let fb = footer.as_bytes();
    if raw.is_empty() {
        return fb.to_vec();
    }
    let nl = usize::from(!raw.ends_with(b"\n"));
    let prefix = &raw[..raw
        .len()
        .min(STACK_BYTE_LIMIT.saturating_sub(fb.len() + nl))];
    let mut out = Vec::with_capacity(prefix.len() + nl + fb.len());
    out.extend_from_slice(prefix);
    if nl == 1 {
        out.push(b'\n');
    }
    out.extend_from_slice(fb);
    out
}

/// Classify and format `stack.txt` (`<= 256 KiB`), distinguishing real frames, clipped,
/// zero frames, and unavailable.
pub(crate) fn build_stack_artifact(
    raw: &[u8],
    truncated: bool,
    unavailable: Option<&'static str>,
    target_pid: Option<i32>,
) -> (StackStatus, Vec<u8>) {
    let pid = target_pid.unwrap_or(0);
    if let Some(reason) = unavailable {
        let f = format!(
            "[headless-exec] sample_status=unavailable reason={reason} target_pid={pid} raw_bytes={}\n",
            raw.len()
        );
        return (
            StackStatus::Unavailable(reason),
            append_bounded_footer(raw, &f),
        );
    }
    let clipped = truncated || raw.len() > STACK_BYTE_LIMIT;
    if has_real_stack_frames(raw) {
        if !clipped {
            return (StackStatus::RealFrames, raw.to_vec());
        }
        let f = format!(
            "[headless-exec] sample_status=clipped target_pid={pid} cap_bytes={STACK_BYTE_LIMIT}\n"
        );
        let out = append_bounded_footer(raw, &f);
        if has_real_stack_frames(&out) {
            return (StackStatus::Clipped, out);
        }
    }
    let f = format!(
        "[headless-exec] sample_status=zero_frames target_pid={pid} raw_bytes={} clipped={clipped}\n",
        raw.len()
    );
    (StackStatus::ZeroFrames, append_bounded_footer(raw, &f))
}

fn sync_staging_fd(fd: RawFd, _target: &str) -> io::Result<()> {
    #[cfg(test)]
    if TEST_FAIL_FSYNC.with(std::cell::Cell::get) == Some(_target) {
        return Err(io::Error::from_raw_os_error(libc::EIO));
    }
    os::fsync_fd(fd)
}

fn write_private_file_at(dir_fd: RawFd, name: &str, bytes: &[u8]) -> io::Result<()> {
    let fd = os::openat_nofollow(
        dir_fd,
        OsStr::new(name),
        libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL,
        0o600,
    )?;
    os::write_all_raw(fd.as_raw_fd(), bytes)?;
    let st = os::fstat(fd.as_raw_fd())?;
    if !st.is_reg() || (st.mode & 0o777) != 0o600 {
        return Err(io::Error::other(
            "forensics artifact mode verification failed",
        ));
    }
    sync_staging_fd(fd.as_raw_fd(), name)
}

#[derive(Default)]
struct StackSample {
    bytes: Vec<u8>,
    truncated: bool,
    unavailable: Option<&'static str>,
    reap_confirmed: bool,
}

impl StackSample {
    fn unavailable(reason: &'static str) -> Self {
        Self {
            unavailable: Some(reason),
            reap_confirmed: true,
            ..Default::default()
        }
    }
}

/// Bounded read (`<= STACK_BYTE_LIMIT` retained + overflow detection) shared by Darwin
/// `/usr/bin/sample` pipes and Linux `/proc/<pid>/stack` descriptors.
fn read_bounded_stack_fd(
    fd: RawFd,
    shared: &ProbeShared,
    my_gen: u64,
) -> (Vec<u8>, bool, bool, Option<io::Error>) {
    let (mut buf, mut chunk) = (Vec::new(), [0u8; 4096]);
    loop {
        if !shared.is_gen_active(my_gen) {
            return (buf, false, false, None);
        }
        match os::read_raw(fd, &mut chunk) {
            Ok(0) => return (buf, true, false, None),
            Ok(n) => {
                let rem = STACK_BYTE_LIMIT.saturating_sub(buf.len());
                buf.extend_from_slice(&chunk[..n.min(rem)]);
                if n > rem {
                    return (buf, false, true, None);
                }
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                let _ = os::poll_readable(fd, 10);
            }
            Err(e) => return (buf, true, false, Some(e)),
        }
    }
}

#[cfg(any(target_os = "linux", test))]
pub(crate) fn classify_proc_stack_error(err: &io::Error) -> &'static str {
    match err.raw_os_error() {
        Some(libc::EACCES | libc::EPERM) => "proc_stack_permission_denied",
        Some(libc::ENOENT | libc::ESRCH) => "proc_stack_not_found",
        _ => "proc_stack_read_failed",
    }
}

#[cfg(target_os = "macos")]
fn reap_sampler_serialized(
    shared: &ProbeShared,
    my_gen: u64,
    initial_kill: bool,
    #[cfg(test)] after_reap_before_clear: Option<&(dyn Fn() + Send + Sync)>,
) -> bool {
    const BACKOFF_US: [u64; 4] = [500, 1_000, 2_000, 5_000];
    let start = std::time::Instant::now();
    let deadline = start + SAMPLE_REAP_CAP;
    let (mut sent_kill, mut step) = (false, 0usize);
    let mut backoff = || {
        std::thread::sleep(Duration::from_micros(BACKOFF_US[step.min(3)]));
        step += 1;
    };

    let consumed = loop {
        {
            let mut g = shared.ctrl.lock().expect("probe ctrl");
            let inactive = !g.is_gen_active(my_gen);
            let Some(ref mut a) = g.sampler else {
                return true;
            };
            let expired = std::time::Instant::now() >= deadline;
            if !sent_kill
                && (initial_kill || inactive || expired || start.elapsed() >= SAMPLE_KILL_GRACE)
            {
                let _ = a.signal(libc::SIGKILL);
                sent_kill = true;
            }
            let obs = a.observe();
            if matches!(obs, Err(ref e) if e.raw_os_error() == Some(libc::ECHILD)) {
                g.sampler = None;
                return false;
            }
            if (matches!(obs, Ok(Some(_))) && a.has_non_leader_members() == Some(false)) || expired
            {
                match a.consume() {
                    Ok(Some(_ws)) => {
                        #[cfg(test)]
                        {
                            *shared.last_sampler_status.lock().unwrap() = Some(_ws);
                            if let Some(h) = after_reap_before_clear {
                                h();
                            }
                        }
                        break g.sampler.take().expect("sampler");
                    }
                    Err(e) if e.raw_os_error() == Some(libc::ECHILD) => {
                        g.sampler = None;
                        return false;
                    }
                    _ if expired => return false,
                    _ => {}
                }
            } else if sent_kill {
                let _ = a.signal(libc::SIGKILL);
            }
        }
        backoff();
    };
    while !consumed.confirm_group_empty() {
        if std::time::Instant::now() >= deadline {
            return false;
        }
        backoff();
    }
    true
}

#[cfg(target_os = "macos")]
fn capture_stack_bounded(
    target_pid: i32,
    my_gen: u64,
    shared: &ProbeShared,
    #[cfg(test)] hooks: &mut ProbeTestHooks,
) -> StackSample {
    let Ok((r_fd, w_fd)) = os::pipe_cloexec() else {
        return StackSample::unavailable("sample_pipe_failed");
    };
    if os::set_nonblocking_private(r_fd.as_raw_fd(), true).is_err() {
        return StackSample::unavailable("sample_pipe_failed");
    }
    let prog = CString::new("/usr/bin/sample").expect("static");
    let pid_s = target_pid.to_string();
    let argv: Vec<_> = ["sample", &pid_s, "0", "-mayDie", "-file", "/dev/stdout"]
        .into_iter()
        .map(|s| CString::new(s).expect("static"))
        .collect();
    let envp: Vec<_> = std::env::vars_os()
        .filter(|(k, _)| k != OsStr::new("HEADLESS_EXPECTED_PPID"))
        .filter_map(|(k, v)| CString::new([k.as_bytes(), b"=", v.as_bytes()].concat()).ok())
        .collect();

    if !shared.is_gen_active(my_gen) {
        return StackSample {
            reap_confirmed: true,
            ..Default::default()
        };
    }
    // Spawn strictly OUTSIDE `Mutex<ProbeControl>` so `SIGTERM` / discard never blocks on spawn.
    let Ok(pid) = os::posix_spawn_helper(&prog, &argv, &envp, Some(w_fd.as_raw_fd())) else {
        return StackSample::unavailable("sample_spawn_failed");
    };
    drop(w_fd);
    let anchor = os::ChildAnchor::new(pid, true);

    #[cfg(test)]
    if let Some(h) = hooks.after_sample_spawn_before_register.take() {
        h(pid);
    }

    // Late registration honors discard/stale generations immediately via `ChildAnchor`.
    let rejected = {
        let mut g = shared.ctrl.lock().expect("probe ctrl");
        if g.is_gen_active(my_gen) {
            g.sampler = Some(anchor);
            None
        } else {
            Some(anchor)
        }
    };
    if let Some(mut stale) = rejected {
        drop(r_fd);
        return StackSample {
            reap_confirmed: stale
                .terminate_and_reap_sync(Duration::ZERO, SAMPLE_REAP_CAP)
                .1,
            ..Default::default()
        };
    }

    #[cfg(test)]
    if let Some(h) = hooks.during_sample_capture.take() {
        h();
    }

    let (bytes, eof, truncated, _) = read_bounded_stack_fd(r_fd.as_raw_fd(), shared, my_gen);
    drop(r_fd);
    let reap_confirmed = reap_sampler_serialized(
        shared,
        my_gen,
        !eof,
        #[cfg(test)]
        hooks.after_sample_reap_before_clear.as_deref(),
    );
    StackSample {
        bytes,
        truncated,
        unavailable: None,
        reap_confirmed,
    }
}

#[cfg(target_os = "linux")]
fn capture_stack_bounded(
    target_pid: i32,
    my_gen: u64,
    shared: &ProbeShared,
    #[cfg(test)] _hooks: &mut ProbeTestHooks,
) -> StackSample {
    if !shared.is_gen_active(my_gen) {
        return StackSample {
            reap_confirmed: true,
            ..Default::default()
        };
    }
    let path = PathBuf::from(format!("/proc/{target_pid}/stack"));
    let fd = match os::open_raw_nofollow(&path, libc::O_RDONLY, 0) {
        Ok(fd) => fd,
        Err(err) => return StackSample::unavailable(classify_proc_stack_error(&err)),
    };
    let (bytes, _, truncated, io_err) = read_bounded_stack_fd(fd.as_raw_fd(), shared, my_gen);
    StackSample {
        unavailable: io_err
            .as_ref()
            .filter(|_| bytes.is_empty())
            .map(classify_proc_stack_error),
        bytes,
        truncated,
        reap_confirmed: true,
    }
}

pub fn resolve_forensic_base(cfg_dir: Option<&Path>) -> PathBuf {
    normalize_system_aliases(cfg_dir.map(Path::to_path_buf).unwrap_or_else(|| {
        std::env::var_os("TMPDIR")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/tmp"))
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::process::CommandExt;
    use std::sync::mpsc;

    async fn finalize_test(
        probe: ActiveProbe,
        publish_gen: Option<u64>,
        deadline: Instant,
    ) -> ProbeFinalizeOutcome {
        let mut s1 =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).unwrap();
        let mut s2 =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::interrupt()).unwrap();
        let mut s3 =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::hangup()).unwrap();
        let mut s4 = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::quit()).unwrap();
        probe
            .finalize_cancellable(publish_gen, deadline, [&mut s1, &mut s2, &mut s3, &mut s4])
            .await
            .0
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

    #[test]
    fn b4_timed_zero_probe_starts_control() {
        if let Ok(mode) = std::env::var("HX_B4_PROBE_MODE") {
            let fdir = PathBuf::from(std::env::var("HX_B4_PROBE_FDIR").unwrap());
            let witness = PathBuf::from(std::env::var("HX_B4_PROBE_WITNESS").unwrap());
            let args: Vec<OsString> = match mode.as_str() {
                "quiescent_true" => [
                    "--idle-timeout",
                    "180",
                    "--wall-timeout",
                    "900",
                    "--forensics",
                    "auto",
                    "--forensic-budget",
                    "0.25",
                    "--forensic-dir",
                    fdir.to_str().unwrap(),
                    "--",
                    "/usr/bin/true",
                ]
                .into_iter()
                .map(OsString::from)
                .collect(),
                "quiescent_loop" => [
                    "--idle-timeout",
                    "180",
                    "--wall-timeout",
                    "900",
                    "--forensics",
                    "auto",
                    "--forensic-budget",
                    "0.25",
                    "--forensic-dir",
                    fdir.to_str().unwrap(),
                    "--",
                    "/bin/sleep",
                    "0.03",
                ]
                .into_iter()
                .map(OsString::from)
                .collect(),
                "positive_sleeper" => [
                    "--idle-timeout",
                    "0.30",
                    "--wall-timeout",
                    "2.0",
                    "--kill-grace",
                    "0.05",
                    "--forensics",
                    "auto",
                    "--forensic-budget",
                    "0.25",
                    "--forensic-dir",
                    fdir.to_str().unwrap(),
                    "--",
                    "/bin/sleep",
                    "30",
                ]
                .into_iter()
                .map(OsString::from)
                .collect(),
                other => panic!("unexpected HX_B4_PROBE_MODE={other}"),
            };
            os::restore_waitable_sigchld();
            os::block_wrapper_signals();
            let token = os::SingleThreadedToken::acquire_once();
            let crate::cli::Invocation::Run(cfg) = crate::cli::parse_exec_args(&args).unwrap()
            else {
                panic!("expected Invocation::Run");
            };
            let before = PROBE_THREAD_STARTS.load(Ordering::SeqCst);
            let rc = crate::supervisor::run_exec(*cfg, os::getppid(), token);
            let delta = PROBE_THREAD_STARTS.load(Ordering::SeqCst) - before;
            fs::write(&witness, format!("{rc} {delta}\n")).unwrap();
            os::exit_immediate(0);
        }

        let exe = std::env::current_exe().unwrap();
        let root = std::env::temp_dir().join(format!("hx-b4-probe-{}", os::random_hex(6)));
        fs::create_dir_all(&root).unwrap();

        let run_case = |mode: &str| -> (i32, usize, PathBuf) {
            let fdir = root.join(format!("fdir-{mode}"));
            fs::create_dir_all(&fdir).unwrap();
            let witness = root.join(format!("witness-{mode}.txt"));
            let st = std::process::Command::new(&exe)
                .args([
                    "--exact",
                    "probe::tests::b4_timed_zero_probe_starts_control",
                    "--nocapture",
                    "--test-threads=1",
                ])
                .env("HX_B4_PROBE_MODE", mode)
                .env("HX_B4_PROBE_FDIR", &fdir)
                .env("HX_B4_PROBE_WITNESS", &witness)
                .status()
                .unwrap();
            assert!(st.success(), "child harness failed for {mode}: {st}");
            let raw = fs::read_to_string(&witness).unwrap();
            let mut parts = raw.split_whitespace();
            let rc: i32 = parts.next().unwrap().parse().unwrap();
            let starts: usize = parts.next().unwrap().parse().unwrap();
            (rc, starts, fdir)
        };

        // 1a. Quiescent fast `/usr/bin/true` under explicit 180/900: 0 actual hx-probe thread starts.
        let (rc_true, starts_true, fdir_true) = run_case("quiescent_true");
        assert_eq!(rc_true, 0);
        assert_eq!(
            starts_true, 0,
            "quiescent /usr/bin/true must record 0 hx-probe thread starts"
        );
        assert_eq!(fs::read_dir(&fdir_true).unwrap().count(), 0);

        // 1b. Quiescent 30 ms child entering Tokio watchdog with armed timers well before 180s-250ms:
        // must STILL record 0 actual hx-probe thread starts (catches eager-start+discard bugs!).
        let (rc_loop, starts_loop, fdir_loop) = run_case("quiescent_loop");
        assert_eq!(rc_loop, 0);
        assert_eq!(
            starts_loop, 0,
            "quiescent watchdog completion before arm threshold must record 0 hx-probe thread starts"
        );
        assert_eq!(fs::read_dir(&fdir_loop).unwrap().count(), 0);

        // 2. Positive sleeper control crossing min(250 ms, 300 ms / 2) = 150 ms arm threshold:
        // must record >= 1 real hx-probe thread start and publish bounded evidence.
        let (rc_pos, starts_pos, fdir_pos) = run_case("positive_sleeper");
        assert_eq!(rc_pos, 124);
        assert!(
            starts_pos >= 1,
            "positive sleeper crossing arm threshold must record >= 1 hx-probe thread start (got {starts_pos})"
        );
        assert_eq!(fs::read_dir(&fdir_pos).unwrap().count(), 1);

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn staging_fsync_failure_blocks_publication() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let mut child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let t0 = std::time::Instant::now();
        while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
            std::thread::sleep(Duration::from_millis(1));
        }

        for fail_target in ["tree.json", "stack.txt", "stage_dir"] {
            let dir = std::env::temp_dir().join(format!("hx-fsync-fail-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let sample_reached = Arc::new(std::sync::atomic::AtomicBool::new(false));
            let sr = Arc::clone(&sample_reached);
            let probe = ActiveProbe::start_inner(
                &dir,
                cpid,
                1,
                ProbeTestHooks {
                    before_sample_spawn: Some(Arc::new(move || {
                        sr.store(true, std::sync::atomic::Ordering::SeqCst);
                    })),
                    fail_fsync_target: Some(fail_target),
                    ..Default::default()
                },
            )
            .unwrap();
            let out = rt.block_on(finalize_test(
                probe,
                Some(1),
                Instant::now() + Duration::from_millis(500),
            ));
            assert_eq!(
                out.published, None,
                "failed {fail_target} fsync must abort publication"
            );
            assert_eq!(
                out.cleanup,
                ProbeCleanup::Confirmed,
                "failed {fail_target} fsync must cleanly remove staging"
            );
            assert_eq!(
                fs::read_dir(&dir).unwrap().count(),
                0,
                "failed {fail_target} fsync must leave zero staging or published artifacts"
            );
            if fail_target == "tree.json" {
                assert!(
                    !sample_reached.load(std::sync::atomic::Ordering::SeqCst),
                    "tree.json fsync failure must abort before sampling"
                );
            }
            let _ = fs::remove_dir_all(&dir);
        }

        // Positive control: uninjected fsync publishes cleanly with 0700/0600 files.
        let dir_ok = std::env::temp_dir().join(format!("hx-fsync-ok-{}", os::random_hex(6)));
        fs::create_dir_all(&dir_ok).unwrap();
        let (ok_rx, ok_tx, ok_hook) = make_gate();
        let probe_ok = ActiveProbe::start_inner(
            &dir_ok,
            cpid,
            1,
            ProbeTestHooks {
                at_staging_ready: Some(ok_hook),
                ..Default::default()
            },
        )
        .unwrap();
        ok_rx.recv_timeout(Duration::from_secs(5)).unwrap();
        let _ = ok_tx.try_send(());
        let out_ok = rt.block_on(finalize_test(
            probe_ok,
            Some(1),
            Instant::now() + Duration::from_millis(500),
        ));
        let pub_dir = out_ok.published.expect("healthy fsync must publish");
        assert_eq!(out_ok.cleanup, ProbeCleanup::Confirmed);
        assert!(pub_dir.join("tree.json").is_file());
        assert!(pub_dir.join("stack.txt").is_file());
        let _ = fs::remove_dir_all(&dir_ok);

        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
    }

    #[test]
    fn qa_06_probe_skips_sampling_when_no_same_uid_member() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hx-qa06-{}", os::random_hex(6)));
        fs::create_dir_all(&dir).unwrap();
        let probe = ActiveProbe::start(&dir, 999_999, 1).unwrap();
        let res = rt
            .block_on(finalize_test(
                probe,
                None,
                Instant::now() + Duration::from_millis(100),
            ))
            .cleanup;
        assert_eq!(res, ProbeCleanup::Confirmed);
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn stack_classification_distinguishes_real_clipped_zero_and_unavailable() {
        let darwin_real = b"Call graph:\n    100 Thread_1\n      +100 main (in sleep)\n";
        let (st, art) = build_stack_artifact(darwin_real, false, None, Some(123));
        assert_eq!(st, StackStatus::RealFrames);
        assert_eq!(art, darwin_real);

        let linux_real = b"[<0>] do_wait+0x120/0x240\n";
        let (st_l, art_l) = build_stack_artifact(linux_real, false, None, Some(123));
        assert_eq!(st_l, StackStatus::RealFrames);
        assert_eq!(art_l, linux_real);

        let mut clipped_in = darwin_real.to_vec();
        clipped_in.resize(STACK_BYTE_LIMIT, b' ');
        let (st_c, art_c) = build_stack_artifact(&clipped_in, true, None, Some(123));
        assert_eq!(st_c, StackStatus::Clipped);
        assert!(art_c.len() <= STACK_BYTE_LIMIT);
        assert!(String::from_utf8_lossy(&art_c).contains("sample_status=clipped"));
        assert!(has_real_stack_frames(&art_c));

        let header_only = b"Sampling process 123 for 1 seconds\nCall graph:\n";
        let (st_z1, art_z1) = build_stack_artifact(header_only, false, None, Some(123));
        assert_eq!(st_z1, StackStatus::ZeroFrames);
        assert!(String::from_utf8_lossy(&art_z1).contains("sample_status=zero_frames"));

        let thread_only = b"Call graph:\n    100 Thread_12345   DispatchQueue_1: main (in libdispatch.dylib)\nBinary Images:\n    100 main (in sleep)\n";
        assert!(!has_real_stack_frames(thread_only));
        assert_eq!(
            build_stack_artifact(thread_only, false, None, Some(123)).0,
            StackStatus::ZeroFrames
        );

        let linux_sentinel = b"[<0>] 0x0\n[<ffffffffffffffff>] 0xffffffffffffffff\n";
        assert!(!has_real_stack_frames(linux_sentinel));

        let mut late_frame = vec![b' '; STACK_BYTE_LIMIT];
        late_frame.extend_from_slice(b"\nCall graph:\n    +100 main (in sleep)\n");
        let (st_z3, art_z3) = build_stack_artifact(&late_frame, true, None, Some(123));
        assert_eq!(st_z3, StackStatus::ZeroFrames);
        assert!(art_z3.len() <= STACK_BYTE_LIMIT);
        assert!(String::from_utf8_lossy(&art_z3).contains("sample_status=zero_frames"));

        assert_eq!(
            classify_proc_stack_error(&io::Error::from_raw_os_error(libc::EACCES)),
            "proc_stack_permission_denied"
        );
        assert_eq!(
            classify_proc_stack_error(&io::Error::from_raw_os_error(libc::EPERM)),
            "proc_stack_permission_denied"
        );
        assert_eq!(
            classify_proc_stack_error(&io::Error::from_raw_os_error(libc::ENOENT)),
            "proc_stack_not_found"
        );
        assert_eq!(
            classify_proc_stack_error(&io::Error::from_raw_os_error(libc::ESRCH)),
            "proc_stack_not_found"
        );
        let (st_u, art_u) =
            build_stack_artifact(b"", false, Some("proc_stack_permission_denied"), Some(123));
        assert_eq!(
            st_u,
            StackStatus::Unavailable("proc_stack_permission_denied")
        );
        assert!(
            String::from_utf8_lossy(&art_u)
                .contains("sample_status=unavailable reason=proc_stack_permission_denied")
        );
    }

    #[test]
    fn bounded_fd_reader_caps_at_256kib_and_detects_exact_vs_clipped() {
        let shared = ProbeShared {
            ctrl: Mutex::new(ProbeControl {
                armed_gen: Some(1),
                latest_gen: 1,
                terminal: None,
                sampler: None,
                unconfirmed_reason: None,
            }),
            cvar: Condvar::new(),
            sample_kill_count: std::sync::atomic::AtomicUsize::new(0),
            last_sampler_status: Mutex::new(None),
            generations_executed: Mutex::new(Vec::new()),
        };

        let (r1, w1) = os::pipe_cloexec().unwrap();
        let writer1 = std::thread::spawn(move || {
            let data = vec![b'A'; STACK_BYTE_LIMIT];
            os::write_all_raw(w1.as_raw_fd(), &data).unwrap();
        });
        let (b1, eof1, trunc1, err1) = read_bounded_stack_fd(r1.as_raw_fd(), &shared, 1);
        writer1.join().unwrap();
        assert_eq!(b1.len(), STACK_BYTE_LIMIT);
        assert!(eof1 && !trunc1 && err1.is_none());

        let (r2, w2) = os::pipe_cloexec().unwrap();
        let writer2 = std::thread::spawn(move || {
            let data = vec![b'B'; STACK_BYTE_LIMIT + 32];
            let _ = os::write_all_raw(w2.as_raw_fd(), &data);
        });
        let (b2, eof2, trunc2, err2) = read_bounded_stack_fd(r2.as_raw_fd(), &shared, 1);
        drop(r2);
        writer2.join().unwrap();
        assert_eq!(b2.len(), STACK_BYTE_LIMIT);
        assert!(!eof2 && trunc2 && err2.is_none());
    }

    #[test]
    fn forensic_base_dir_rejects_symlink_and_coalesces_generations() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let root = std::env::temp_dir().join(format!("hx-sym-{}", os::random_hex(6)));
        let external = root.join("external");
        let redirect = root.join("redirect");
        fs::create_dir_all(&external).unwrap();
        std::os::unix::fs::symlink(&external, &redirect).unwrap();
        let probe_sym = ActiveProbe::start(&redirect, 999_999, 1).unwrap();
        let out_sym = rt.block_on(finalize_test(
            probe_sym,
            Some(1),
            Instant::now() + Duration::from_millis(300),
        ));
        assert_eq!(out_sym.published, None);
        assert_eq!(out_sym.cleanup, ProbeCleanup::Confirmed);
        assert_eq!(fs::read_dir(&external).unwrap().count(), 0);
        let _ = fs::remove_dir_all(&root);

        let dir = std::env::temp_dir().join(format!("hx-coal-{}", os::random_hex(6)));
        fs::create_dir_all(&dir).unwrap();
        let (ready_rx, ready_tx, ready_hook) = make_gate();
        let probe = ActiveProbe::start_inner(
            &dir,
            999_999,
            1,
            ProbeTestHooks {
                at_staging_ready: Some(ready_hook),
                ..Default::default()
            },
        )
        .unwrap();
        ready_rx.recv_timeout(Duration::from_secs(2)).unwrap();

        probe.discard_generation(1);
        probe.refresh(2);
        probe.refresh(3);
        probe.refresh(4);
        let _ = ready_tx.try_send(());

        let sh_exec = Arc::clone(&probe.shared);
        let out_stale = rt.block_on(finalize_test(
            probe,
            Some(1),
            Instant::now() + Duration::from_millis(300),
        ));
        assert_eq!(out_stale.published, None);
        assert_eq!(out_stale.cleanup, ProbeCleanup::Confirmed);
        let ran = sh_exec.generations_executed.lock().unwrap().clone();
        assert!(
            !ran.contains(&2) && !ran.contains(&3),
            "intermediate gens must coalesce: {ran:?}"
        );
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);

        let (r2_rx, r2_tx, r2_hook) = make_gate();
        let probe2 = ActiveProbe::start_inner(
            &dir,
            999_999,
            1,
            ProbeTestHooks {
                at_staging_ready: Some(r2_hook),
                ..Default::default()
            },
        )
        .unwrap();
        r2_rx.recv_timeout(Duration::from_secs(2)).unwrap();
        probe2.discard_generation(1);
        probe2.refresh(2);
        probe2.refresh(3);
        probe2.refresh(4);
        let sh2 = Arc::clone(&probe2.shared);
        let _ = r2_tx.try_send(());
        let out_ok = rt.block_on(finalize_test(
            probe2,
            Some(4),
            Instant::now() + Duration::from_millis(400),
        ));
        let pub_dir = out_ok
            .published
            .expect("matching generation 4 must publish");
        assert_eq!(out_ok.cleanup, ProbeCleanup::Confirmed);
        assert!(pub_dir.join("tree.json").is_file());
        assert!(pub_dir.join("stack.txt").is_file());
        assert_eq!(*sh2.generations_executed.lock().unwrap(), vec![1, 4]);
        let _ = fs::remove_dir_all(&dir);
    }

    /// Wave 3 Oracle #9 + v2 late-registration and ChildAnchor reaping barriers.
    #[test]
    fn oracle_c6_probe_cancel_races_and_timeout_redaction_modes() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let mut child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let t0 = std::time::Instant::now();
        while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
            std::thread::sleep(Duration::from_millis(1));
        }

        // Barrier (a): Discard before sample spawn -> 0 sample spawned, 0 leftovers, Confirmed.
        {
            let dir = std::env::temp_dir().join(format!("hx-c6a-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let (erx, rtx, hook) = make_gate();
            let probe = ActiveProbe::start_inner(
                &dir,
                cpid,
                1,
                ProbeTestHooks {
                    before_sample_spawn: Some(hook),
                    ..Default::default()
                },
            )
            .unwrap();
            erx.recv_timeout(Duration::from_secs(2)).unwrap();
            let sh = Arc::clone(&probe.shared);
            let rel = std::thread::spawn(move || {
                let dl = std::time::Instant::now() + Duration::from_secs(2);
                while sh.ctrl.lock().unwrap().terminal != Some(TerminalDecision::Discard)
                    && std::time::Instant::now() < dl
                {
                    std::thread::sleep(Duration::from_millis(1));
                }
                let _ = rtx.try_send(());
            });
            let res = rt
                .block_on(finalize_test(
                    probe,
                    None,
                    Instant::now() + Duration::from_millis(500),
                ))
                .cleanup;
            rel.join().unwrap();
            assert_eq!(res, ProbeCleanup::Confirmed);
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);
        }

        // Barrier (a2): Late registration after `posix_spawn` honors discard without blocking ctrl lock!
        #[cfg(target_os = "macos")]
        {
            let dir = std::env::temp_dir().join(format!("hx-c6late-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let (pid_tx, pid_rx) = mpsc::sync_channel::<i32>(1);
            let (rel_tx, rel_rx) = mpsc::sync_channel::<()>(1);
            let rel_m = Mutex::new(Some(rel_rx));
            let late_hook = Arc::new(move |spid: i32| {
                let _ = pid_tx.try_send(spid);
                if let Some(rx) = rel_m.lock().unwrap().take() {
                    let _ = rx.recv_timeout(Duration::from_secs(2));
                }
            });
            let probe = ActiveProbe::start_inner(
                &dir,
                cpid,
                1,
                ProbeTestHooks {
                    after_sample_spawn_before_register: Some(late_hook),
                    ..Default::default()
                },
            )
            .unwrap();
            let spawned_pid = pid_rx.recv_timeout(Duration::from_secs(2)).unwrap();
            assert!(probe.shared.ctrl.try_lock().is_ok());
            probe.discard_generation(1);
            let _ = rel_tx.try_send(());
            let res = rt
                .block_on(finalize_test(
                    probe,
                    None,
                    Instant::now() + Duration::from_millis(500),
                ))
                .cleanup;
            assert_eq!(res, ProbeCleanup::Confirmed);
            assert!(
                !os::pgid_alive(spawned_pid),
                "late-registered sample PGID {spawned_pid} survived discard"
            );
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);
        }

        // Barrier (b): Discard during active `/usr/bin/sample` -> sample PGID killed & reaped, 0 leftovers!
        #[cfg(target_os = "macos")]
        {
            let dir = std::env::temp_dir().join(format!("hx-c6b-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let (erx, rtx, hook) = make_gate();
            let probe = ActiveProbe::start_inner(
                &dir,
                cpid,
                1,
                ProbeTestHooks {
                    during_sample_capture: Some(hook),
                    ..Default::default()
                },
            )
            .unwrap();
            erx.recv_timeout(Duration::from_secs(2)).unwrap();
            let sample_pid = probe
                .shared
                .ctrl
                .lock()
                .unwrap()
                .sampler
                .as_ref()
                .map(os::ChildAnchor::pid);
            let _ = rtx.try_send(());
            let res = rt
                .block_on(finalize_test(
                    probe,
                    None,
                    Instant::now() + Duration::from_millis(500),
                ))
                .cleanup;
            assert_eq!(res, ProbeCleanup::Confirmed);
            if let Some(sp) = sample_pid {
                assert!(!os::pgid_alive(sp), "sample PGID {sp} survived discard");
            }
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);
        }

        // Barrier (d): Idle-reset discard on single thread + sticky unconfirmed cleanup check!
        {
            let dir = std::env::temp_dir().join(format!("hx-c6d-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let (ready_rx, ready_tx, ready_hook) = make_gate();
            let (erx, rtx, hook) = make_gate();
            let probe = ActiveProbe::start_inner(
                &dir,
                999_999,
                1,
                ProbeTestHooks {
                    at_staging_ready: Some(ready_hook),
                    before_discard_rmdir: Some(hook),
                    ..Default::default()
                },
            )
            .unwrap();
            ready_rx.recv_timeout(Duration::from_secs(2)).unwrap();
            probe.discard_generation(1);
            let _ = ready_tx.try_send(());
            erx.recv_timeout(Duration::from_secs(2)).unwrap();
            let _ = rtx.try_send(());
            let res = rt
                .block_on(finalize_test(
                    probe,
                    None,
                    Instant::now() + Duration::from_millis(500),
                ))
                .cleanup;
            assert_eq!(res, ProbeCleanup::Confirmed);
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);

            let dir_u = std::env::temp_dir().join(format!("hx-c6unconf-{}", os::random_hex(6)));
            fs::create_dir_all(&dir_u).unwrap();
            let (u_ready_rx, u_ready_tx, u_ready_hook) = make_gate();
            let dir_u_clone = dir_u.clone();
            let inject_extra = Arc::new(move || {
                for ent in fs::read_dir(&dir_u_clone).unwrap().flatten() {
                    if ent
                        .file_name()
                        .to_string_lossy()
                        .starts_with(".forensics-staging-")
                    {
                        let _ = fs::write(ent.path().join("extra-blocker"), b"x");
                    }
                }
            });
            let probe_u = ActiveProbe::start_inner(
                &dir_u,
                999_999,
                1,
                ProbeTestHooks {
                    at_staging_ready: Some(u_ready_hook),
                    before_discard_rmdir: Some(inject_extra),
                    ..Default::default()
                },
            )
            .unwrap();
            u_ready_rx.recv_timeout(Duration::from_secs(2)).unwrap();
            probe_u.discard_generation(1);
            probe_u.refresh(2);
            let _ = u_ready_tx.try_send(());
            let out_u = rt.block_on(finalize_test(
                probe_u,
                Some(2),
                Instant::now() + Duration::from_millis(400),
            ));
            assert!(out_u.published.is_some(), "matching gen 2 still publishes");
            assert!(
                matches!(out_u.cleanup, ProbeCleanup::Unconfirmed(_)),
                "prior failed discard must latch Unconfirmed: {:?}",
                out_u.cleanup
            );
            let _ = fs::remove_dir_all(&dir_u);
        }

        // Barrier (e): Lock-serialized reap-before-clear via ChildAnchor -> 0 signals after reap!
        #[cfg(target_os = "macos")]
        {
            let dir = std::env::temp_dir().join(format!("hx-c6reap-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let (reap_erx, reap_rtx, reap_hook) = make_gate();
            let probe = ActiveProbe::start_inner(
                &dir,
                cpid,
                1,
                ProbeTestHooks {
                    after_sample_reap_before_clear: Some(reap_hook),
                    ..Default::default()
                },
            )
            .unwrap();
            reap_erx.recv_timeout(Duration::from_secs(4)).unwrap();
            assert!(
                probe.shared.ctrl.try_lock().is_err(),
                "ctrl mutex MUST remain locked between ChildAnchor::consume and sampler=None"
            );
            let sh_q = Arc::clone(&probe.shared);
            let queued_discard = std::thread::spawn(move || {
                let mut g = sh_q.ctrl.lock().expect("probe ctrl");
                g.armed_gen = None;
                g.terminal = Some(TerminalDecision::Discard);
                sh_q.kill_sampler(&mut g);
                sh_q.cvar.notify_all();
            });
            std::thread::sleep(Duration::from_millis(10));
            let _ = reap_rtx.try_send(());
            queued_discard.join().unwrap();
            assert_eq!(
                probe
                    .shared
                    .sample_kill_count
                    .load(std::sync::atomic::Ordering::SeqCst),
                0,
                "queued discard after ChildAnchor::consume MUST send 0 signals!"
            );
            let res = rt
                .block_on(finalize_test(
                    probe,
                    None,
                    Instant::now() + Duration::from_millis(500),
                ))
                .cleanup;
            assert_eq!(res, ProbeCleanup::Confirmed);
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);

            let dir2 = std::env::temp_dir().join(format!("hx-c6live-{}", os::random_hex(6)));
            fs::create_dir_all(&dir2).unwrap();
            let (live_erx, live_rtx, live_hook) = make_gate();
            let probe2 = ActiveProbe::start_inner(
                &dir2,
                cpid,
                1,
                ProbeTestHooks {
                    during_sample_capture: Some(live_hook),
                    ..Default::default()
                },
            )
            .unwrap();
            live_erx.recv_timeout(Duration::from_secs(2)).unwrap();
            let live_spid = probe2
                .shared
                .ctrl
                .lock()
                .unwrap()
                .sampler
                .as_ref()
                .map(os::ChildAnchor::pid)
                .unwrap();
            let sh2 = Arc::clone(&probe2.shared);
            let rel2 = std::thread::spawn(move || {
                let dl = std::time::Instant::now() + Duration::from_secs(2);
                while sh2.ctrl.lock().unwrap().terminal != Some(TerminalDecision::Discard)
                    && std::time::Instant::now() < dl
                {
                    std::thread::sleep(Duration::from_millis(1));
                }
                let _ = live_rtx.try_send(());
            });
            let kill_count_ref = Arc::clone(&probe2.shared);
            let res2 = rt
                .block_on(finalize_test(
                    probe2,
                    None,
                    Instant::now() + Duration::from_millis(500),
                ))
                .cleanup;
            rel2.join().unwrap();
            assert_eq!(res2, ProbeCleanup::Confirmed);
            assert!(
                kill_count_ref
                    .sample_kill_count
                    .load(std::sync::atomic::Ordering::SeqCst)
                    >= 1,
                "live helper discard must signal sample PGID"
            );
            assert!(!os::pgid_alive(live_spid));
            assert_eq!(fs::read_dir(&dir2).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir2);
        }

        // Barrier (c): Discard right at staging ready (BEFORE Publish!) -> 0 published dirs!
        {
            let dir = std::env::temp_dir().join(format!("hx-c6c-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let (erx, rtx, hook) = make_gate();
            let probe = ActiveProbe::start_inner(
                &dir,
                999_999,
                1,
                ProbeTestHooks {
                    at_staging_ready: Some(hook),
                    ..Default::default()
                },
            )
            .unwrap();
            erx.recv_timeout(Duration::from_secs(2)).unwrap();
            let names: Vec<String> = fs::read_dir(&dir)
                .unwrap()
                .flatten()
                .map(|e| e.file_name().to_string_lossy().into_owned())
                .collect();
            assert_eq!(names.len(), 1);
            assert!(
                names[0].starts_with(".forensics-staging-"),
                "premature publish: {names:?}"
            );
            let _ = rtx.try_send(());
            let res = rt
                .block_on(finalize_test(
                    probe,
                    None,
                    Instant::now() + Duration::from_millis(500),
                ))
                .cleanup;
            assert_eq!(res, ProbeCleanup::Confirmed);
            assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
            let _ = fs::remove_dir_all(&dir);
        }

        // Foreign collision safety: `renameat_noreplace` refuses overwrite and cleans staging!
        {
            let dir = std::env::temp_dir().join(format!("hx-c6coll-{}", os::random_hex(6)));
            let foreign = dir.join("headless-forensics-fixed");
            fs::create_dir_all(&foreign).unwrap();
            fs::write(foreign.join("sentinel.txt"), b"keep-me").unwrap();
            let probe = ActiveProbe::start_inner(
                &dir,
                999_999,
                1,
                ProbeTestHooks {
                    override_final_name: Some(OsString::from("headless-forensics-fixed")),
                    ..Default::default()
                },
            )
            .unwrap();
            let out = rt.block_on(finalize_test(
                probe,
                Some(1),
                Instant::now() + Duration::from_millis(300),
            ));
            assert_eq!(out.published, None);
            assert_eq!(out.cleanup, ProbeCleanup::Confirmed);
            assert_eq!(
                fs::read_to_string(foreign.join("sentinel.txt")).unwrap(),
                "keep-me"
            );
            assert!(fs::read_dir(&dir).unwrap().flatten().all(|e| {
                !e.file_name()
                    .to_string_lossy()
                    .starts_with(".forensics-staging-")
            }));
            let _ = fs::remove_dir_all(&dir);
        }

        // On-time Timeout Publish control: synchronize on `at_staging_ready` so normal sampled-frame
        // publication is decoupled from the late-sampler cutoff path; record & assert helper exit status.
        {
            let dir = std::env::temp_dir().join(format!("hx-c6pub-{}", os::random_hex(6)));
            fs::create_dir_all(&dir).unwrap();
            let (ready_rx, ready_tx, ready_hook) = make_gate();
            let probe = ActiveProbe::start_inner(
                &dir,
                cpid,
                1,
                ProbeTestHooks {
                    at_staging_ready: Some(ready_hook),
                    ..Default::default()
                },
            )
            .unwrap();
            let sh = Arc::clone(&probe.shared);
            ready_rx.recv_timeout(Duration::from_secs(5)).unwrap();
            let _ = ready_tx.try_send(());
            let out = rt.block_on(finalize_test(
                probe,
                Some(1),
                Instant::now() + Duration::from_millis(300),
            ));
            let p = out.published.expect("expected Published");
            assert_eq!(out.cleanup, ProbeCleanup::Confirmed);
            assert_eq!(
                fs::metadata(&p).unwrap().permissions().mode() & 0o777,
                0o700
            );
            let tree = p.join("tree.json");
            let stack = p.join("stack.txt");
            assert_eq!(
                fs::metadata(&tree).unwrap().permissions().mode() & 0o777,
                0o600
            );
            assert_eq!(
                fs::metadata(&stack).unwrap().permissions().mode() & 0o777,
                0o600
            );
            let tree_txt = fs::read_to_string(&tree).unwrap();
            let stack_txt = fs::read_to_string(&stack).unwrap();
            let sampler_status = *sh.last_sampler_status.lock().unwrap();
            let kill_count = sh.sample_kill_count.load(Ordering::SeqCst);
            assert!(!stack_txt.is_empty() && stack_txt.len() <= STACK_BYTE_LIMIT);
            #[cfg(target_os = "macos")]
            {
                assert_eq!(
                    kill_count, 0,
                    "on-time sampler path must not trigger cutoff SIGKILL (status={sampler_status:?})"
                );
                assert_eq!(
                    sampler_status,
                    Some(os::WaitStatus::Exited(0)),
                    "on-time Darwin sampler must exit 0 cleanly before publish"
                );
                assert!(
                    has_real_stack_frames(stack_txt.as_bytes()),
                    "on-time Darwin sample (status={sampler_status:?}, kills={kill_count}) should capture real frames: {stack_txt}"
                );
            }
            #[cfg(not(target_os = "macos"))]
            {
                assert_eq!(kill_count, 0);
                assert_eq!(sampler_status, None);
            }
            let doc: Value = serde_json::from_str(&tree_txt).unwrap();
            assert!(doc["members"].as_array().unwrap().len() <= CENSUS_MEMBER_LIMIT);
            let _ = fs::remove_dir_all(&dir);
        }

        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
    }

    /// Separate controlled late-sampler cutoff test: holds `hx-probe` during active sampling until
    /// `finalize_cancellable`'s `phase1_dl` cutoff fires `SIGKILL`, proving helper kill/reap status
    /// is recorded, no sampler leaks, and empty killed output never masquerades as real frames.
    #[cfg(target_os = "macos")]
    #[test]
    fn controlled_late_sampler_cutoff_kills_reaps_and_records_status() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let mut child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let t0 = std::time::Instant::now();
        while t0.elapsed() < Duration::from_secs(2) && os::child_pgid(cpid).ok() != Some(cpid) {
            std::thread::sleep(Duration::from_millis(1));
        }

        let dir = std::env::temp_dir().join(format!("hx-late-cut-{}", os::random_hex(6)));
        fs::create_dir_all(&dir).unwrap();
        let (hold_rx, hold_tx, hold_hook) = make_gate();
        let probe = ActiveProbe::start_inner(
            &dir,
            cpid,
            1,
            ProbeTestHooks {
                during_sample_capture: Some(hold_hook),
                ..Default::default()
            },
        )
        .unwrap();
        let sh = Arc::clone(&probe.shared);
        hold_rx.recv_timeout(Duration::from_secs(2)).unwrap();
        let sample_pid = sh
            .ctrl
            .lock()
            .unwrap()
            .sampler
            .as_ref()
            .map(os::ChildAnchor::pid)
            .expect("sampler anchor must be registered");

        let sh_rel = Arc::clone(&sh);
        let releaser = std::thread::spawn(move || {
            let dl = std::time::Instant::now() + Duration::from_secs(2);
            while sh_rel.sample_kill_count.load(Ordering::SeqCst) == 0
                && std::time::Instant::now() < dl
            {
                std::thread::sleep(Duration::from_millis(1));
            }
            let _ = hold_tx.try_send(());
        });

        // Short 25 ms d_probe_join forces `phase1_dl` (13 ms) cutoff SIGKILL on the active sampler.
        let out = rt.block_on(finalize_test(
            probe,
            Some(1),
            Instant::now() + Duration::from_millis(25),
        ));
        releaser.join().unwrap();

        // Wait briefly for worker reap & staging teardown if `eff_dl` returned before worker exit.
        let wait_dl = std::time::Instant::now() + Duration::from_secs(2);
        while sh.last_sampler_status.lock().unwrap().is_none()
            && std::time::Instant::now() < wait_dl
        {
            std::thread::sleep(Duration::from_millis(2));
        }

        let kills = sh.sample_kill_count.load(Ordering::SeqCst);
        let status = *sh.last_sampler_status.lock().unwrap();
        assert!(
            kills >= 1,
            "late sampler cutoff must deliver >= 1 SIGKILL (kills={kills}, status={status:?})"
        );
        assert_eq!(
            status,
            Some(os::WaitStatus::Signaled(libc::SIGKILL)),
            "late sampler killed by cutoff must record WaitStatus::Signaled(SIGKILL)"
        );
        assert!(
            !os::pgid_alive(sample_pid),
            "killed sampler PGID {sample_pid} must be reaped cleanly"
        );

        match out.published {
            Some(p) => {
                assert_eq!(out.cleanup, ProbeCleanup::Confirmed);
                let stack_txt = fs::read_to_string(p.join("stack.txt")).unwrap();
                assert!(
                    !has_real_stack_frames(stack_txt.as_bytes()),
                    "SIGKILL-aborted empty sample must not pass as real frames: {stack_txt}"
                );
                assert!(
                    stack_txt.contains("sample_status=zero_frames"),
                    "killed 0-frame sample must record explicit zero_frames footer: {stack_txt}"
                );
            }
            None => {
                assert!(
                    matches!(out.cleanup, ProbeCleanup::Unconfirmed(_)),
                    "cutoff expiry without publish must truthfully report Unconfirmed: {:?}",
                    out.cleanup
                );
                let clean_dl = std::time::Instant::now() + Duration::from_secs(2);
                while fs::read_dir(&dir).unwrap().count() != 0
                    && std::time::Instant::now() < clean_dl
                {
                    std::thread::sleep(Duration::from_millis(2));
                }
                assert_eq!(
                    fs::read_dir(&dir).unwrap().count(),
                    0,
                    "worker must remove staging dir after cutoff discard"
                );
            }
        }

        let _ = fs::remove_dir_all(&dir);
        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = child.wait();
    }
}
