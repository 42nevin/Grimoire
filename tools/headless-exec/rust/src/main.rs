#![deny(unsafe_code)]

mod cli;
mod env_prep;
mod hook;
mod lease;
#[allow(unsafe_code)]
mod os;
mod probe;
mod profile;
mod receipt;
mod sink;
mod supervisor;

use std::ffi::OsString;
use std::io::{self, Write};
use std::path::Path;
use std::process::ExitCode;

use crate::cli::Invocation;
use crate::os::SingleThreadedToken;
use crate::profile::ProfileOutcome;

fn detect_argv0_stem(argv0: Option<&OsString>) -> &str {
    let Some(raw) = argv0 else {
        return "headless-exec";
    };
    Path::new(raw)
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("headless-exec")
}

fn dispatch_exec(args: &[OsString], orig_ppid: i32, token: SingleThreadedToken) -> i32 {
    match cli::parse_exec_args(args) {
        Ok(Invocation::Help(text)) => {
            os::unblock_wrapper_signals();
            let _ = io::stdout().write_all(text.as_bytes());
            let _ = io::stdout().flush();
            0
        }
        Ok(Invocation::Reap {
            lease_dir,
            kill_grace,
        }) => {
            os::unblock_wrapper_signals();
            let (summary, rc) = lease::reap_stale_sync(&lease_dir, kill_grace);
            let _ = writeln!(io::stdout(), "{summary}");
            rc
        }
        Ok(Invocation::Run(cfg)) => {
            os::init_nonce_seed();
            supervisor::run_exec(*cfg, orig_ppid, token)
        }
        Err(err) => {
            os::unblock_wrapper_signals();
            let _ = writeln!(
                io::stderr(),
                "[headless-exec] argument error: {}",
                err.message
            );
            err.exit_code
        }
    }
}

fn main() -> ExitCode {
    let orig_ppid = os::getppid();
    os::restore_waitable_sigchld();

    let all_args: Vec<OsString> = std::env::args_os().collect();
    let stem = detect_argv0_stem(all_args.first());
    let rest = if all_args.len() > 1 {
        &all_args[1..]
    } else {
        &[]
    };

    // Zero-Tokio synchronous fast path for `headless-hook` and `headless-exec hook`.
    if stem == "headless-hook" {
        let rc = hook::run_sync(rest);
        return ExitCode::from((rc & 0xff) as u8);
    }
    if stem != "headless-run" && rest.first().is_some_and(|a| a == "hook") {
        let rc = hook::run_sync(&rest[1..]);
        return ExitCode::from((rc & 0xff) as u8);
    }

    // Mask wrapper termination signals and SIGCHLD until Tokio signal streams are armed.
    os::block_wrapper_signals();
    let token = SingleThreadedToken::acquire_once();

    let rc = if stem == "headless-run" {
        match profile::run_alias(rest, orig_ppid) {
            ProfileOutcome::Exit(code) => code,
            ProfileOutcome::ExecInProcess(exec_args) => dispatch_exec(&exec_args, orig_ppid, token),
        }
    } else {
        dispatch_exec(rest, orig_ppid, token)
    };

    ExitCode::from((rc & 0xff) as u8)
}
