//! macOS kernel primitives: Darwin `posix_spawn`, `libproc` identity/FD snapshot,
//! `kqueue` caller watch, and boot session UUID.

use std::ffi::CString;
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::sync::atomic::{AtomicBool, Ordering};

use super::{
    GatedSpawnResult, ProcessIdentity, SingleThreadedToken, WaitStatus, open_devnull_ro,
    set_cloexec,
};

const PROC_PGRP_ONLY: u32 = 2;
const DARWIN_SZOMB: u32 = 5;
const MAX_PROC_FD_BUFFER: usize = 64 * 1024 * 1024;
const POSIX_SPAWN_SETSID_DARWIN: libc::c_short = 0x0400;
const POSIX_SPAWN_CLOEXEC_DEFAULT_DARWIN: libc::c_short = 0x4000;

// SAFETY: Darwin libc symbol available since macOS 10.15 (<sys/spawn.h>).
unsafe extern "C" {
    fn posix_spawn_file_actions_addchdir_np(
        file_actions: *mut libc::posix_spawn_file_actions_t,
        path: *const libc::c_char,
    ) -> libc::c_int;
}

pub fn get_errno() -> libc::c_int {
    // SAFETY: `__error()` returns the thread-local errno pointer on Darwin.
    unsafe { *libc::__error() }
}

pub fn set_errno(val: libc::c_int) {
    // SAFETY: `__error()` returns the thread-local errno pointer on Darwin.
    unsafe {
        *libc::__error() = val;
    }
}

/// Entry FD seal is a no-op on Darwin (`POSIX_SPAWN_CLOEXEC_DEFAULT` and `PROC_PIDLISTFDS` close FDs).
pub fn seal_entry_fds() -> io::Result<()> {
    Ok(())
}

fn cstr_to_string_lossy(buf: &[libc::c_char]) -> String {
    // SAFETY: `c_char` and `u8` have identical size and alignment; reading within `buf`.
    let bytes: &[u8] = unsafe { std::slice::from_raw_parts(buf.as_ptr().cast::<u8>(), buf.len()) };
    let end = bytes.iter().position(|&b| b == 0).unwrap_or(bytes.len());
    String::from_utf8_lossy(&bytes[..end]).into_owned()
}

pub(super) fn decode_waitid_siginfo(info: &libc::siginfo_t) -> Option<WaitStatus> {
    if info.si_pid == 0 {
        return None;
    }
    Some(match info.si_code {
        libc::CLD_EXITED => WaitStatus::Exited(info.si_status),
        libc::CLD_KILLED | libc::CLD_DUMPED => WaitStatus::Signaled(info.si_status),
        _ => WaitStatus::Exited(1),
    })
}

pub fn assert_single_threaded_kernel() -> io::Result<()> {
    // SAFETY: zero-initialized `proc_taskinfo` filled by `proc_pidinfo(PROC_PIDTASKINFO)`.
    let mut info: libc::proc_taskinfo = unsafe { std::mem::zeroed() };
    let expected = std::mem::size_of::<libc::proc_taskinfo>() as libc::c_int;
    let pid = super::getpid();
    // SAFETY: valid writable buffer of size `expected`.
    let ret = unsafe {
        libc::proc_pidinfo(
            pid,
            libc::PROC_PIDTASKINFO,
            0,
            (&mut info as *mut libc::proc_taskinfo).cast(),
            expected,
        )
    };
    if ret != expected {
        return Err(io::Error::other(
            "proc_pidinfo(PROC_PIDTASKINFO) failed before fork",
        ));
    }
    if info.pti_threadnum != 1 {
        return Err(io::Error::other(format!(
            "refusing fork: kernel reported pti_threadnum={} (expected 1)",
            info.pti_threadnum
        )));
    }
    Ok(())
}

pub fn snapshot_open_fds_pre_fork() -> io::Result<Vec<RawFd>> {
    let pid = super::getpid();
    let fdinfo_size = std::mem::size_of::<libc::proc_fdinfo>();
    // SAFETY: querying required buffer length with null pointer.
    let needed =
        unsafe { libc::proc_pidinfo(pid, libc::PROC_PIDLISTFDS, 0, std::ptr::null_mut(), 0) };
    if needed <= 0 {
        return Err(io::Error::other(
            "proc_pidinfo(PROC_PIDLISTFDS) size query failed before fork",
        ));
    }
    let mut alloc = ((needed as usize) + fdinfo_size * 32).max(fdinfo_size * 64);
    while alloc <= MAX_PROC_FD_BUFFER {
        let slots = alloc / fdinfo_size;
        // SAFETY: `proc_fdinfo` is a plain C struct safe to zero-initialize.
        let mut buf: Vec<libc::proc_fdinfo> = vec![unsafe { std::mem::zeroed() }; slots];
        let byte_len = (slots * fdinfo_size) as libc::c_int;
        // SAFETY: `buf` has `byte_len` writable bytes.
        let ret = unsafe {
            libc::proc_pidinfo(
                pid,
                libc::PROC_PIDLISTFDS,
                0,
                buf.as_mut_ptr().cast(),
                byte_len,
            )
        };
        if ret <= 0 || !(ret as usize).is_multiple_of(fdinfo_size) {
            return Err(io::Error::other(
                "proc_pidinfo(PROC_PIDLISTFDS) enumeration failed before fork",
            ));
        }
        if (ret as usize) < (slots * fdinfo_size) {
            let count = (ret as usize) / fdinfo_size;
            return Ok(buf[..count].iter().map(|item| item.proc_fd).collect());
        }
        alloc = alloc.saturating_mul(2);
    }
    Err(io::Error::other(
        "proc_pidinfo(PROC_PIDLISTFDS) exceeded 64 MiB buffer limit before fork",
    ))
}

/// Strictly async-signal-safe FD closure for FDs >= 5 inside `child_post_fork_exec`.
// SAFETY: Must only be called in the single-threaded post-fork child before execve.
pub unsafe fn close_fds_from_5_async_safe(
    open_fds: &[RawFd],
    max_seen_fd: RawFd,
) -> Result<(), libc::c_int> {
    // SAFETY: only invokes raw `libc::close` on integers >= 5; no allocation or locks.
    unsafe {
        for &fd in open_fds {
            if fd >= 5 {
                let _ = libc::close(fd);
            }
        }
        let sweep_max = max_seen_fd.clamp(128, 1024);
        for fd in 5..=sweep_max {
            let _ = libc::close(fd);
        }
    }
    Ok(())
}

pub fn capture_boot_id() -> Option<String> {
    let name = CString::new("kern.bootsessionuuid").ok()?;
    let mut len: libc::size_t = 0;
    // SAFETY: querying sysctl length with null output buffer.
    if unsafe {
        libc::sysctlbyname(
            name.as_ptr(),
            std::ptr::null_mut(),
            &mut len,
            std::ptr::null_mut(),
            0,
        )
    } != 0
        || len == 0
        || len > 256
    {
        return None;
    }
    let mut buf = vec![0u8; len];
    // SAFETY: `buf` has `len` writable bytes.
    if unsafe {
        libc::sysctlbyname(
            name.as_ptr(),
            buf.as_mut_ptr().cast(),
            &mut len,
            std::ptr::null_mut(),
            0,
        )
    } != 0
    {
        return None;
    }
    buf.truncate(len);
    while buf.last() == Some(&0) {
        buf.pop();
    }
    let s = String::from_utf8(buf).ok()?;
    let trimmed = s.trim();
    if trimmed.is_empty() || trimmed.split_whitespace().count() != 1 {
        return None;
    }
    Some(format!("darwin:{trimmed}"))
}

pub fn process_identity(pid: i32) -> Option<ProcessIdentity> {
    if pid <= 1 {
        return None;
    }
    // SAFETY: zero-initialized `proc_bsdinfo` matching Darwin `<sys/proc_info.h>`.
    let mut info: libc::proc_bsdinfo = unsafe { std::mem::zeroed() };
    let expected = std::mem::size_of::<libc::proc_bsdinfo>() as libc::c_int;
    // SAFETY: valid writable `proc_bsdinfo` pointer.
    let ret = unsafe {
        libc::proc_pidinfo(
            pid,
            libc::PROC_PIDTBSDINFO,
            0,
            (&mut info as *mut libc::proc_bsdinfo).cast(),
            expected,
        )
    };
    if ret != expected || info.pbi_pid as i32 != pid || info.pbi_start_tvsec == 0 {
        return None;
    }
    let birth_us = info
        .pbi_start_tvsec
        .saturating_mul(1_000_000)
        .saturating_add(info.pbi_start_tvusec);
    let mut comm = cstr_to_string_lossy(&info.pbi_name);
    if comm.is_empty() {
        comm = cstr_to_string_lossy(&info.pbi_comm);
    }
    Some(ProcessIdentity {
        pid,
        ppid: info.pbi_ppid as i32,
        pgid: info.pbi_pgid as i32,
        uid: info.pbi_uid,
        birth_us,
        start_sec: info.pbi_start_tvsec as i64,
        start_usec: info.pbi_start_tvusec as i64,
        status: info.pbi_status,
        is_zombie: info.pbi_status == DARWIN_SZOMB,
        comm,
    })
}

pub fn try_list_pgid_candidates(pgid: i32) -> Option<Vec<i32>> {
    if pgid <= 1 {
        return None;
    }
    let mut pids = vec![0 as libc::c_int; 4096];
    let byte_cap = (pids.len() * std::mem::size_of::<libc::c_int>()) as libc::c_int;
    super::set_errno(0);
    // SAFETY: `pids` is a valid writable buffer of `byte_cap` bytes.
    let used = unsafe {
        libc::proc_listpids(
            PROC_PGRP_ONLY,
            pgid as u32,
            pids.as_mut_ptr().cast(),
            byte_cap,
        )
    };
    if used < 0 || used >= byte_cap || (used == 0 && super::get_errno() != 0) {
        return None;
    }
    let count = (used as usize) / std::mem::size_of::<libc::c_int>();
    Some(pids[..count].iter().copied().filter(|&p| p > 0).collect())
}

pub fn list_pgid_candidates(pgid: i32) -> Vec<i32> {
    try_list_pgid_candidates(pgid).unwrap_or_default()
}

pub fn list_pgid_forensic_candidates(pgid: i32, limit: usize) -> Vec<i32> {
    let mut v = list_pgid_candidates(pgid);
    v.truncate(limit.saturating_add(1));
    v
}

/// Caller-death watch backed by Darwin `kqueue` with `EVFILT_PROC(NOTE_EXIT)` and
/// `getppid()` fallback. Polled synchronously via zero-timeout `kevent` (`< 1 us`).
pub struct CallerWatch {
    kq: Option<OwnedFd>,
    orig_ppid: i32,
    dead: AtomicBool,
}

impl CallerWatch {
    pub fn ppid_fallback(orig_ppid: i32) -> Self {
        let already_dead = orig_ppid <= 1 || super::getppid() != orig_ppid;
        Self {
            kq: None,
            orig_ppid,
            dead: AtomicBool::new(already_dead),
        }
    }

    pub fn new(orig_ppid: i32) -> io::Result<Self> {
        if orig_ppid <= 1 {
            return Ok(Self {
                kq: None,
                orig_ppid,
                dead: AtomicBool::new(true),
            });
        }
        // SAFETY: `kqueue()` has no preconditions.
        let fd = unsafe { libc::kqueue() };
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        // SAFETY: fresh owned kqueue descriptor.
        let kq = unsafe { OwnedFd::from_raw_fd(fd) };
        set_cloexec(kq.as_raw_fd(), true)?;

        let ev = libc::kevent {
            ident: orig_ppid as libc::uintptr_t,
            filter: libc::EVFILT_PROC,
            flags: libc::EV_ADD | libc::EV_ENABLE | libc::EV_ONESHOT,
            fflags: libc::NOTE_EXIT,
            data: 0,
            udata: std::ptr::null_mut(),
        };
        // SAFETY: registering one initialized kevent with no output list.
        let rc = unsafe {
            libc::kevent(
                kq.as_raw_fd(),
                &ev,
                1,
                std::ptr::null_mut(),
                0,
                std::ptr::null(),
            )
        };
        if rc < 0 {
            let err = io::Error::last_os_error();
            if err.raw_os_error() == Some(libc::ESRCH) {
                return Ok(Self {
                    kq: Some(kq),
                    orig_ppid,
                    dead: AtomicBool::new(true),
                });
            }
            return Err(err);
        }
        let already_dead = super::getppid() != orig_ppid;
        Ok(Self {
            kq: Some(kq),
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
        let Some(ref kq) = self.kq else {
            return false;
        };
        // SAFETY: `kevent` is a plain C struct safe to zero-initialize.
        let mut out: libc::kevent = unsafe { std::mem::zeroed() };
        let zero_ts = libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        };
        // SAFETY: zero-timeout kevent poll on our owned kqueue descriptor.
        let rc =
            unsafe { libc::kevent(kq.as_raw_fd(), std::ptr::null(), 0, &mut out, 1, &zero_ts) };
        if rc > 0 {
            self.dead.store(true, Ordering::SeqCst);
            return true;
        }
        false
    }
}

/// Shared Darwin `posix_spawn` driver for unleased workloads (`SETSID`) and helpers (`SETPGROUP`).
#[allow(clippy::too_many_arguments)]
fn posix_spawn_darwin(
    prog: &CString,
    argv: &[CString],
    envp: &[CString],
    cwd: Option<&CString>,
    fds: [RawFd; 3],
    new_session: bool,
) -> Result<i32, i32> {
    let mut argv_ptrs: Vec<*mut libc::c_char> =
        argv.iter().map(|s| s.as_ptr().cast_mut()).collect();
    argv_ptrs.push(std::ptr::null_mut());
    let mut envp_ptrs: Vec<*mut libc::c_char> =
        envp.iter().map(|s| s.as_ptr().cast_mut()).collect();
    envp_ptrs.push(std::ptr::null_mut());

    // SAFETY: `posix_spawnattr_t` and `posix_spawn_file_actions_t` are initialized and destroyed before return.
    unsafe {
        let mut attr: libc::posix_spawnattr_t = std::mem::zeroed();
        let rc = libc::posix_spawnattr_init(&mut attr);
        if rc != 0 {
            return Err(rc);
        }
        let group_flag = if new_session {
            POSIX_SPAWN_SETSID_DARWIN
        } else {
            libc::POSIX_SPAWN_SETPGROUP as libc::c_short
        };
        let flags = (libc::POSIX_SPAWN_SETSIGDEF as libc::c_short)
            | (libc::POSIX_SPAWN_SETSIGMASK as libc::c_short)
            | POSIX_SPAWN_CLOEXEC_DEFAULT_DARWIN
            | group_flag;
        let mut all_sigs: libc::sigset_t = std::mem::zeroed();
        libc::sigfillset(&mut all_sigs);
        let mut empty_sigs: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut empty_sigs);

        for rc in [
            libc::posix_spawnattr_setflags(&mut attr, flags),
            if new_session {
                0
            } else {
                libc::posix_spawnattr_setpgroup(&mut attr, 0)
            },
            libc::posix_spawnattr_setsigdefault(&mut attr, &all_sigs),
            libc::posix_spawnattr_setsigmask(&mut attr, &empty_sigs),
        ] {
            if rc != 0 {
                let _ = libc::posix_spawnattr_destroy(&mut attr);
                return Err(rc);
            }
        }

        let mut acts: libc::posix_spawn_file_actions_t = std::mem::zeroed();
        let rc = libc::posix_spawn_file_actions_init(&mut acts);
        if rc != 0 {
            let _ = libc::posix_spawnattr_destroy(&mut attr);
            return Err(rc);
        }

        for rc in [
            libc::posix_spawn_file_actions_adddup2(&mut acts, fds[0], 0),
            libc::posix_spawn_file_actions_adddup2(&mut acts, fds[1], 1),
            libc::posix_spawn_file_actions_adddup2(&mut acts, fds[2], 2),
            cwd.map_or(0, |c| {
                posix_spawn_file_actions_addchdir_np(&mut acts, c.as_ptr())
            }),
        ] {
            if rc != 0 {
                let _ = libc::posix_spawn_file_actions_destroy(&mut acts);
                let _ = libc::posix_spawnattr_destroy(&mut attr);
                return Err(rc);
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
            return Err(spawn_rc);
        }
        Ok(child_pid)
    }
}

/// Direct Darwin `posix_spawn` workload fast path when `--lease-dir` is omitted.
#[allow(clippy::too_many_arguments)]
pub fn spawn_workload_posix_spawn(
    prog: &CString,
    argv: &[CString],
    envp: &[CString],
    cwd: Option<&CString>,
    devnull_fd: RawFd,
    stdout_w: RawFd,
    stderr_w: RawFd,
    _token: &SingleThreadedToken,
) -> Result<GatedSpawnResult, i32> {
    let child_pid = posix_spawn_darwin(
        prog,
        argv,
        envp,
        cwd,
        [devnull_fd, stdout_w, stderr_w],
        true,
    )?;
    Ok(GatedSpawnResult {
        child_pid,
        gate_w: None,
        exec_err_r: None,
    })
}

/// Multithreaded-safe helper spawner placing helper in its own process group (`pgid == helper_pid`).
pub fn posix_spawn_helper(
    prog: &CString,
    argv: &[CString],
    envp: &[CString],
    stdout_w: Option<RawFd>,
) -> io::Result<i32> {
    let devnull = open_devnull_ro()?;
    let out_src = stdout_w.unwrap_or_else(|| devnull.as_raw_fd());
    posix_spawn_darwin(
        prog,
        argv,
        envp,
        None,
        [devnull.as_raw_fd(), out_src, devnull.as_raw_fd()],
        false,
    )
    .map_err(io::Error::from_raw_os_error)
}
