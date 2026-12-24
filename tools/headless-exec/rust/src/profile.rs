//! `headless-run` argv[0] alias profile: 180/900/baseline/lease defaults, startup quarantine reap,
//! in-process fast dispatch, and POSIX 126/127 `HEADLESS_EXEC_BIN` override support.

use std::ffi::{OsStr, OsString};
use std::io::{self, Write};
use std::os::fd::RawFd;
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;

use crate::{cli, env_prep, lease, os};

pub const RUN_USAGE_TEXT: &str = "\
Usage:
  headless-run <command> [args...]
  headless-run [headless-exec flags...] -- <command> [args...]
  headless-run --reap

Runs <command> through headless-exec with automatic startup reaping of stale
crash/restart orphan leases, zero controlling TTY (/dev/tty -> ENXIO),
non-interactive environment defaults, and dual-clock -PGID timeouts.

Environment overrides:
  HEADLESS_IDLE_TIMEOUT  (default: 180)
  HEADLESS_WALL_TIMEOUT  (default: 900)
  HEADLESS_ENV_MODE      (default: baseline; set 'clean' for strict PATH/HOME isolation)
  HEADLESS_LEASE_DIR     (default: ~/.local/state/headless-exec/leases)
";

pub enum ProfileOutcome {
    Exit(i32),
    ExecInProcess(Vec<OsString>),
}

fn env_nonempty(key: &str) -> Option<OsString> {
    std::env::var_os(key).filter(|v| !v.is_empty())
}

fn resolve_lease_dir(
    lease: Option<OsString>,
    home: Option<OsString>,
) -> Result<PathBuf, &'static str> {
    if let Some(v) = lease.filter(|v| !v.is_empty()) {
        return Ok(PathBuf::from(v));
    }
    let home = home
        .filter(|h| !h.is_empty())
        .ok_or("headless-run: HOME is not set")?;
    Ok(PathBuf::from(home).join(".local/state/headless-exec/leases"))
}

/// Extract a validated `--receipt-fd N` from `extra_flags` so only validated wrapper inputs
/// are cleared of `FD_CLOEXEC` across intentional same-PID alias re-exec.
fn find_validated_receipt_fd(extra_flags: &[OsString]) -> Option<RawFd> {
    let (mut i, mut found) = (0usize, None);
    while i < extra_flags.len() {
        let b = extra_flags[i].as_bytes();
        if b == b"--receipt-fd" {
            found = extra_flags
                .get(i + 1)
                .and_then(|v| cli::parse_ascii_fd("--receipt-fd", v).ok());
            i += 2;
            continue;
        }
        if let Some(rest) = b.strip_prefix(b"--receipt-fd=") {
            found = cli::parse_ascii_fd("--receipt-fd", OsStr::from_bytes(rest)).ok();
        }
        i += 1;
    }
    found.filter(|&fd| os::fd_is_valid(fd))
}

fn split_profile_args(args: &[OsString]) -> Result<(&[OsString], &[OsString]), &'static str> {
    let (extra, cmd) = if args[0].as_bytes().starts_with(b"-") {
        let pos = args
            .iter()
            .position(|tok| tok == "--")
            .ok_or("[headless-run] error: flags before the command require '--' separator")?;
        (&args[..pos], &args[pos + 1..])
    } else {
        (&[][..], args)
    };
    if cmd.is_empty() {
        return Err("[headless-run] error: missing command to execute");
    }
    Ok((extra, cmd))
}

fn exit_err(code: i32, msg: impl std::fmt::Display) -> ProfileOutcome {
    let _ = writeln!(io::stderr(), "{msg}");
    ProfileOutcome::Exit(code)
}

fn build_exec_args(
    lease_dir: PathBuf,
    idle: Option<OsString>,
    wall: Option<OsString>,
    env_mode: Option<OsString>,
    extra: &[OsString],
    cmd: &[OsString],
) -> Vec<OsString> {
    let pick =
        |v: Option<OsString>, def: &str| v.filter(|s| !s.is_empty()).unwrap_or_else(|| def.into());
    let mut out = vec![
        "--lease-dir".into(),
        lease_dir.into_os_string(),
        "--idle-timeout".into(),
        pick(idle, "180"),
        "--wall-timeout".into(),
        pick(wall, "900"),
        "--env-mode".into(),
        pick(env_mode, "baseline"),
    ];
    out.extend_from_slice(extra);
    out.push("--".into());
    out.extend_from_slice(cmd);
    out
}

fn exec_override_bin(bin: &OsStr, argv: &[OsString], preserve_receipt_fd: Option<RawFd>) -> i32 {
    let fail = |code: i32, msg: &str| {
        let _ = writeln!(io::stderr(), "[headless-run] error: {msg}");
        code
    };
    if let Err(err) = os::seal_entry_fds() {
        return fail(
            126,
            &format!("failed to seal descriptors before exec: {err}"),
        );
    }
    let env = env_prep::current_env_map();
    let resolved = match env_prep::resolve_executable(bin, &env) {
        Ok(p) => p,
        Err((code, msg)) => return fail(code, &msg),
    };
    let mat = match env_prep::materialize_exec(&resolved, argv, &env) {
        Ok(m) => m,
        Err(msg) => return fail(126, &msg),
    };
    if let Some(fd) = preserve_receipt_fd {
        let _ = os::set_cloexec(fd, false);
    }
    os::unblock_wrapper_signals();
    let err = os::execve_raw(&mat.prog, &mat.argv, &mat.envp);
    fail(
        os::posix_spawn_exit_code(err.raw_os_error().unwrap_or(libc::EACCES)),
        &format!("exec {}: {err}", resolved.display()),
    )
}

fn resolve_unset_exec_fallback() -> Option<OsString> {
    let exe = std::env::current_exe().ok()?;
    if exe.file_name().and_then(|n| n.to_str()) == Some("headless-exec") {
        return None;
    }
    if let Ok(exe_st) = os::stat_path(&exe)
        && let Some(dir) = exe.parent()
        && let Ok(sib_st) = os::stat_path(&dir.join("headless-exec"))
        && exe_st.dev == sib_st.dev
        && exe_st.ino == sib_st.ino
    {
        return None;
    }
    Some(
        PathBuf::from(env_nonempty("HOME")?)
            .join(".local/bin/headless-exec")
            .into_os_string(),
    )
}

pub fn run_alias(args: &[OsString], orig_ppid: i32) -> ProfileOutcome {
    if args.is_empty() || args[0] == "-h" || args[0] == "--help" {
        let _ = io::stdout().write_all(RUN_USAGE_TEXT.as_bytes());
        let _ = io::stdout().flush();
        return ProfileOutcome::Exit(0);
    }
    if args[0] != "--reap" {
        match cli::parse_expected_ppid_env() {
            Ok(Some(expected)) if expected != orig_ppid => return ProfileOutcome::Exit(129),
            Ok(_) => {}
            Err(err) => {
                return exit_err(
                    err.exit_code,
                    format!("[headless-exec] argument error: {}", err.message),
                );
            }
        }
    }
    let lease_dir =
        match resolve_lease_dir(env_nonempty("HEADLESS_LEASE_DIR"), env_nonempty("HOME")) {
            Ok(dir) => dir,
            Err(msg) => return exit_err(1, msg),
        };
    if let Err(err) = os::mkdir_p_mode_700(&lease_dir) {
        return exit_err(
            1,
            format!(
                "[headless-run] error: cannot create lease directory {}: {err}",
                lease_dir.display()
            ),
        );
    }

    let override_bin = env_nonempty("HEADLESS_EXEC_BIN").or_else(resolve_unset_exec_fallback);
    if args[0] == "--reap" {
        if let Some(bin) = override_bin {
            let argv = vec![
                bin.clone(),
                "--reap-stale-leases".into(),
                "--lease-dir".into(),
                lease_dir.into_os_string(),
            ];
            return ProfileOutcome::Exit(exec_override_bin(&bin, &argv, None));
        }
        let (summary, rc) = lease::reap_stale_sync(&lease_dir, cli::DEFAULT_KILL_GRACE_S);
        let _ = writeln!(io::stdout(), "{summary}");
        return ProfileOutcome::Exit(rc);
    }

    if lease::reap_stale_startup_sync(&lease_dir, cli::DEFAULT_KILL_GRACE_S).1 != 0 {
        let _ = writeln!(
            io::stderr(),
            "[headless-run] warning: unresolved stale lease(s) in {} (run `headless-run --reap` to inspect)",
            lease_dir.display()
        );
    }

    let (extra_flags, cmd_slice) = match split_profile_args(args) {
        Ok(parts) => parts,
        Err(msg) => return exit_err(2, msg),
    };
    let preserve_fd = find_validated_receipt_fd(extra_flags);
    let exec_args = build_exec_args(
        lease_dir,
        env_nonempty("HEADLESS_IDLE_TIMEOUT"),
        env_nonempty("HEADLESS_WALL_TIMEOUT"),
        env_nonempty("HEADLESS_ENV_MODE"),
        extra_flags,
        cmd_slice,
    );
    if let Some(bin) = override_bin {
        let mut argv = Vec::with_capacity(1 + exec_args.len());
        argv.push(bin.clone());
        argv.extend(exec_args);
        return ProfileOutcome::Exit(exec_override_bin(&bin, &argv, preserve_fd));
    }
    ProfileOutcome::ExecInProcess(exec_args)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::fd::AsRawFd;

    fn os_vec(items: &[&str]) -> Vec<OsString> {
        items.iter().map(OsString::from).collect()
    }

    #[test]
    fn profile_defaults_overrides_and_separator_rules() {
        assert_eq!(
            resolve_lease_dir(None, Some(OsString::from("/tmp/u"))).unwrap(),
            PathBuf::from("/tmp/u/.local/state/headless-exec/leases")
        );
        assert_eq!(
            resolve_lease_dir(Some(OsString::from("/var/leases")), None).unwrap(),
            PathBuf::from("/var/leases")
        );
        assert!(resolve_lease_dir(None, None).is_err());
        assert!(resolve_lease_dir(Some(OsString::new()), Some(OsString::new())).is_err());

        assert!(split_profile_args(&os_vec(&["--idle-timeout", "5", "true"])).is_err());
        assert!(split_profile_args(&os_vec(&["--"])).is_err());
        let raw = os_vec(&["--idle-timeout", "10", "--", "echo", "--raw"]);
        let (extra, cmd) = split_profile_args(&raw).unwrap();
        assert_eq!(extra, os_vec(&["--idle-timeout", "10"]));
        assert_eq!(cmd, os_vec(&["echo", "--raw"]));

        let args = build_exec_args(
            PathBuf::from("/tmp/ld"),
            None,
            Some(OsString::new()),
            Some(OsString::from("clean")),
            extra,
            cmd,
        );
        assert_eq!(
            args,
            os_vec(&[
                "--lease-dir",
                "/tmp/ld",
                "--idle-timeout",
                "180",
                "--wall-timeout",
                "900",
                "--env-mode",
                "clean",
                "--idle-timeout",
                "10",
                "--",
                "echo",
                "--raw",
            ])
        );
    }

    #[test]
    fn find_validated_receipt_fd_checks_syntax_and_validity() {
        let (_r, w) = os::pipe_cloexec().unwrap();
        let wfd = w.as_raw_fd();
        let wfd_str = wfd.to_string();

        assert_eq!(
            find_validated_receipt_fd(&os_vec(&["--receipt-fd", &wfd_str])),
            Some(wfd)
        );
        assert_eq!(
            find_validated_receipt_fd(&os_vec(&[&format!("--receipt-fd={wfd_str}")])),
            Some(wfd)
        );
        assert_eq!(
            find_validated_receipt_fd(&os_vec(&["--receipt-fd", &wfd_str, "--receipt-fd"])),
            None
        );
        assert_eq!(
            find_validated_receipt_fd(&os_vec(&["--receipt-fd", &wfd_str, "--receipt-fd=1"])),
            None
        );
        assert_eq!(
            find_validated_receipt_fd(&os_vec(&["--receipt-fd", "99999"])),
            None
        );
    }

    #[test]
    fn exec_override_bin_reports_posix_126_and_127() {
        let missing = OsString::from("/nonexistent-hx-override-bin-xyz");
        assert_eq!(exec_override_bin(&missing, &[missing.clone()], None), 127);

        let dir = std::env::temp_dir().join(format!("hx-prof-126-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_os = dir.clone().into_os_string();
        assert_eq!(exec_override_bin(&dir_os, &[dir_os.clone()], None), 126);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
