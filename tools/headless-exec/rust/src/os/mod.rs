//! Platform-abstracted OS primitives. All `unsafe` code in the crate is confined to `src/os/`.

#![allow(unsafe_code)]

use std::ffi::{CStr, CString, OsStr, OsString};
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, IntoRawFd, OwnedFd, RawFd};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

#[cfg(target_os = "macos")]
mod macos;
#[cfg(target_os = "macos")]
pub use macos::*;

#[cfg(target_os = "linux")]
mod linux;
#[cfg(target_os = "linux")]
pub use linux::*;

static TOKEN_TAKEN: AtomicBool = AtomicBool::new(false);

/// Compile-time linear proof that the process has not yet entered the Tokio runtime
/// or spawned any auxiliary OS threads. Consumed by value when creating the runtime.
pub struct SingleThreadedToken {
    _private: (),
}

impl SingleThreadedToken {
    pub fn acquire_once() -> Self {
        let was_taken = TOKEN_TAKEN.swap(true, Ordering::SeqCst);
        assert!(
            !was_taken,
            "SingleThreadedToken may only be acquired once at process start"
        );
        Self { _private: () }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProcessIdentity {
    pub pid: i32,
    pub ppid: i32,
    pub pgid: i32,
    pub uid: u32,
    pub birth_us: u64,
    pub start_sec: i64,
    pub start_usec: i64,
    pub status: u32,
    pub is_zombie: bool,
    pub comm: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FileStat {
    pub dev: u64,
    pub ino: u64,
    pub mode: u32,
    pub uid: u32,
    pub size: u64,
    pub nlink: u64,
}

impl FileStat {
    pub fn is_reg(&self) -> bool {
        (self.mode & (libc::S_IFMT as u32)) == (libc::S_IFREG as u32)
    }

    pub fn is_dir(&self) -> bool {
        (self.mode & (libc::S_IFMT as u32)) == (libc::S_IFDIR as u32)
    }

    pub fn is_fifo(&self) -> bool {
        (self.mode & (libc::S_IFMT as u32)) == (libc::S_IFIFO as u32)
    }

    pub fn is_sock(&self) -> bool {
        (self.mode & (libc::S_IFMT as u32)) == (libc::S_IFSOCK as u32)
    }
}

/// Returns `Some(true)` iff both FDs have valid `(st_dev, st_ino)` referring to the same file,
/// `Some(false)` iff both are proven distinct, and `None` when identity is ambiguous/uncertain.
pub fn same_file_identity(fd1: RawFd, fd2: RawFd) -> Option<bool> {
    match (fstat(fd1), fstat(fd2)) {
        (Ok(a), Ok(b)) if (a.dev != 0 || a.ino != 0) && (b.dev != 0 || b.ino != 0) => {
            Some(a.dev == b.dev && a.ino == b.ino)
        }
        _ => None,
    }
}

/// Returns `true` iff `fd` aliases an open stdin (0), stdout (1), or stderr (2), or if identity is uncertain.
pub fn is_stdio_alias(fd: RawFd) -> bool {
    [libc::STDIN_FILENO, libc::STDOUT_FILENO, libc::STDERR_FILENO]
        .into_iter()
        .any(|std_fd| fd_is_valid(std_fd) && !matches!(same_file_identity(fd, std_fd), Some(false)))
}

/// Returns `true` iff `fd` is opened with `O_WRONLY` or `O_RDWR` (read-only `F_GETFL` probe).
pub fn fd_is_writable(fd: RawFd) -> io::Result<bool> {
    // SAFETY: `F_GETFL` only reads open file description flags without mutating them.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags < 0 {
        return Err(io::Error::last_os_error());
    }
    let acc = flags & libc::O_ACCMODE;
    Ok(acc == libc::O_WRONLY || acc == libc::O_RDWR)
}

/// Fail-closed runtime single-thread check invoked before any `fork()`.
pub fn assert_single_threaded_for_fork() -> io::Result<()> {
    assert_single_threaded_kernel()
}

/// Returns `true` iff `fd` is a connected socket (`getpeername(2)` succeeds).
pub fn socket_is_connected(fd: RawFd) -> bool {
    // SAFETY: `sockaddr_storage` is a plain C struct safe to zero-initialize.
    let mut addr: libc::sockaddr_storage = unsafe { std::mem::zeroed() };
    let mut len = std::mem::size_of::<libc::sockaddr_storage>() as libc::socklen_t;
    // SAFETY: `addr` and `len` are valid writable pointers for `getpeername`.
    unsafe {
        libc::getpeername(
            fd,
            (&mut addr as *mut libc::sockaddr_storage).cast(),
            &mut len,
        ) == 0
    }
}

/// Pure portable parser for Linux `/proc/self/status` `Threads:` count (unit-tested on all hosts).
#[allow(dead_code)]
pub fn parse_proc_status_threads(status_text: &str) -> io::Result<u32> {
    for line in status_text.lines() {
        if let Some(rest) = line.strip_prefix("Threads:") {
            return rest
                .trim()
                .parse::<u32>()
                .map_err(|_| io::Error::other("malformed Threads field in /proc/self/status"));
        }
    }
    Err(io::Error::other(
        "Threads field missing in /proc/self/status",
    ))
}

/// Pure portable parser for Linux `/proc/<pid>/stat` identity handling embedded spaces,
/// newlines, and parentheses inside `comm` via `rfind(')')` (unit-tested on all hosts).
#[allow(dead_code)]
pub fn parse_proc_stat_identity(
    pid: i32,
    uid: u32,
    stat: &str,
    clk_tck: u64,
) -> Option<ProcessIdentity> {
    if pid <= 1 {
        return None;
    }
    let open = stat.find('(')?;
    let close = stat.rfind(')')?;
    if close <= open {
        return None;
    }
    let comm = stat[open + 1..close].to_owned();
    let after = stat.get(close + 2..)?;
    let rest: Vec<&str> = after.split_whitespace().collect();
    if rest.len() < 20 {
        return None;
    }
    let state_byte = rest[0].as_bytes().first().copied().unwrap_or(0);
    let ppid: i32 = rest[1].parse().ok()?;
    let pgid: i32 = rest[2].parse().ok()?;
    let starttime_ticks: u64 = rest[19].parse().ok()?;
    let hz = clk_tck.max(1) as u128;
    let birth_us = ((starttime_ticks as u128).saturating_mul(1_000_000) / hz) as u64;
    Some(ProcessIdentity {
        pid,
        ppid,
        pgid,
        uid,
        birth_us,
        start_sec: 0,
        start_usec: 0,
        status: state_byte as u32,
        is_zombie: matches!(state_byte, b'Z' | b'X'),
        comm,
    })
}

fn stat_from_libc(st: &libc::stat) -> FileStat {
    FileStat {
        dev: st.st_dev as u64,
        ino: st.st_ino as u64,
        mode: st.st_mode as u32,
        uid: st.st_uid,
        size: st.st_size.max(0) as u64,
        nlink: st.st_nlink as u64,
    }
}

pub fn posix_spawn_exit_code(errno: i32) -> i32 {
    if errno == libc::ENOENT { 127 } else { 126 }
}

pub fn path_to_cstring(p: &Path) -> io::Result<CString> {
    CString::new(p.as_os_str().as_bytes())
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "path contains NUL byte"))
}

pub fn osstr_to_cstring(s: &OsStr) -> io::Result<CString> {
    CString::new(s.as_bytes())
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "string contains NUL byte"))
}

pub fn getpid() -> i32 {
    // SAFETY: getpid() has no preconditions.
    unsafe { libc::getpid() }
}

pub fn getppid() -> i32 {
    // SAFETY: getppid() has no preconditions.
    unsafe { libc::getppid() }
}

pub fn geteuid() -> u32 {
    // SAFETY: geteuid() has no preconditions.
    unsafe { libc::geteuid() }
}

pub fn ignore_sigpipe() {
    // SAFETY: setting SIGPIPE disposition to SIG_IGN is always safe.
    unsafe {
        libc::signal(libc::SIGPIPE, libc::SIG_IGN);
    }
}

/// Restore waitable `SIGCHLD` (`SIG_DFL`, `sa_flags = 0`) so inherited `SIG_IGN` or `SA_NOCLDWAIT`
/// cannot cause the kernel to auto-reap children before `waitid`/`waitpid`.
pub fn restore_waitable_sigchld() {
    // SAFETY: resetting `SIGCHLD` to `SIG_DFL` with empty mask and zero flags is always valid.
    unsafe {
        let mut sa: libc::sigaction = std::mem::zeroed();
        sa.sa_sigaction = libc::SIG_DFL;
        libc::sigemptyset(&mut sa.sa_mask);
        sa.sa_flags = 0;
        let _ = libc::sigaction(libc::SIGCHLD, &sa, std::ptr::null_mut());
    }
}

fn set_wrapper_sigmask(how: libc::c_int) {
    // SAFETY: `sigset_t` initialization and `sigprocmask` on a valid stack mask.
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut set);
        for sig in [
            libc::SIGTERM,
            libc::SIGINT,
            libc::SIGHUP,
            libc::SIGQUIT,
            libc::SIGCHLD,
        ] {
            libc::sigaddset(&mut set, sig);
        }
        let _ = libc::sigprocmask(how, &set, std::ptr::null_mut());
    }
}

/// Block wrapper termination signals and `SIGCHLD` during startup until signal handlers are armed.
pub fn block_wrapper_signals() {
    set_wrapper_sigmask(libc::SIG_BLOCK);
}

/// Unblock wrapper termination signals and `SIGCHLD` once handlers are registered.
pub fn unblock_wrapper_signals() {
    set_wrapper_sigmask(libc::SIG_UNBLOCK);
}

/// Synchronously inspect kernel pending signals while wrapper signals are masked (Phase 1).
pub fn pending_wrapper_signal() -> Option<i32> {
    // SAFETY: zero-initialized `sigset_t` populated by `sigpending`.
    let mut pending: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: `pending` is a valid writable `sigset_t`.
    if unsafe { libc::sigpending(&mut pending) } != 0 {
        return None;
    }
    for sig in [libc::SIGTERM, libc::SIGINT, libc::SIGHUP, libc::SIGQUIT] {
        // SAFETY: `pending` was initialized by `sigpending` and `sig` is a standard POSIX signal.
        if unsafe { libc::sigismember(&pending, sig) } == 1 {
            return Some(sig);
        }
    }
    None
}

pub fn exit_immediate(code: i32) -> ! {
    // SAFETY: _exit terminates the calling process immediately without unwinding.
    unsafe {
        libc::_exit(code);
    }
}

fn cvt(rc: libc::c_int) -> io::Result<()> {
    if rc == 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}

fn cvt_fd(fd: libc::c_int) -> io::Result<OwnedFd> {
    if fd < 0 {
        Err(io::Error::last_os_error())
    } else {
        // SAFETY: `fd` is a fresh open descriptor returned by the kernel.
        Ok(unsafe { OwnedFd::from_raw_fd(fd) })
    }
}

fn retry_eintr<T>(mut f: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    loop {
        match f() {
            Err(e) if e.raw_os_error() == Some(libc::EINTR) => continue,
            other => return other,
        }
    }
}

fn check_positive_pid(id: i32, msg: &'static str) -> io::Result<()> {
    if id <= 1 {
        Err(io::Error::new(io::ErrorKind::InvalidInput, msg))
    } else {
        Ok(())
    }
}

pub fn kill_child(pid: i32, sig: i32) -> io::Result<()> {
    check_positive_pid(pid, "refusing kill pid <= 1")?;
    // SAFETY: `libc::kill` on validated direct owned child `pid > 1`.
    cvt(unsafe { libc::kill(pid, sig) })
}

pub fn child_pgid(pid: i32) -> io::Result<i32> {
    check_positive_pid(pid, "refusing getpgid pid <= 1")?;
    // SAFETY: `getpgid` queries process group ID for positive `pid > 1`.
    let pgid = unsafe { libc::getpgid(pid) };
    if pgid < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(pgid)
    }
}

pub fn kill_pgid(pgid: i32, sig: i32) -> io::Result<()> {
    check_positive_pid(pgid, "refusing kill pgid <= 1")?;
    // SAFETY: `libc::kill(-pgid, sig)` targets process group `pgid > 1`.
    cvt(unsafe { libc::kill(-pgid, sig) })
}

/// Returns `true` unless `kill(-pgid, 0)` positively fails with `ESRCH`.
/// Only `ESRCH` proves process-group absence; success, `EPERM`, or unexpected errors never do.
pub fn pgid_alive(pgid: i32) -> bool {
    if pgid <= 1 {
        return false;
    }
    // SAFETY: signal 0 probes process group existence without sending a signal.
    if unsafe { libc::kill(-pgid, 0) } == 0 {
        return true;
    }
    io::Error::last_os_error().raw_os_error() != Some(libc::ESRCH)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WaitStatus {
    Exited(i32),
    Signaled(i32),
}

impl WaitStatus {
    pub fn exit_code(self) -> i32 {
        match self {
            Self::Exited(rc) => rc,
            Self::Signaled(sig) => 128 + sig,
        }
    }
}

fn decode_wait_status(raw: libc::c_int) -> WaitStatus {
    if libc::WIFEXITED(raw) {
        WaitStatus::Exited(libc::WEXITSTATUS(raw))
    } else if libc::WIFSIGNALED(raw) {
        WaitStatus::Signaled(libc::WTERMSIG(raw))
    } else {
        WaitStatus::Exited(1)
    }
}

/// Non-consuming child exit probe via `waitid(P_PID, pid, WEXITED | WNOHANG | WNOWAIT)`.
/// Keeps the zombie anchored in the process table so PID/PGID cannot be recycled before final delivery.
pub fn waitid_nowait(pid: i32) -> io::Result<Option<WaitStatus>> {
    check_positive_pid(pid, "refusing waitid on pid <= 1")?;
    retry_eintr(|| {
        // SAFETY: `siginfo_t` is a plain C struct; zeroing `si_pid` distinguishes running from exited.
        let mut info: libc::siginfo_t = unsafe { std::mem::zeroed() };
        // SAFETY: `info` is a valid writable pointer; `WNOWAIT` leaves child waitable.
        cvt(unsafe {
            libc::waitid(
                libc::P_PID,
                pid as libc::id_t,
                &mut info,
                libc::WEXITED | libc::WNOHANG | libc::WNOWAIT,
            )
        })?;
        Ok(decode_waitid_siginfo(&info))
    })
}

fn waitpid_opts(pid: i32, options: libc::c_int) -> io::Result<Option<WaitStatus>> {
    check_positive_pid(pid, "refusing waitpid on pid <= 1")?;
    retry_eintr(|| {
        let mut status: libc::c_int = 0;
        // SAFETY: `status` is a valid writable `c_int` pointer; positive `pid` never calls `waitpid(-1)`.
        let rc = unsafe { libc::waitpid(pid, &mut status, options) };
        if rc > 0 {
            Ok(Some(decode_wait_status(status)))
        } else if rc == 0 {
            Ok(None)
        } else {
            Err(io::Error::last_os_error())
        }
    })
}

pub fn waitpid_nohang(pid: i32) -> io::Result<Option<WaitStatus>> {
    waitpid_opts(pid, libc::WNOHANG)
}

/// Single-owner child lifecycle anchor (`waitid(WNOWAIT)` -> final delivery -> single `waitpid(pid)`).
/// Enforces: own PID only before group is verified, zero signals after consumption or `ECHILD`,
/// and post-reap `kill(-pgid, 0) == ESRCH` before confirming group absence.
#[derive(Debug)]
pub struct ChildAnchor {
    pid: i32,
    pgid_verified: bool,
    observed: Option<WaitStatus>,
    consumed: bool,
    #[cfg(test)]
    force_unknown_membership: bool,
}

impl ChildAnchor {
    pub fn new(pid: i32, pgid_verified: bool) -> Self {
        Self {
            pid,
            pgid_verified,
            observed: None,
            consumed: false,
            #[cfg(test)]
            force_unknown_membership: false,
        }
    }

    pub fn verified_pgid(&self) -> Option<i32> {
        self.pgid_verified.then_some(self.pid)
    }

    #[cfg(test)]
    pub fn set_unknown_membership_for_test(&mut self, unknown: bool) {
        self.force_unknown_membership = unknown;
    }

    #[cfg(all(test, target_os = "macos"))]
    pub fn pid(&self) -> i32 {
        self.pid
    }

    pub fn is_consumed(&self) -> bool {
        self.consumed
    }

    /// Promote `pgid_verified` once `getpgid(pid) == pid` is observed while still anchored.
    pub fn refresh_pgid_verified(&mut self) -> bool {
        if !self.pgid_verified && !self.consumed && child_pgid(self.pid).ok() == Some(self.pid) {
            self.pgid_verified = true;
        }
        self.pgid_verified
    }

    /// Observe exit status without consuming the zombie (`WNOWAIT`).
    pub fn observe(&mut self) -> io::Result<Option<WaitStatus>> {
        if let Some(ws) = self.observed {
            return Ok(Some(ws));
        }
        if self.consumed {
            return Err(io::Error::from_raw_os_error(libc::ECHILD));
        }
        match waitid_nowait(self.pid) {
            Ok(Some(ws)) => {
                self.observed = Some(ws);
                Ok(Some(ws))
            }
            Ok(None) => Ok(None),
            Err(e) if e.raw_os_error() == Some(libc::ECHILD) => {
                self.consumed = true;
                Err(e)
            }
            Err(e) => Err(e),
        }
    }

    /// Deliver `sig` to `-pgid` (once verified) or direct `pid` (before group verified).
    /// Refuses delivery once consumed or after `ECHILD`.
    pub fn signal(&mut self, sig: i32) -> io::Result<()> {
        if self.consumed {
            return Err(io::Error::from_raw_os_error(libc::ESRCH));
        }
        self.refresh_pgid_verified();
        if self.pgid_verified {
            kill_pgid(self.pid, sig)
        } else {
            kill_child(self.pid, sig)
        }
    }

    /// Query whether non-leader processes exist in the anchored process group.
    /// Returns `Some(bool)` on Darwin when `proc_listpids` succeeds cleanly, and `None` on
    /// census error/truncation or Linux (no global `/proc` supervision census).
    pub fn has_non_leader_members(&self) -> Option<bool> {
        #[cfg(test)]
        if self.force_unknown_membership {
            return None;
        }
        if !self.pgid_verified {
            return Some(false);
        }
        #[cfg(target_os = "macos")]
        {
            try_list_pgid_candidates(self.pid).map(|pids| pids.into_iter().any(|p| p != self.pid))
        }
        #[cfg(target_os = "linux")]
        {
            None
        }
    }

    /// Consume the anchored zombie once via `waitpid(pid, WNOHANG)`.
    pub fn consume(&mut self) -> io::Result<Option<WaitStatus>> {
        if self.consumed {
            return Ok(self.observed);
        }
        match waitpid_nohang(self.pid) {
            Ok(Some(ws)) => {
                self.consumed = true;
                self.observed = Some(ws);
                Ok(Some(ws))
            }
            Ok(None) => Ok(None),
            Err(e) if e.raw_os_error() == Some(libc::ECHILD) => {
                self.consumed = true;
                Err(e)
            }
            Err(e) => Err(e),
        }
    }

    /// Post-reap group absence check: `true` iff reaped AND `kill(-pgid, 0) == ESRCH`.
    pub fn confirm_group_empty(&self) -> bool {
        self.consumed && !pgid_alive(self.pid)
    }

    /// Synchronous bounded teardown for pre-Tokio aborts and helper children (`sample`, `rtk`).
    /// Keeps child anchored through final `SIGKILL`, consumes once, and verifies post-reap `ESRCH`.
    pub fn terminate_and_reap_sync(
        &mut self,
        grace: Duration,
        post_kill_cap: Duration,
    ) -> (Option<WaitStatus>, bool) {
        fn spin_until(deadline: std::time::Instant, mut done: impl FnMut() -> bool) {
            const BACKOFF_US: [u64; 4] = [500, 1_000, 2_000, 5_000];
            let mut step = 0usize;
            while !done() && std::time::Instant::now() < deadline {
                let us = BACKOFF_US[step.min(BACKOFF_US.len() - 1)];
                step = step.saturating_add(1);
                std::thread::sleep(Duration::from_micros(us));
            }
        }
        let is_quiescent = |a: &mut Self| {
            (a.observe().ok().flatten().is_some() || a.is_consumed())
                && a.has_non_leader_members() == Some(false)
        };

        if !grace.is_zero() && !is_quiescent(self) {
            let _ = self.signal(libc::SIGTERM);
            spin_until(std::time::Instant::now() + grace, || is_quiescent(self));
        }
        let kill_dl = std::time::Instant::now() + post_kill_cap;
        if !is_quiescent(self) {
            let _ = self.signal(libc::SIGKILL);
            spin_until(kill_dl, || {
                if is_quiescent(self) {
                    return true;
                }
                if !self.is_consumed() && self.observed.is_none() {
                    let _ = self.signal(libc::SIGKILL);
                }
                false
            });
        }
        spin_until(kill_dl, || {
            let _ = self.consume();
            self.consumed
        });
        spin_until(kill_dl, || !self.consumed || self.confirm_group_empty());
        (self.observed, self.confirm_group_empty())
    }
}

fn toggle_fcntl_flag(
    fd: RawFd,
    get_cmd: libc::c_int,
    set_cmd: libc::c_int,
    mask: libc::c_int,
    enable: bool,
) -> io::Result<()> {
    // SAFETY: `F_GETFD`/`F_GETFL` reads flags on an open descriptor.
    let flags = unsafe { libc::fcntl(fd, get_cmd) };
    if flags < 0 {
        return Err(io::Error::last_os_error());
    }
    let next = if enable { flags | mask } else { flags & !mask };
    // SAFETY: caller guarantees `set_cmd` is safe (`F_SETFD` or private-FD `F_SETFL`).
    cvt(unsafe { libc::fcntl(fd, set_cmd, next) })
}

pub fn set_cloexec(fd: RawFd, enable: bool) -> io::Result<()> {
    toggle_fcntl_flag(fd, libc::F_GETFD, libc::F_SETFD, libc::FD_CLOEXEC, enable)
}

/// Mutates `O_NONBLOCK` on wrapper-private descriptors ONLY. Never call on inherited FD 1/2.
pub fn set_nonblocking_private(fd: RawFd, enable: bool) -> io::Result<()> {
    toggle_fcntl_flag(fd, libc::F_GETFL, libc::F_SETFL, libc::O_NONBLOCK, enable)
}

#[cfg(test)]
pub fn get_fd_status_flags(fd: RawFd) -> io::Result<libc::c_int> {
    // SAFETY: fcntl(F_GETFL) only reads status flags without mutating the OFD.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(flags)
    }
}

pub fn fd_is_valid(fd: RawFd) -> bool {
    if fd < 0 {
        return false;
    }
    // SAFETY: F_GETFD probes whether `fd` refers to an open descriptor.
    unsafe { libc::fcntl(fd, libc::F_GETFD) != -1 }
}

pub fn dup_cloexec(fd: RawFd, min_fd: RawFd) -> io::Result<OwnedFd> {
    // SAFETY: `F_DUPFD_CLOEXEC` atomically duplicates `fd` with `FD_CLOEXEC` set.
    cvt_fd(unsafe { libc::fcntl(fd, libc::F_DUPFD_CLOEXEC, min_fd) })
}

pub fn pipe_cloexec() -> io::Result<(OwnedFd, OwnedFd)> {
    let mut fds = [0 as libc::c_int; 2];
    #[cfg(target_os = "linux")]
    // SAFETY: `fds` is a 2-element writable array for `pipe2`.
    cvt(unsafe { libc::pipe2(fds.as_mut_ptr(), libc::O_CLOEXEC) })?;
    #[cfg(not(target_os = "linux"))]
    // SAFETY: `fds` is a 2-element writable array for `pipe`.
    cvt(unsafe { libc::pipe(fds.as_mut_ptr()) })?;
    // SAFETY: kernel returned two fresh owned descriptors.
    let (r, w) = unsafe { (OwnedFd::from_raw_fd(fds[0]), OwnedFd::from_raw_fd(fds[1])) };
    #[cfg(not(target_os = "linux"))]
    {
        set_cloexec(r.as_raw_fd(), true)?;
        set_cloexec(w.as_raw_fd(), true)?;
    }
    Ok((r, w))
}

pub fn register_async_fd(fd: OwnedFd) -> io::Result<tokio::io::unix::AsyncFd<OwnedFd>> {
    // SAFETY: `OwnedFd` guarantees exclusive ownership of an open descriptor for the
    // entire lifetime of the returned `AsyncFd`, so it cannot be closed while registered.
    unsafe { tokio::io::unix::AsyncFd::register(fd).map_err(Into::into) }
}

pub fn fstat(fd: RawFd) -> io::Result<FileStat> {
    // SAFETY: zero-initialized `libc::stat` filled by kernel `fstat`.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: valid pointer to `libc::stat`.
    cvt(unsafe { libc::fstat(fd, &mut st) })?;
    Ok(stat_from_libc(&st))
}

pub fn stat_path(path: &Path) -> io::Result<FileStat> {
    let c = path_to_cstring(path)?;
    // SAFETY: zero-initialized `libc::stat` filled by kernel `stat`.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: `c` is a valid NUL-terminated path and `st` is writable.
    cvt(unsafe { libc::stat(c.as_ptr(), &mut st) })?;
    Ok(stat_from_libc(&st))
}

pub fn access_x_ok(path: &Path) -> bool {
    let Ok(c) = path_to_cstring(path) else {
        return false;
    };
    // SAFETY: `c` is a valid NUL-terminated path.
    unsafe { libc::access(c.as_ptr(), libc::X_OK) == 0 }
}

pub fn open_dir(path: &Path) -> io::Result<OwnedFd> {
    let c = path_to_cstring(path)?;
    // SAFETY: `c` is a valid NUL-terminated path.
    cvt_fd(unsafe {
        libc::open(
            c.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_CLOEXEC,
        )
    })
}

pub fn open_dir_nofollow(path: &Path) -> io::Result<OwnedFd> {
    let c = path_to_cstring(path)?;
    // SAFETY: `c` is a valid NUL-terminated path; `O_NOFOLLOW` refuses a symlink leaf.
    cvt_fd(unsafe {
        libc::open(
            c.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC,
        )
    })
}

/// Open a directory without following a final symlink and verify private ownership + `0700` mode.
pub fn open_private_dir_nofollow(path: &Path) -> io::Result<OwnedFd> {
    let fd = open_dir_nofollow(path)?;
    let st = fstat(fd.as_raw_fd())?;
    if !st.is_dir() || st.uid != geteuid() || (st.mode & 0o777) != 0o700 {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!(
                "{} is not a private 0700 owned dir (uid={}, mode={:#o})",
                path.display(),
                st.uid,
                st.mode & 0o777
            ),
        ));
    }
    Ok(fd)
}

fn retry_with_chmod700<T>(dir_fd: RawFd, mut op: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    match op() {
        Err(e) if e.kind() == io::ErrorKind::PermissionDenied => {
            let _ = fchmod_fd(dir_fd, 0o700);
            op()
        }
        other => other,
    }
}

fn remove_dir_contents_by_fd(dir_fd: &OwnedFd, depth: usize) -> io::Result<()> {
    if depth > 64 {
        return Err(io::Error::other("directory nesting depth exceeded"));
    }
    let raw = dir_fd.as_raw_fd();
    for name in retry_with_chmod700(raw, || dir_names(dir_fd))? {
        let st = match fstatat_nofollow(raw, &name) {
            Ok(st) => st,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e),
        };
        if st.is_dir() {
            match openat_dir_nofollow(raw, &name) {
                Ok(child_fd) => remove_dir_contents_by_fd(&child_fd, depth + 1)?,
                Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
                Err(e) => return Err(e),
            }
        }
        let rm = retry_with_chmod700(raw, || {
            if st.is_dir() {
                unlinkat_dir(raw, &name)
            } else {
                unlinkat(raw, &name)
            }
        });
        if let Err(e) = rm
            && e.kind() != io::ErrorKind::NotFound
        {
            return Err(e);
        }
    }
    Ok(())
}

/// Remove an owned directory tree ONLY if its `(dev, ino)` and owner still match `expected_*`.
/// Preserves symlinks or replaced directories at `path` and returns an error on mismatch.
pub fn remove_owned_dir_by_identity(
    path: &Path,
    expected_dev: u64,
    expected_ino: u64,
) -> io::Result<()> {
    let matches_id = |st: FileStat| {
        st.is_dir() && st.dev == expected_dev && st.ino == expected_ino && st.uid == geteuid()
    };
    let dir_fd = match open_dir_nofollow(path) {
        Ok(fd) => fd,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(io::Error::other(format!("clean HOME open failed: {e}"))),
    };
    if !matches_id(fstat(dir_fd.as_raw_fd())?) {
        return Err(io::Error::other("clean HOME identity mismatch; preserving"));
    }
    remove_dir_contents_by_fd(&dir_fd, 0)?;
    drop(dir_fd);

    let (Some(parent), Some(base)) = (path.parent(), path.file_name()) else {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "root dir"));
    };
    let pfd = open_dir(if parent.as_os_str().is_empty() {
        Path::new(".")
    } else {
        parent
    })?;
    let cur = match fstatat_nofollow(pfd.as_raw_fd(), base) {
        Ok(st) => st,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(e),
    };
    if !matches_id(cur) {
        return Err(io::Error::other("clean HOME replaced before rmdir"));
    }
    match unlinkat_dir(pfd.as_raw_fd(), base) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

/// Enumerate directory entry basenames strictly via an already-open directory descriptor (`fdopendir` on a `CLOEXEC` dup).
/// Resets and checks `errno` at `readdir` EOF so scan errors are never silently dropped.
pub fn dir_names(dir_fd: &OwnedFd) -> io::Result<Vec<OsString>> {
    let dup = dup_cloexec(dir_fd.as_raw_fd(), 3)?;
    let raw = dup.as_raw_fd();
    // SAFETY: `raw` is a fresh private CLOEXEC directory descriptor; on success `fdopendir` takes ownership.
    let dirp = unsafe { libc::fdopendir(raw) };
    if dirp.is_null() {
        return Err(io::Error::last_os_error());
    }
    // Ownership transferred to `dirp`; closed by `closedir(dirp)` below.
    let _ = dup.into_raw_fd();

    let mut names = Vec::new();
    let scan_res = loop {
        set_errno(0);
        // SAFETY: `dirp` is a valid open DIR* owned exclusively by this function.
        let ent = unsafe { libc::readdir(dirp) };
        if ent.is_null() {
            let err = get_errno();
            if err != 0 {
                break Err(io::Error::from_raw_os_error(err));
            }
            break Ok(());
        }
        // SAFETY: `ent` is non-null and `d_name` is a NUL-terminated C string inside the dirent struct.
        let bytes = unsafe { CStr::from_ptr((*ent).d_name.as_ptr()).to_bytes() };
        if bytes != b"." && bytes != b".." {
            names.push(OsString::from_vec(bytes.to_vec()));
        }
    };

    // SAFETY: `dirp` is closed exactly once on every exit path.
    let close_rc = unsafe { libc::closedir(dirp) };
    scan_res?;
    if close_rc != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(names)
}

pub fn open_devnull_ro() -> io::Result<OwnedFd> {
    let c = CString::new("/dev/null").expect("static path");
    // SAFETY: static valid C string path.
    cvt_fd(unsafe { libc::open(c.as_ptr(), libc::O_RDONLY | libc::O_CLOEXEC) })
}

pub fn open_raw_nofollow(path: &Path, flags: i32, mode: u32) -> io::Result<OwnedFd> {
    let c = path_to_cstring(path)?;
    // SAFETY: `c` is a valid NUL-terminated path; mode is promoted to `c_uint` for variadic `open`.
    cvt_fd(unsafe {
        libc::open(
            c.as_ptr(),
            flags | libc::O_NOFOLLOW | libc::O_CLOEXEC,
            mode as libc::c_uint,
        )
    })
}

pub fn fstatat_nofollow(dir_fd: RawFd, name: &OsStr) -> io::Result<FileStat> {
    let c = osstr_to_cstring(name)?;
    // SAFETY: zero-initialized `libc::stat` filled by `fstatat`.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: valid `dir_fd`, NUL-terminated name, and writable stat buffer.
    cvt(unsafe { libc::fstatat(dir_fd, c.as_ptr(), &mut st, libc::AT_SYMLINK_NOFOLLOW) })?;
    Ok(stat_from_libc(&st))
}

pub fn openat_nofollow(dir_fd: RawFd, name: &OsStr, flags: i32, mode: u32) -> io::Result<OwnedFd> {
    let c = osstr_to_cstring(name)?;
    // SAFETY: valid `dir_fd` and NUL-terminated name; mode passed as `c_uint`.
    cvt_fd(unsafe {
        libc::openat(
            dir_fd,
            c.as_ptr(),
            flags | libc::O_NOFOLLOW | libc::O_CLOEXEC,
            mode as libc::c_uint,
        )
    })
}

#[cfg(test)]
type RenameHook = std::sync::Arc<dyn Fn() + Send + Sync>;

#[cfg(test)]
std::thread_local! {
    static TEST_BEFORE_RENAME: std::cell::RefCell<Option<RenameHook>> = const { std::cell::RefCell::new(None) };
    static TEST_AFTER_RENAME: std::cell::RefCell<Option<RenameHook>> = const { std::cell::RefCell::new(None) };
}

#[cfg(test)]
#[allow(dead_code)]
pub fn set_test_rename_hooks(before: Option<RenameHook>, after: Option<RenameHook>) {
    TEST_BEFORE_RENAME.with(|c| *c.borrow_mut() = before);
    TEST_AFTER_RENAME.with(|c| *c.borrow_mut() = after);
}

/// Atomic no-replace directory rename (`RENAME_EXCL` on Darwin, `SYS_renameat2(RENAME_NOREPLACE)` on Linux).
/// Never replaces an existing foreign target at `(new_dir, new_name)`.
pub fn renameat_noreplace(
    old_dir: RawFd,
    old_name: &OsStr,
    new_dir: RawFd,
    new_name: &OsStr,
) -> io::Result<()> {
    let old_c = osstr_to_cstring(old_name)?;
    let new_c = osstr_to_cstring(new_name)?;

    #[cfg(test)]
    if let Some(hook) = TEST_BEFORE_RENAME.with(|c| c.borrow().clone()) {
        hook();
    }

    #[cfg(target_os = "macos")]
    let res = cvt(unsafe {
        // SAFETY: valid directory descriptors and NUL-terminated relative names; RENAME_EXCL fails EEXIST.
        libc::renameatx_np(
            old_dir,
            old_c.as_ptr(),
            new_dir,
            new_c.as_ptr(),
            libc::RENAME_EXCL,
        )
    });

    #[cfg(target_os = "linux")]
    let res = {
        const RENAME_NOREPLACE: libc::c_uint = 1;
        // SAFETY: SYS_renameat2 with RENAME_NOREPLACE and valid dirfds + NUL-terminated names.
        let rc = unsafe {
            libc::syscall(
                libc::SYS_renameat2,
                old_dir,
                old_c.as_ptr(),
                new_dir,
                new_c.as_ptr(),
                RENAME_NOREPLACE,
            )
        };
        // Fail closed on ENOSYS (never fall back to replacing renameat).
        cvt(if rc == 0 { 0 } else { -1 })
    };

    if res.is_ok() {
        #[cfg(test)]
        if let Some(hook) = TEST_AFTER_RENAME.with(|c| c.borrow().clone()) {
            hook();
        }
    }
    res
}

pub fn mkdirat_mode(dir_fd: RawFd, name: &OsStr, mode: u32) -> io::Result<()> {
    let c = osstr_to_cstring(name)?;
    // SAFETY: valid directory descriptor and NUL-terminated relative name.
    cvt(unsafe { libc::mkdirat(dir_fd, c.as_ptr(), mode as libc::mode_t) })
}

pub fn openat_dir_nofollow(dir_fd: RawFd, name: &OsStr) -> io::Result<OwnedFd> {
    openat_nofollow(dir_fd, name, libc::O_RDONLY | libc::O_DIRECTORY, 0)
}

pub fn fchmod_fd(fd: RawFd, mode: u32) -> io::Result<()> {
    // SAFETY: `fchmod` on open descriptor.
    cvt(unsafe { libc::fchmod(fd, mode as libc::mode_t) })
}

pub fn unlinkat(dir_fd: RawFd, name: &OsStr) -> io::Result<()> {
    let c = osstr_to_cstring(name)?;
    // SAFETY: valid `dir_fd` and NUL-terminated name.
    cvt(unsafe { libc::unlinkat(dir_fd, c.as_ptr(), 0) })
}

pub fn unlinkat_dir(dir_fd: RawFd, name: &OsStr) -> io::Result<()> {
    let c = osstr_to_cstring(name)?;
    // SAFETY: valid `dir_fd` and NUL-terminated directory entry name with `AT_REMOVEDIR`.
    cvt(unsafe { libc::unlinkat(dir_fd, c.as_ptr(), libc::AT_REMOVEDIR) })
}

pub fn fsync_fd(fd: RawFd) -> io::Result<()> {
    // SAFETY: `fsync` on open descriptor.
    retry_eintr(|| cvt(unsafe { libc::fsync(fd) }))
}

pub fn flock_ex_nb(fd: RawFd) -> io::Result<bool> {
    // SAFETY: `flock` on open descriptor with `LOCK_EX | LOCK_NB`.
    match retry_eintr(|| cvt(unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) })) {
        Ok(()) => Ok(true),
        Err(e) if e.raw_os_error() == Some(libc::EWOULDBLOCK) => Ok(false),
        Err(e) => Err(e),
    }
}

pub fn flock_unlock(fd: RawFd) -> io::Result<()> {
    // SAFETY: `flock` unlock on an open descriptor owned by the caller.
    retry_eintr(|| cvt(unsafe { libc::flock(fd, libc::LOCK_UN) }))
}

pub fn mkdir_mode(path: &Path, mode: u32) -> io::Result<()> {
    let c = path_to_cstring(path)?;
    // SAFETY: valid NUL-terminated path.
    cvt(unsafe { libc::mkdir(c.as_ptr(), mode as libc::mode_t) })
}

pub fn chmod_path(path: &Path, mode: u32) -> io::Result<()> {
    let c = path_to_cstring(path)?;
    // SAFETY: valid NUL-terminated path.
    cvt(unsafe { libc::chmod(c.as_ptr(), mode as libc::mode_t) })
}

pub fn mkdir_p_mode_700(path: &Path) -> io::Result<()> {
    if path.as_os_str().is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "empty directory path",
        ));
    }
    if open_dir_nofollow(path).is_ok() {
        return Ok(());
    }
    let mut cur = std::path::PathBuf::new();
    for comp in path.components() {
        cur.push(comp);
        if !cur.exists() {
            match mkdir_mode(&cur, 0o700) {
                Ok(()) => {
                    let _ = chmod_path(&cur, 0o700);
                }
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
                Err(e) => return Err(e),
            }
        }
    }
    open_dir_nofollow(path).map(|_| ())
}

pub fn read_raw(fd: RawFd, buf: &mut [u8]) -> io::Result<usize> {
    retry_eintr(|| {
        // SAFETY: `buf` is valid writable memory of `buf.len()` bytes.
        let n = unsafe { libc::read(fd, buf.as_mut_ptr().cast(), buf.len()) };
        if n >= 0 {
            Ok(n as usize)
        } else {
            Err(io::Error::last_os_error())
        }
    })
}

#[cfg(test)]
pub struct WriteWitness {
    pub target_fd: RawFd,
    pub base: std::time::Instant,
    pub first_attempt_ns: std::sync::atomic::AtomicU64,
    pub eintr_ns: std::sync::atomic::AtomicU64,
    pub retry_ns: std::sync::atomic::AtomicU64,
}

#[cfg(test)]
impl WriteWitness {
    pub fn new(target_fd: RawFd, base: std::time::Instant) -> Self {
        Self {
            target_fd,
            base,
            first_attempt_ns: std::sync::atomic::AtomicU64::new(0),
            eintr_ns: std::sync::atomic::AtomicU64::new(0),
            retry_ns: std::sync::atomic::AtomicU64::new(0),
        }
    }

    fn now_ns(&self) -> u64 {
        self.base.elapsed().as_nanos().max(1).min(u64::MAX as u128) as u64
    }
}

#[cfg(test)]
std::thread_local! {
    static TEST_WRITE_WITNESS: std::cell::RefCell<Option<std::sync::Arc<WriteWitness>>> = const { std::cell::RefCell::new(None) };
}

#[cfg(test)]
pub fn set_test_write_witness(w: Option<std::sync::Arc<WriteWitness>>) {
    TEST_WRITE_WITNESS.with(|c| *c.borrow_mut() = w);
}

pub fn write_raw(fd: RawFd, buf: &[u8]) -> io::Result<usize> {
    loop {
        #[cfg(test)]
        TEST_WRITE_WITNESS.with(|c| {
            if let Some(ref w) = *c.borrow()
                && w.target_fd == fd
            {
                let ts = w.now_ns();
                let _ = w.first_attempt_ns.compare_exchange(
                    0,
                    ts,
                    std::sync::atomic::Ordering::SeqCst,
                    std::sync::atomic::Ordering::SeqCst,
                );
                if w.eintr_ns.load(std::sync::atomic::Ordering::SeqCst) > 0 {
                    let _ = w.retry_ns.compare_exchange(
                        0,
                        ts,
                        std::sync::atomic::Ordering::SeqCst,
                        std::sync::atomic::Ordering::SeqCst,
                    );
                }
            }
        });

        // SAFETY: `buf` is valid readable memory of `buf.len()` bytes.
        let n = unsafe { libc::write(fd, buf.as_ptr().cast(), buf.len()) };
        if n >= 0 {
            return Ok(n as usize);
        }
        let err = io::Error::last_os_error();
        if err.raw_os_error() == Some(libc::EINTR) {
            #[cfg(test)]
            TEST_WRITE_WITNESS.with(|c| {
                if let Some(ref w) = *c.borrow()
                    && w.target_fd == fd
                {
                    let ts = w.now_ns();
                    let _ = w.eintr_ns.compare_exchange(
                        0,
                        ts,
                        std::sync::atomic::Ordering::SeqCst,
                        std::sync::atomic::Ordering::SeqCst,
                    );
                }
            });
            continue;
        }
        return Err(err);
    }
}

#[cfg(test)]
pub fn poll_out_strict_eintr_retry(fd: RawFd) -> io::Result<i32> {
    let mut pfd = libc::pollfd {
        fd,
        events: libc::POLLOUT,
        revents: 0,
    };
    loop {
        // SAFETY: single valid pollfd struct with non-blocking timeout 0.
        let rc = unsafe { libc::poll(&mut pfd, 1, 0) };
        if rc < 0 {
            let err = io::Error::last_os_error();
            if err.raw_os_error() == Some(libc::EINTR) {
                continue;
            }
            return Err(err);
        }
        if rc == 0 {
            return Ok(0);
        }
        if (pfd.revents & (libc::POLLERR | libc::POLLHUP | libc::POLLNVAL)) != 0 {
            return Err(io::Error::other(format!(
                "unexpected poll revents={:#x}",
                pfd.revents
            )));
        }
        return Ok(i32::from((pfd.revents & libc::POLLOUT) != 0));
    }
}

#[cfg(test)]
extern "C" fn test_empty_sigusr1_handler(_sig: libc::c_int) {}

#[cfg(test)]
pub fn install_nonrestarting_sigusr1() -> io::Result<()> {
    // SAFETY: installing a no-op C signal handler without SA_RESTART so blocking write(2) returns EINTR.
    unsafe {
        let mut sa: libc::sigaction = std::mem::zeroed();
        sa.sa_sigaction = test_empty_sigusr1_handler as *const () as usize;
        libc::sigemptyset(&mut sa.sa_mask);
        sa.sa_flags = 0;
        if libc::sigaction(libc::SIGUSR1, &sa, std::ptr::null_mut()) != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    Ok(())
}

#[cfg(test)]
pub fn unblock_sigusr1() {
    // SAFETY: unblocking SIGUSR1 on the calling thread via pthread_sigmask.
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut set);
        libc::sigaddset(&mut set, libc::SIGUSR1);
        let _ = libc::pthread_sigmask(libc::SIG_UNBLOCK, &set, std::ptr::null_mut());
    }
}

#[cfg(test)]
#[derive(Clone, Copy)]
pub struct PthreadHandle(libc::pthread_t);

#[cfg(test)]
// SAFETY: pthread_t is an opaque thread identifier safe to send across threads while target thread is alive.
unsafe impl Send for PthreadHandle {}

#[cfg(test)]
pub fn pthread_self_handle() -> PthreadHandle {
    // SAFETY: pthread_self() always returns the calling thread's ID.
    PthreadHandle(unsafe { libc::pthread_self() })
}

#[cfg(test)]
pub fn pthread_kill_sigusr1(tid: PthreadHandle) -> io::Result<()> {
    // SAFETY: caller holds registration lock guaranteeing target thread has not exited yet.
    let rc = unsafe { libc::pthread_kill(tid.0, libc::SIGUSR1) };
    if rc == 0 {
        Ok(())
    } else {
        Err(io::Error::from_raw_os_error(rc))
    }
}

pub fn write_all_raw(fd: RawFd, buf: &[u8]) -> io::Result<()> {
    write_all_raw_counted(fd, buf).map_err(|(_, e)| e)
}

/// Write all bytes to `fd`, returning `(bytes_written_before_error, io::Error)` on failure
/// so callers distinguish `0` written (`Dropped`) from `0 < n < len` (`Indeterminate`).
pub fn write_all_raw_counted(fd: RawFd, buf: &[u8]) -> Result<(), (usize, io::Error)> {
    let mut written = 0usize;
    while written < buf.len() {
        match write_raw(fd, &buf[written..]) {
            Ok(0) => {
                return Err((
                    written,
                    io::Error::new(io::ErrorKind::WriteZero, "zero-byte write"),
                ));
            }
            Ok(n) => written += n,
            Err(e) => return Err((written, e)),
        }
    }
    Ok(())
}

pub fn send_dontwait(fd: RawFd, buf: &[u8]) -> io::Result<usize> {
    retry_eintr(|| {
        // SAFETY: `buf` is valid readable memory of `buf.len()` bytes; `MSG_DONTWAIT` avoids blocking.
        let n = unsafe { libc::send(fd, buf.as_ptr().cast(), buf.len(), libc::MSG_DONTWAIT) };
        if n >= 0 {
            Ok(n as usize)
        } else {
            Err(io::Error::last_os_error())
        }
    })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PollWrite {
    Ready,
    Timeout,
    Hangup,
}

fn poll_one(
    fd: RawFd,
    events: libc::c_short,
    timeout_ms: i32,
) -> io::Result<Option<libc::c_short>> {
    let mut pfd = libc::pollfd {
        fd,
        events,
        revents: 0,
    };
    // SAFETY: `pfd` points to a single valid `pollfd`.
    let rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
    if rc < 0 {
        let err = io::Error::last_os_error();
        return if err.raw_os_error() == Some(libc::EINTR) {
            Ok(None)
        } else {
            Err(err)
        };
    }
    Ok((rc > 0).then_some(pfd.revents))
}

pub fn poll_writable(fd: RawFd, timeout_ms: i32) -> io::Result<PollWrite> {
    let Some(revents) = poll_one(fd, libc::POLLOUT, timeout_ms)? else {
        return Ok(PollWrite::Timeout);
    };
    if (revents & (libc::POLLERR | libc::POLLHUP | libc::POLLNVAL)) != 0 {
        Ok(PollWrite::Hangup)
    } else if (revents & libc::POLLOUT) != 0 {
        Ok(PollWrite::Ready)
    } else {
        Ok(PollWrite::Timeout)
    }
}

pub fn poll_readable(fd: RawFd, timeout_ms: i32) -> io::Result<bool> {
    Ok(poll_one(fd, libc::POLLIN, timeout_ms)?.is_some())
}

pub fn execve_raw(prog: &CString, argv: &[CString], envp: &[CString]) -> io::Error {
    let mut argv_ptrs: Vec<*const libc::c_char> = argv.iter().map(|s| s.as_ptr()).collect();
    argv_ptrs.push(std::ptr::null());
    let mut envp_ptrs: Vec<*const libc::c_char> = envp.iter().map(|s| s.as_ptr()).collect();
    envp_ptrs.push(std::ptr::null());
    // SAFETY: all `CString`s live across `execve`; both pointer arrays are NULL-terminated.
    unsafe {
        libc::execve(prog.as_ptr(), argv_ptrs.as_ptr(), envp_ptrs.as_ptr());
    }
    io::Error::last_os_error()
}

static NONCE_SEED: std::sync::OnceLock<u64> = std::sync::OnceLock::new();
static NONCE_COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);

fn fallback_seed() -> u64 {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or(Duration::ZERO)
        .as_nanos() as u64;
    nanos ^ ((getpid() as u64).rotate_left(17)) ^ 0x9e37_79b9_7f4a_7c15
}

/// Pre-seed the in-process PRNG once during single-threaded Phase 1 so later `random_hex` calls
/// on the Tokio reactor perform zero `/dev/urandom` VFS syscalls.
pub fn init_nonce_seed() {
    let _ = NONCE_SEED.get_or_init(|| {
        let mut bytes = [0u8; 8];
        if fill_random_bytes(&mut bytes) {
            u64::from_le_bytes(bytes)
        } else {
            fallback_seed()
        }
    });
}

fn splitmix64(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9e37_79b9_7f4a_7c15);
    let mut z = x;
    z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    z ^ (z >> 31)
}

/// Pure non-blocking, VFS-free nonce generator seeded once in Phase 1.
pub fn random_hex(num_bytes: usize) -> String {
    let seed = NONCE_SEED.get().copied().unwrap_or_else(fallback_seed);
    let seq = NONCE_COUNTER.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let mut state = splitmix64(seed ^ seq.wrapping_mul(0x9e37_79b9_7f4a_7c15) ^ (getpid() as u64));

    let mut out = String::with_capacity(num_bytes * 2);
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut i = 0usize;
    while i < num_bytes {
        state = splitmix64(state);
        for b in state.to_le_bytes() {
            if i >= num_bytes {
                break;
            }
            out.push(HEX[(b >> 4) as usize] as char);
            out.push(HEX[(b & 0x0f) as usize] as char);
            i += 1;
        }
    }
    out
}

fn fill_random_bytes(buf: &mut [u8]) -> bool {
    let Ok(fd) = open_raw_nofollow(Path::new("/dev/urandom"), libc::O_RDONLY, 0) else {
        return false;
    };
    let mut off = 0usize;
    while off < buf.len() {
        match read_raw(fd.as_raw_fd(), &mut buf[off..]) {
            Ok(0) | Err(_) => return false,
            Ok(n) => off += n,
        }
    }
    true
}

fn gmtime_utc(sec: i64) -> Option<libc::tm> {
    // SAFETY: `libc::tm` is a plain C struct safe to zero-initialize before `gmtime_r`.
    let mut tm: libc::tm = unsafe { std::mem::zeroed() };
    let t = sec as libc::time_t;
    // SAFETY: `gmtime_r` writes into our stack-allocated `tm`.
    (!unsafe { libc::gmtime_r(&t, &mut tm) }.is_null()).then_some(tm)
}

pub fn utc_iso8601_now() -> String {
    let dur = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or(Duration::ZERO);
    format_utc_iso8601(dur.as_secs() as i64, dur.subsec_micros())
}

pub fn format_utc_iso8601(sec: i64, usec: u32) -> String {
    let Some(tm) = gmtime_utc(sec) else {
        return format!("{sec}.{usec:06}Z");
    };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:06}Z",
        tm.tm_year + 1900,
        tm.tm_mon + 1,
        tm.tm_mday,
        tm.tm_hour,
        tm.tm_min,
        tm.tm_sec,
        usec % 1_000_000,
    )
}

pub fn format_lstart_utc(sec: i64) -> String {
    const WDAYS: [&str; 7] = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let Some(tm) = gmtime_utc(sec) else {
        return String::new();
    };
    let wday = WDAYS.get(tm.tm_wday as usize).copied().unwrap_or("Thu");
    let mon = MONTHS.get(tm.tm_mon as usize).copied().unwrap_or("Jan");
    format!(
        "{wday} {mon} {} {:02}:{:02}:{:02} {:04}",
        tm.tm_mday,
        tm.tm_hour,
        tm.tm_min,
        tm.tm_sec,
        tm.tm_year + 1900
    )
}

pub struct GatedSpawnResult {
    pub child_pid: i32,
    pub gate_w: Option<OwnedFd>,
    pub exec_err_r: Option<OwnedFd>,
}

/// Pre-Tokio single-threaded gated `fork()` workload launcher (gate enabled on EVERY fork).
/// Requires `&SingleThreadedToken` (compile-time) AND verifies kernel thread count == 1 (runtime).
#[allow(clippy::too_many_arguments)]
pub fn spawn_workload_gated_fork(
    prog: &CString,
    argv: &[CString],
    envp: &[CString],
    cwd: Option<&CString>,
    devnull_fd: RawFd,
    stdout_w: RawFd,
    stderr_w: RawFd,
    _token: &SingleThreadedToken,
) -> io::Result<GatedSpawnResult> {
    assert_single_threaded_for_fork()?;

    let (gate_r, gate_w) = pipe_cloexec()?;
    let (exec_err_r, exec_err_w) = pipe_cloexec()?;
    // Set O_NONBLOCK on parent's private exec_err_r BEFORE fork so no fallible step remains post-fork.
    set_nonblocking_private(exec_err_r.as_raw_fd(), true)?;

    // Pre-materialize all pointer arrays and open-FD snapshot in the parent BEFORE fork().
    let mut argv_ptrs: Vec<*const libc::c_char> = argv.iter().map(|s| s.as_ptr()).collect();
    argv_ptrs.push(std::ptr::null());
    let mut envp_ptrs: Vec<*const libc::c_char> = envp.iter().map(|s| s.as_ptr()).collect();
    envp_ptrs.push(std::ptr::null());

    let open_fds = snapshot_open_fds_pre_fork()?;
    let max_seen_fd = open_fds.iter().copied().max().unwrap_or(64).max(64);
    let gate_r_raw = gate_r.as_raw_fd();
    let exec_err_w_raw = exec_err_w.as_raw_fd();
    let cwd_ptr = cwd.map_or(std::ptr::null(), |c| c.as_ptr());
    let prog_ptr = prog.as_ptr();

    // SAFETY: compile-time SingleThreadedToken + kernel nthreads == 1 verified immediately above.
    // The child branch calls strictly async-signal-safe raw libc functions with zero heap/lock use.
    let pid = unsafe { libc::fork() };
    if pid < 0 {
        return Err(io::Error::last_os_error());
    }

    if pid == 0 {
        child_post_fork_exec(
            prog_ptr,
            argv_ptrs.as_ptr(),
            envp_ptrs.as_ptr(),
            cwd_ptr,
            devnull_fd,
            stdout_w,
            stderr_w,
            gate_r_raw,
            exec_err_w_raw,
            &open_fds,
            max_seen_fd,
        );
    }

    drop(gate_r);
    drop(exec_err_w);

    Ok(GatedSpawnResult {
        child_pid: pid,
        gate_w: Some(gate_w),
        exec_err_r: Some(exec_err_r),
    })
}

/// Strictly async-signal-safe raw libc child path between `fork()` and `execve()`/`_exit()`.
#[cfg(test)]
pub fn raise_self_signal_for_test(sig: i32) {
    // SAFETY: `pthread_kill(pthread_self(), sig)` delivers `sig` to the calling thread so
    // `sigpending()` observes it deterministically even under libtest's 2-thread runner.
    unsafe {
        let _ = libc::pthread_kill(libc::pthread_self(), sig);
    }
}

#[allow(clippy::too_many_arguments)]
fn child_post_fork_exec(
    prog_ptr: *const libc::c_char,
    argv_ptrs: *const *const libc::c_char,
    envp_ptrs: *const *const libc::c_char,
    cwd_ptr: *const libc::c_char,
    devnull_fd: RawFd,
    stdout_w: RawFd,
    stderr_w: RawFd,
    mut gate_r: RawFd,
    mut exec_err_w: RawFd,
    open_fds: &[RawFd],
    max_seen_fd: RawFd,
) -> ! {
    // SAFETY: All operations below are raw async-signal-safe POSIX syscalls with no allocator/locks.
    unsafe {
        let write_errno_and_exit = |err_fd: RawFd, err: i32| -> ! {
            let bytes = err.to_ne_bytes();
            let _ = libc::write(err_fd, bytes.as_ptr().cast(), bytes.len());
            libc::_exit(posix_spawn_exit_code(err));
        };

        // Reset signal dispositions 1..32 (skipping SIGKILL/SIGSTOP) to SIG_DFL and unmask all.
        let mut sa: libc::sigaction = std::mem::zeroed();
        sa.sa_sigaction = libc::SIG_DFL;
        libc::sigemptyset(&mut sa.sa_mask);
        for sig in 1..32 {
            if sig == libc::SIGKILL || sig == libc::SIGSTOP {
                continue;
            }
            let _ = libc::sigaction(sig, &sa, std::ptr::null_mut());
        }
        let mut empty: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut empty);
        let _ = libc::sigprocmask(libc::SIG_SETMASK, &empty, std::ptr::null_mut());

        // Relocate all 5 source FDs above 16 whenever any falls in 0..=4 so dup2(0..=4)
        // can never clobber a source FD even when the caller pre-occupied slots 3 or 4.
        let mut s0 = devnull_fd;
        let mut s1 = stdout_w;
        let mut s2 = stderr_w;
        let orig_err_w = exec_err_w;
        for slot in [&mut s0, &mut s1, &mut s2, &mut gate_r, &mut exec_err_w] {
            if *slot < 0 {
                write_errno_and_exit(orig_err_w, libc::EBADF);
            }
            if *slot <= 4 {
                let moved = libc::fcntl(*slot, libc::F_DUPFD_CLOEXEC, 16);
                if moved < 0 {
                    write_errno_and_exit(orig_err_w, get_errno());
                }
                *slot = moved;
            }
        }
        for (src, dst) in [(s0, 0), (s1, 1), (s2, 2)] {
            if libc::dup2(src, dst) < 0 {
                write_errno_and_exit(exec_err_w, get_errno());
            }
            let fl = libc::fcntl(dst, libc::F_GETFD);
            if fl >= 0 && (fl & libc::FD_CLOEXEC) != 0 {
                let _ = libc::fcntl(dst, libc::F_SETFD, fl & !libc::FD_CLOEXEC);
            }
        }

        // Park gate_r at FD 3 (FD_CLOEXEC) and exec_err_w at FD 4 (FD_CLOEXEC).
        for (src, dst) in [(gate_r, 3), (exec_err_w, 4)] {
            if src != dst && libc::dup2(src, dst) < 0 {
                write_errno_and_exit(exec_err_w, get_errno());
            }
            let _ = libc::fcntl(dst, libc::F_SETFD, libc::FD_CLOEXEC);
        }

        // Close any relocated copies above 4 plus every inherited FD >= 5 (including grant writer).
        for fd in [s0, s1, s2, gate_r, exec_err_w] {
            if fd >= 5 {
                let _ = libc::close(fd);
            }
        }
        if let Err(err) = close_fds_from_5_async_safe(open_fds, max_seen_fd) {
            write_errno_and_exit(4, err);
        }

        if !cwd_ptr.is_null() && libc::chdir(cwd_ptr) < 0 {
            write_errno_and_exit(4, get_errno());
        }

        // Publish PGID == PID readiness ONLY after FD setup, FD close, and chdir have succeeded
        // so delayed setup expires the 5 s prep fuse instead of receiving `b'G'`.
        if libc::setsid() < 0 {
            write_errno_and_exit(4, get_errno());
        }

        let mut b = 0u8;
        loop {
            let n = libc::read(3, (&mut b as *mut u8).cast(), 1);
            if n == 1 && b == b'G' {
                let _ = libc::close(3);
                break;
            }
            if n < 0 && get_errno() == libc::EINTR {
                continue;
            }
            libc::_exit(129);
        }

        libc::execve(prog_ptr, argv_ptrs, envp_ptrs);
        let err = get_errno();
        write_errno_and_exit(4, err);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn caller_watch_ppid_fallback_detects_parent_change() {
        let w = CallerWatch::ppid_fallback(999_999);
        assert!(w.poll_now());
    }

    /// Wave 3 Oracle #10 (Unit Core):
    /// (a) `assert_single_threaded_for_fork()` fails closed when a second thread is active;
    /// (d) Linux `/proc/<pid>/stat` (with adversarial `"evil ) \n cmd"` comm name) and
    ///     `/proc/self/status` `Threads:` parsers work identically across platforms.
    #[test]
    fn oracle_c7_unit_multithread_reject_and_linux_proc_parsers() {
        // (a) Spawn a dummy thread and verify assert_single_threaded_for_fork() rejects!
        let barrier_in = std::sync::Arc::new(std::sync::Barrier::new(2));
        let barrier_out = std::sync::Arc::new(std::sync::Barrier::new(2));
        let bi = std::sync::Arc::clone(&barrier_in);
        let bo = std::sync::Arc::clone(&barrier_out);
        let h = std::thread::spawn(move || {
            bi.wait();
            bo.wait();
        });
        barrier_in.wait();
        let res = assert_single_threaded_for_fork();
        barrier_out.wait();
        h.join().unwrap();
        assert!(
            res.is_err(),
            "assert_single_threaded_for_fork MUST fail closed when >= 2 threads are live"
        );

        // (d1) /proc/self/status Threads parser
        let status_one = "Name:\theadless-exec\nState:\tR (running)\nThreads:\t1\nUid:\t501\t501\n";
        assert_eq!(parse_proc_status_threads(status_one).unwrap(), 1);
        let status_two = "Name:\theadless-exec\nThreads:\t2\n";
        assert_eq!(parse_proc_status_threads(status_two).unwrap(), 2);
        assert!(parse_proc_status_threads("Name:\tfoo\n").is_err());

        // (d2) /proc/<pid>/stat parser with adversarial `"evil ) \n cmd"` process name
        // Fields after `)`: 0=state 1=ppid 2=pgrp 3=session ... 19=starttime
        let mut fields = vec!["S", "1", "4242", "4242"];
        for _ in 4..19 {
            fields.push("0");
        }
        fields.push("123456"); // starttime ticks (index 19)
        let stat_line = format!("4242 (evil ) \n cmd) {}\n", fields.join(" "));
        let id = parse_proc_stat_identity(4242, 1000, &stat_line, 100)
            .expect("must parse adversarial comm name with ')' and '\\n'");
        assert_eq!(id.pid, 4242);
        assert_eq!(id.pgid, 4242);
        assert_eq!(id.uid, 1000);
        assert!(!id.is_zombie);
        assert_eq!(id.birth_us, 1_234_560_000);
        assert_eq!(id.comm, "evil ) \n cmd");

        // Zombie state parsing
        let mut zfields = fields.clone();
        zfields[0] = "Z";
        let zstat = format!("4242 (evil ) \n cmd) {}\n", zfields.join(" "));
        let zid = parse_proc_stat_identity(4242, 1000, &zstat, 100).unwrap();
        assert!(zid.is_zombie);
    }

    #[test]
    fn open_private_dir_nofollow_rejects_non_0700_and_symlink() {
        let base = std::env::temp_dir().join(format!("hx-priv-dir-{}", random_hex(6)));
        std::fs::create_dir_all(&base).unwrap();
        let good = base.join("good");
        mkdir_mode(&good, 0o700).unwrap();
        chmod_path(&good, 0o700).unwrap();
        assert!(open_private_dir_nofollow(&good).is_ok());

        let wide = base.join("wide");
        mkdir_mode(&wide, 0o755).unwrap();
        chmod_path(&wide, 0o755).unwrap();
        let err = open_private_dir_nofollow(&wide).unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::PermissionDenied);

        let link = base.join("link");
        std::os::unix::fs::symlink(&good, &link).unwrap();
        assert!(open_private_dir_nofollow(&link).is_err());
        assert!(mkdir_p_mode_700(&link).is_err());

        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn remove_owned_dir_by_identity_preserves_replacement_and_symlink() {
        let base = std::env::temp_dir().join(format!("hx-owned-rm-{}", random_hex(6)));
        std::fs::create_dir_all(&base).unwrap();

        let orig = base.join("home");
        mkdir_mode(&orig, 0o700).unwrap();
        chmod_path(&orig, 0o700).unwrap();
        let st = fstat(open_dir_nofollow(&orig).unwrap().as_raw_fd()).unwrap();

        // Swap `home` with a different directory containing a sentinel file.
        let moved = base.join("moved");
        std::fs::rename(&orig, &moved).unwrap();
        mkdir_mode(&orig, 0o700).unwrap();
        std::fs::write(orig.join("keep.txt"), b"preserve-me").unwrap();
        assert!(remove_owned_dir_by_identity(&orig, st.dev, st.ino).is_err());
        assert_eq!(
            std::fs::read(orig.join("keep.txt")).unwrap(),
            b"preserve-me"
        );

        // Swap `home` with a symlink pointing to an unrelated target directory.
        let target = base.join("target");
        std::fs::create_dir_all(&target).unwrap();
        std::fs::write(target.join("victim.txt"), b"untouched").unwrap();
        std::fs::remove_dir_all(&orig).unwrap();
        std::os::unix::fs::symlink(&target, &orig).unwrap();
        assert!(remove_owned_dir_by_identity(&orig, st.dev, st.ino).is_err());
        assert_eq!(
            std::fs::read(target.join("victim.txt")).unwrap(),
            b"untouched"
        );

        // Removing the genuine original directory (with nested read-only dir + symlink) succeeds.
        let nested = moved.join("ro_sub");
        mkdir_mode(&nested, 0o700).unwrap();
        std::fs::write(nested.join("inner.txt"), b"x").unwrap();
        std::os::unix::fs::symlink(&target, moved.join("sym_to_target")).unwrap();
        chmod_path(&nested, 0o500).unwrap();
        remove_owned_dir_by_identity(&moved, st.dev, st.ino).unwrap();
        assert!(!moved.exists());
        assert_eq!(
            std::fs::read(target.join("victim.txt")).unwrap(),
            b"untouched"
        );

        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn pending_wrapper_signal_detects_masked_sigterm() {
        if std::env::var("HX_TEST_PENDING_SIG").as_deref() == Ok("1") {
            block_wrapper_signals();
            assert_eq!(pending_wrapper_signal(), None);
            raise_self_signal_for_test(libc::SIGTERM);
            assert_eq!(pending_wrapper_signal(), Some(libc::SIGTERM));
            exit_immediate(0);
        }
        let exe = std::env::current_exe().unwrap();
        let st = std::process::Command::new(&exe)
            .args([
                "--exact",
                "os::tests::pending_wrapper_signal_detects_masked_sigterm",
                "--test-threads=1",
                "--nocapture",
            ])
            .env("HX_TEST_PENDING_SIG", "1")
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(0));
    }
}
