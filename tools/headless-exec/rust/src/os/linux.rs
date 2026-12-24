//! Linux kernel primitives: entry `close_range` seal, `pidfd_open` caller watch,
//! single-PID `/proc` identity, bounded forensic census, `boot_id`, and `posix_spawn` helper.

use std::ffi::CString;
use std::fs;
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::sync::atomic::{AtomicBool, Ordering};

use super::{
    ProcessIdentity, WaitStatus, open_devnull_ro, parse_proc_stat_identity,
    parse_proc_status_threads,
};

static ENTRY_FDS_SEALED: AtomicBool = AtomicBool::new(false);

pub fn get_errno() -> libc::c_int {
    // SAFETY: `__errno_location()` returns the thread-local errno pointer on Linux.
    unsafe { *libc::__errno_location() }
}

pub fn set_errno(val: libc::c_int) {
    // SAFETY: `__errno_location()` returns the thread-local errno pointer on Linux.
    unsafe {
        *libc::__errno_location() = val;
    }
}

/// Issue `SYS_close_range(3, u32::MAX, CLOSE_RANGE_CLOEXEC)` once at entry before helpers.
/// Fails closed on unsupported kernels or denied syscalls; no `/proc/self/fd` fallback.
pub fn seal_entry_fds() -> io::Result<()> {
    // SAFETY: `SYS_close_range` with `CLOSE_RANGE_CLOEXEC` only sets `FD_CLOEXEC` on FDs >= 3.
    let rc = unsafe {
        libc::syscall(
            libc::SYS_close_range,
            3u32,
            u32::MAX,
            libc::CLOSE_RANGE_CLOEXEC,
        )
    };
    if rc != 0 {
        return Err(io::Error::last_os_error());
    }
    ENTRY_FDS_SEALED.store(true, Ordering::SeqCst);
    Ok(())
}

pub fn assert_single_threaded_kernel() -> io::Result<()> {
    let status = fs::read_to_string("/proc/self/status")?;
    let count = parse_proc_status_threads(&status)?;
    if count != 1 {
        return Err(io::Error::other(format!(
            "refusing fork: /proc/self/status reported Threads={count} (expected 1)"
        )));
    }
    Ok(())
}

/// On Linux, post-fork FD closure relies strictly on `SYS_close_range(5, u32::MAX, 0)`.
pub fn snapshot_open_fds_pre_fork() -> io::Result<Vec<RawFd>> {
    Ok(Vec::new())
}

/// Strictly async-signal-safe FD closure for FDs >= 5 inside `child_post_fork_exec`.
/// Fails closed with `Err(errno)` if `SYS_close_range` is unsupported or denied.
// SAFETY: Must only be called in the single-threaded post-fork child before execve.
pub unsafe fn close_fds_from_5_async_safe(
    _open_fds: &[RawFd],
    _max_seen_fd: RawFd,
) -> Result<(), libc::c_int> {
    // SAFETY: raw `SYS_close_range(5, u32::MAX, 0)` syscall is async-signal-safe.
    if unsafe { libc::syscall(libc::SYS_close_range, 5u32, u32::MAX, 0u32) } == 0 {
        Ok(())
    } else {
        Err(get_errno())
    }
}

pub(super) fn decode_waitid_siginfo(info: &libc::siginfo_t) -> Option<WaitStatus> {
    // SAFETY: `info` was zero-initialized and populated by `waitid(P_PID, ...)`.
    let pid = unsafe { info.si_pid() };
    if pid == 0 {
        return None;
    }
    // SAFETY: `si_status` is valid when `si_pid != 0` from `waitid`.
    let status = unsafe { info.si_status() };
    Some(match info.si_code {
        libc::CLD_EXITED => WaitStatus::Exited(status),
        libc::CLD_KILLED | libc::CLD_DUMPED => WaitStatus::Signaled(status),
        _ => WaitStatus::Exited(1),
    })
}

pub fn capture_boot_id() -> Option<String> {
    let raw = fs::read_to_string("/proc/sys/kernel/random/boot_id").ok()?;
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.split_whitespace().count() != 1 {
        return None;
    }
    Some(format!("linux:{trimmed}"))
}

pub fn process_identity(pid: i32) -> Option<ProcessIdentity> {
    if pid <= 1 {
        return None;
    }
    let stat = fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    let md = fs::metadata(format!("/proc/{pid}")).ok()?;
    use std::os::unix::fs::MetadataExt;
    // SAFETY: `sysconf(_SC_CLK_TCK)` is a read-only POSIX query.
    let hz_raw = unsafe { libc::sysconf(libc::_SC_CLK_TCK) };
    let clk_tck = if hz_raw > 0 { hz_raw as u64 } else { 100 };
    parse_proc_stat_identity(pid, md.uid(), &stat, clk_tck)
}

/// Bounded forensic-only `/proc` census for timeout evidence (`<= limit + 1` matches).
/// Never used for supervision or lease quiescence.
pub fn list_pgid_forensic_candidates(pgid: i32, limit: usize) -> Vec<i32> {
    if pgid <= 1 || limit == 0 {
        return Vec::new();
    }
    let cap = limit.saturating_add(1);
    let mut out = Vec::new();
    if let Ok(entries) = fs::read_dir("/proc") {
        for entry in entries.flatten() {
            if out.len() >= cap {
                break;
            }
            if let Ok(pid) = entry.file_name().to_string_lossy().parse::<i32>()
                && let Some(id) = process_identity(pid)
                && id.pgid == pgid
            {
                out.push(pid);
            }
        }
    }
    out
}

pub struct CallerWatch {
    fd: Option<OwnedFd>,
    orig_ppid: i32,
    dead: AtomicBool,
}

impl CallerWatch {
    pub fn ppid_fallback(orig_ppid: i32) -> Self {
        let already_dead = orig_ppid <= 1 || super::getppid() != orig_ppid;
        Self {
            fd: None,
            orig_ppid,
            dead: AtomicBool::new(already_dead),
        }
    }

    pub fn new(orig_ppid: i32) -> io::Result<Self> {
        if orig_ppid <= 1 {
            return Ok(Self {
                fd: None,
                orig_ppid,
                dead: AtomicBool::new(true),
            });
        }
        // SAFETY: `pidfd_open` takes pid and flags=0; kernel returns an `O_CLOEXEC` descriptor.
        let raw = unsafe { libc::syscall(libc::SYS_pidfd_open, orig_ppid, 0u32) } as RawFd;
        if raw < 0 {
            let err = io::Error::last_os_error();
            if err.raw_os_error() == Some(libc::ESRCH) {
                return Ok(Self {
                    fd: None,
                    orig_ppid,
                    dead: AtomicBool::new(true),
                });
            }
            return Err(err);
        }
        // SAFETY: fresh owned pidfd returned by kernel.
        let fd = unsafe { OwnedFd::from_raw_fd(raw) };
        let already_dead = super::getppid() != orig_ppid;
        Ok(Self {
            fd: Some(fd),
            orig_ppid,
            dead: AtomicBool::new(already_dead),
        })
    }

    pub fn poll_now(&self) -> bool {
        if self.dead.load(Ordering::SeqCst) {
            return true;
        }
        if super::getppid() != self.orig_ppid {
            self.dead.store(true, Ordering::SeqCst);
            return true;
        }
        let Some(ref fd) = self.fd else {
            return false;
        };
        if super::poll_readable(fd.as_raw_fd(), 0).unwrap_or(false) {
            self.dead.store(true, Ordering::SeqCst);
            return true;
        }
        false
    }
}

/// Multithreaded-safe helper spawner relying on the entry `SYS_close_range` CLOEXEC seal
/// and atomic `O_CLOEXEC` creation for all wrapper-private FDs.
pub fn posix_spawn_helper(
    prog: &CString,
    argv: &[CString],
    envp: &[CString],
    stdout_w: Option<RawFd>,
) -> io::Result<i32> {
    if !ENTRY_FDS_SEALED.load(Ordering::SeqCst) {
        seal_entry_fds()?;
    }
    let devnull = open_devnull_ro()?;
    let mut argv_ptrs: Vec<*mut libc::c_char> =
        argv.iter().map(|s| s.as_ptr().cast_mut()).collect();
    argv_ptrs.push(std::ptr::null_mut());
    let mut envp_ptrs: Vec<*mut libc::c_char> =
        envp.iter().map(|s| s.as_ptr().cast_mut()).collect();
    envp_ptrs.push(std::ptr::null_mut());

    // SAFETY: `posix_spawn` attributes and file actions are initialized and destroyed before return.
    unsafe {
        let mut attr: libc::posix_spawnattr_t = std::mem::zeroed();
        let rc = libc::posix_spawnattr_init(&mut attr);
        if rc != 0 {
            return Err(io::Error::from_raw_os_error(rc));
        }
        let flags = (libc::POSIX_SPAWN_SETPGROUP as libc::c_short)
            | (libc::POSIX_SPAWN_SETSIGDEF as libc::c_short)
            | (libc::POSIX_SPAWN_SETSIGMASK as libc::c_short);
        let mut all_sigs: libc::sigset_t = std::mem::zeroed();
        libc::sigfillset(&mut all_sigs);
        let mut empty_sigs: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut empty_sigs);

        for check_rc in [
            libc::posix_spawnattr_setflags(&mut attr, flags),
            libc::posix_spawnattr_setpgroup(&mut attr, 0),
            libc::posix_spawnattr_setsigdefault(&mut attr, &all_sigs),
            libc::posix_spawnattr_setsigmask(&mut attr, &empty_sigs),
        ] {
            if check_rc != 0 {
                let _ = libc::posix_spawnattr_destroy(&mut attr);
                return Err(io::Error::from_raw_os_error(check_rc));
            }
        }

        let mut acts: libc::posix_spawn_file_actions_t = std::mem::zeroed();
        let rc = libc::posix_spawn_file_actions_init(&mut acts);
        if rc != 0 {
            let _ = libc::posix_spawnattr_destroy(&mut attr);
            return Err(io::Error::from_raw_os_error(rc));
        }

        let out_src = stdout_w.unwrap_or_else(|| devnull.as_raw_fd());
        for check_rc in [
            libc::posix_spawn_file_actions_adddup2(&mut acts, devnull.as_raw_fd(), 0),
            libc::posix_spawn_file_actions_adddup2(&mut acts, out_src, 1),
            libc::posix_spawn_file_actions_adddup2(&mut acts, devnull.as_raw_fd(), 2),
        ] {
            if check_rc != 0 {
                let _ = libc::posix_spawn_file_actions_destroy(&mut acts);
                let _ = libc::posix_spawnattr_destroy(&mut attr);
                return Err(io::Error::from_raw_os_error(check_rc));
            }
        }

        let mut child_pid: libc::pid_t = 0;
        let spawn_rc = libc::posix_spawn(
            &mut child_pid,
            prog.as_ptr(),
            &acts,
            &attr,
            argv_ptrs.as_ptr(),
            envp_ptrs.as_ptr(),
        );

        let _ = libc::posix_spawn_file_actions_destroy(&mut acts);
        let _ = libc::posix_spawnattr_destroy(&mut attr);

        if spawn_rc != 0 {
            return Err(io::Error::from_raw_os_error(spawn_rc));
        }
        Ok(child_pid)
    }
}
