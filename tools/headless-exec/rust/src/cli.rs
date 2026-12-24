//! Byte-exact `OsString` CLI parser and ASCII numeric validation (exit 2 on usage errors).

use std::ffi::{OsStr, OsString};
use std::os::fd::RawFd;
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::str::FromStr;
use std::time::{Duration, Instant};

const MAX_REPRESENTABLE_TIMEOUT_S: f64 = 3_153_600_000.0;

pub const DEFAULT_IDLE_TIMEOUT_S: f64 = 120.0;
pub const DEFAULT_WALL_TIMEOUT_S: f64 = 600.0;
pub const DEFAULT_KILL_GRACE_S: f64 = 0.25;
pub const DEFAULT_TAIL_LINES: usize = 40;
pub const DEFAULT_FORENSIC_BUDGET_S: f64 = 0.25;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EnvMode {
    Baseline,
    Clean,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ForensicsMode {
    Auto,
    Off,
}

#[derive(Debug, Clone)]
pub struct ExecConfig {
    pub idle_timeout: f64,
    pub wall_timeout: f64,
    pub idle_timeout_explicit: bool,
    pub wall_timeout_explicit: bool,
    pub kill_grace: f64,
    pub tail_lines: usize,
    pub receipt_fd: Option<RawFd>,
    pub forensics: ForensicsMode,
    pub forensic_budget: f64,
    pub forensic_dir: Option<PathBuf>,
    pub env_mode: EnvMode,
    pub clean_path: Option<OsString>,
    pub allow_env: Vec<OsString>,
    pub set_env: Vec<OsString>,
    pub no_parent_watch: bool,
    pub expected_ppid: Option<i32>,
    pub lease_dir: Option<PathBuf>,
    pub cwd: Option<PathBuf>,
    pub command: Vec<OsString>,
}

#[derive(Debug, Clone)]
pub enum Invocation {
    Run(Box<ExecConfig>),
    Reap { lease_dir: PathBuf, kill_grace: f64 },
    Help(&'static str),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CliError {
    pub message: String,
    pub exit_code: i32,
}

impl CliError {
    pub fn usage(msg: impl Into<String>) -> Self {
        Self {
            message: msg.into(),
            exit_code: 2,
        }
    }
}

pub const EXEC_HELP_TEXT: &str = "\
usage: headless-exec [run] [--idle-timeout SECONDS] [--wall-timeout SECONDS]
                     [--kill-grace SECONDS] [--tail-lines N] [--receipt-fd N]
                     [--forensics {auto,off}] [--forensic-budget SECONDS]
                     [--forensic-dir DIR] [--env-mode {baseline,clean}]
                     [--clean-path PATH] [--allow-env KEY] [--set-env KEY=VAL]
                     [--cwd DIR] [--no-parent-watch] [--lease-dir DIR]
                     [--reap-stale-leases] [--] command [args...]

Execute a batch command detached from any controlling TTY with dual-clock timeouts and PGID reaping.
";

fn validate_representable_duration(
    flag: &str,
    secs: f64,
    allow_zero: bool,
) -> Result<(), CliError> {
    if !secs.is_finite() || (allow_zero && secs < 0.0) || (!allow_zero && secs <= 0.0) {
        let cmp = if allow_zero { ">= 0" } else { "> 0" };
        return Err(CliError::usage(format!(
            "argument {flag}: must be finite and {cmp}"
        )));
    }
    let dur = (secs <= MAX_REPRESENTABLE_TIMEOUT_S)
        .then(|| Duration::try_from_secs_f64(secs).ok())
        .flatten()
        .ok_or_else(|| CliError::usage(format!("argument {flag}: duration out of range")))?;
    if Instant::now().checked_add(dur).is_none()
        || tokio::time::Instant::now().checked_add(dur).is_none()
    {
        return Err(CliError::usage(format!(
            "argument {flag}: deadline overflows clock"
        )));
    }
    Ok(())
}

fn parse_ascii_f64(flag: &str, raw: &OsStr) -> Result<f64, CliError> {
    let bytes = raw.as_bytes();
    if bytes.is_empty() || !bytes.iter().all(|b| b.is_ascii()) {
        return Err(CliError::usage(format!(
            "argument {flag}: invalid ASCII number"
        )));
    }
    let s = std::str::from_utf8(bytes)
        .map_err(|_| CliError::usage(format!("argument {flag}: invalid ASCII number")))?
        .trim();
    let v: f64 = s
        .parse()
        .map_err(|_| CliError::usage(format!("argument {flag}: invalid number {s:?}")))?;
    if !v.is_finite() {
        return Err(CliError::usage(format!(
            "argument {flag}: value must be finite"
        )));
    }
    Ok(v)
}

fn parse_ascii_uint<T: FromStr>(label: &str, raw: &OsStr) -> Result<T, CliError> {
    let bytes = raw.as_bytes();
    if bytes.is_empty() || !bytes.iter().all(|b| b.is_ascii_digit()) {
        return Err(CliError::usage(format!(
            "{label}: expected non-negative ASCII integer"
        )));
    }
    let s = std::str::from_utf8(bytes)
        .map_err(|_| CliError::usage(format!("{label}: invalid integer")))?;
    s.parse::<T>()
        .map_err(|_| CliError::usage(format!("{label}: integer out of range")))
}

pub fn parse_ascii_fd(flag: &str, raw: &OsStr) -> Result<RawFd, CliError> {
    let fd: RawFd = parse_ascii_uint(flag, raw)?;
    if fd < 3 {
        return Err(CliError::usage(format!("argument {flag}: fd must be >= 3")));
    }
    Ok(fd)
}

pub fn parse_expected_ppid_raw(raw: Option<&OsStr>) -> Result<Option<i32>, CliError> {
    let Some(raw) = raw else {
        return Ok(None);
    };
    let pid: i32 = parse_ascii_uint("HEADLESS_EXPECTED_PPID", raw)?;
    if pid <= 0 {
        return Err(CliError::usage(
            "HEADLESS_EXPECTED_PPID must be a positive ASCII integer",
        ));
    }
    Ok(Some(pid))
}

pub fn parse_expected_ppid_env() -> Result<Option<i32>, CliError> {
    parse_expected_ppid_raw(std::env::var_os("HEADLESS_EXPECTED_PPID").as_deref())
}

fn validate_nonempty_path(flag: &str, v: OsString) -> Result<PathBuf, CliError> {
    if v.is_empty() || v.as_bytes().contains(&0) {
        return Err(CliError::usage(format!("argument {flag}: invalid path")));
    }
    Ok(PathBuf::from(v))
}

fn split_flag_bytes(raw: &OsStr) -> (&[u8], Option<&OsStr>) {
    let bytes = raw.as_bytes();
    match bytes.iter().position(|&b| b == b'=') {
        Some(pos) => (&bytes[..pos], Some(OsStr::from_bytes(&bytes[pos + 1..]))),
        None => (bytes, None),
    }
}

pub fn parse_exec_args(args: &[OsString]) -> Result<Invocation, CliError> {
    let mut idle_timeout = DEFAULT_IDLE_TIMEOUT_S;
    let mut wall_timeout = DEFAULT_WALL_TIMEOUT_S;
    let mut idle_timeout_explicit = false;
    let mut wall_timeout_explicit = false;
    let mut kill_grace = DEFAULT_KILL_GRACE_S;
    let mut tail_lines = DEFAULT_TAIL_LINES;
    let mut receipt_fd: Option<RawFd> = None;
    let mut forensics_cli: Option<ForensicsMode> = None;
    let mut forensic_budget_cli: Option<f64> = None;
    let mut forensic_dir_cli: Option<PathBuf> = None;
    let mut env_mode = EnvMode::Baseline;
    let mut clean_path: Option<OsString> = None;
    let mut allow_env: Vec<OsString> = Vec::new();
    let mut set_env: Vec<OsString> = Vec::new();
    let mut no_parent_watch = false;
    let mut lease_dir: Option<PathBuf> = None;
    let mut cwd: Option<PathBuf> = None;
    let mut reap_stale_leases = false;
    let mut command: Vec<OsString> = Vec::new();

    let mut i = 0usize;
    if args.first().is_some_and(|a| a == "reap-stale-leases") {
        reap_stale_leases = true;
        i = 1;
    } else if args.first().is_some_and(|a| a == "run") {
        i = 1;
    }

    while i < args.len() {
        let tok = &args[i];
        if tok == "--" {
            command.extend_from_slice(&args[i + 1..]);
            break;
        }
        let bytes = tok.as_bytes();
        if !bytes.starts_with(b"-") || bytes == b"-" {
            command.extend_from_slice(&args[i..]);
            break;
        }

        let (flag_bytes, inline_val) = split_flag_bytes(tok);
        let flag_str = std::str::from_utf8(flag_bytes).map_err(|_| {
            CliError::usage(format!("unrecognized arguments: {}", tok.to_string_lossy()))
        })?;

        let take_val =
            |idx: &mut usize, inline: Option<&OsStr>, name: &str| -> Result<OsString, CliError> {
                if let Some(v) = inline {
                    Ok(v.to_os_string())
                } else if *idx + 1 < args.len() {
                    *idx += 1;
                    Ok(args[*idx].clone())
                } else {
                    Err(CliError::usage(format!(
                        "argument {name}: expected one argument"
                    )))
                }
            };
        let reject_val = |inline: Option<&OsStr>, name: &str| -> Result<(), CliError> {
            if inline.is_some() {
                Err(CliError::usage(format!("argument {name} takes no value")))
            } else {
                Ok(())
            }
        };

        match flag_str {
            "-h" | "--help" => {
                reject_val(inline_val, "--help")?;
                return Ok(Invocation::Help(EXEC_HELP_TEXT));
            }
            "--no-parent-watch" => {
                reject_val(inline_val, "--no-parent-watch")?;
                no_parent_watch = true;
            }
            "--reap-stale-leases" => {
                reject_val(inline_val, "--reap-stale-leases")?;
                reap_stale_leases = true;
            }
            "--idle-timeout" => {
                idle_timeout = parse_ascii_f64(
                    "--idle-timeout",
                    &take_val(&mut i, inline_val, "--idle-timeout")?,
                )?;
                idle_timeout_explicit = true;
            }
            "--wall-timeout" => {
                wall_timeout = parse_ascii_f64(
                    "--wall-timeout",
                    &take_val(&mut i, inline_val, "--wall-timeout")?,
                )?;
                wall_timeout_explicit = true;
            }
            "--kill-grace" => {
                kill_grace = parse_ascii_f64(
                    "--kill-grace",
                    &take_val(&mut i, inline_val, "--kill-grace")?,
                )?;
            }
            "--tail-lines" => {
                tail_lines = parse_ascii_uint(
                    "--tail-lines",
                    &take_val(&mut i, inline_val, "--tail-lines")?,
                )?;
            }
            "--receipt" => {
                return Err(CliError::usage(
                    "argument --receipt is not supported; use --receipt-fd N",
                ));
            }
            "--receipt-fd" => {
                receipt_fd = Some(parse_ascii_fd(
                    "--receipt-fd",
                    &take_val(&mut i, inline_val, "--receipt-fd")?,
                )?);
            }
            "--forensics" => match take_val(&mut i, inline_val, "--forensics")?.to_str() {
                Some("auto") => forensics_cli = Some(ForensicsMode::Auto),
                Some("off") => forensics_cli = Some(ForensicsMode::Off),
                _ => {
                    return Err(CliError::usage(
                        "argument --forensics: choose from 'auto', 'off'",
                    ));
                }
            },
            "--forensic-budget" => {
                forensic_budget_cli = Some(parse_ascii_f64(
                    "--forensic-budget",
                    &take_val(&mut i, inline_val, "--forensic-budget")?,
                )?);
            }
            "--forensic-dir" => {
                let v = take_val(&mut i, inline_val, "--forensic-dir")?;
                forensic_dir_cli = Some(validate_nonempty_path("--forensic-dir", v)?);
            }
            "--env-mode" => match take_val(&mut i, inline_val, "--env-mode")?.to_str() {
                Some("baseline") => env_mode = EnvMode::Baseline,
                Some("clean") => env_mode = EnvMode::Clean,
                _ => {
                    return Err(CliError::usage(
                        "argument --env-mode: choose from 'baseline', 'clean'",
                    ));
                }
            },
            "--clean-path" => clean_path = Some(take_val(&mut i, inline_val, "--clean-path")?),
            "--allow-env" => allow_env.push(take_val(&mut i, inline_val, "--allow-env")?),
            "--set-env" => set_env.push(take_val(&mut i, inline_val, "--set-env")?),
            "--lease-dir" => {
                lease_dir = Some(PathBuf::from(take_val(&mut i, inline_val, "--lease-dir")?))
            }
            "--cwd" => {
                cwd = Some(validate_nonempty_path(
                    "--cwd",
                    take_val(&mut i, inline_val, "--cwd")?,
                )?)
            }
            _ => {
                return Err(CliError::usage(format!(
                    "unrecognized arguments: {flag_str}"
                )));
            }
        }
        i += 1;
    }

    if clean_path.is_some() && env_mode != EnvMode::Clean {
        return Err(CliError::usage("--clean-path requires --env-mode clean."));
    }
    validate_representable_duration("--idle-timeout", idle_timeout, false)?;
    validate_representable_duration("--wall-timeout", wall_timeout, false)?;
    validate_representable_duration("--kill-grace", kill_grace, true)?;

    if reap_stale_leases {
        let ldir = lease_dir
            .filter(|p| !p.as_os_str().is_empty())
            .ok_or_else(|| CliError::usage("--reap-stale-leases requires --lease-dir."))?;
        if !command.is_empty() {
            return Err(CliError::usage(
                "--reap-stale-leases does not take a command.",
            ));
        }
        return Ok(Invocation::Reap {
            lease_dir: ldir,
            kill_grace,
        });
    }
    if command.is_empty() {
        return Err(CliError::usage(
            "A command is required (pass `-- <command> [args...]`).",
        ));
    }

    let expected_ppid = parse_expected_ppid_env()?;
    let forensics = match forensics_cli {
        Some(m) => m,
        None => match std::env::var("HEADLESS_FORENSICS").ok().as_deref() {
            None | Some("") | Some("auto") => ForensicsMode::Auto,
            Some("off") => ForensicsMode::Off,
            Some(_) => return Err(CliError::usage("HEADLESS_FORENSICS must be auto or off.")),
        },
    };
    let forensic_budget = match forensic_budget_cli {
        Some(v) => v,
        None => match std::env::var_os("HEADLESS_FORENSIC_BUDGET") {
            Some(ref raw) if !raw.is_empty() => parse_ascii_f64("HEADLESS_FORENSIC_BUDGET", raw)?,
            _ => DEFAULT_FORENSIC_BUDGET_S,
        },
    };
    if !forensic_budget.is_finite() || !(0.0..=5.0).contains(&forensic_budget) {
        return Err(CliError::usage(
            "The forensic budget must be finite and in 0..5 seconds.",
        ));
    }
    let forensic_dir = match forensic_dir_cli {
        Some(d) => Some(d),
        None => match std::env::var_os("HEADLESS_FORENSIC_DIR") {
            Some(v) if !v.is_empty() => Some(validate_nonempty_path("HEADLESS_FORENSIC_DIR", v)?),
            _ => None,
        },
    };

    Ok(Invocation::Run(Box::new(ExecConfig {
        idle_timeout,
        wall_timeout,
        idle_timeout_explicit,
        wall_timeout_explicit,
        kill_grace,
        tail_lines,
        receipt_fd,
        forensics,
        forensic_budget,
        forensic_dir,
        env_mode,
        clean_path,
        allow_env,
        set_env,
        no_parent_watch,
        expected_ppid,
        lease_dir,
        cwd,
        command,
    })))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::ffi::OsStringExt;

    #[test]
    fn preserves_non_utf8_set_env_bytes() {
        let raw_kv = OsString::from_vec(vec![b'B', b'I', b'N', b'=', 0xff, 0xfe, b'x']);
        let args = vec![
            OsString::from("--set-env"),
            raw_kv.clone(),
            OsString::from("--"),
            OsString::from("/usr/bin/true"),
        ];
        let Invocation::Run(cfg) = parse_exec_args(&args).expect("parse") else {
            panic!("expected Run");
        };
        assert_eq!(cfg.set_env, vec![raw_kv]);
        assert_eq!(cfg.kill_grace, 0.25);
    }

    #[test]
    fn rejects_unicode_decimal_digits_and_receipt_path_and_fixture_fd() {
        let args = vec![
            OsString::from("--idle-timeout"),
            OsString::from("１_０"),
            OsString::from("--"),
            OsString::from("/usr/bin/true"),
        ];
        assert_eq!(parse_exec_args(&args).unwrap_err().exit_code, 2);

        let path_args = vec![
            OsString::from("--receipt"),
            OsString::from("/tmp/out.json"),
            OsString::from("--"),
            OsString::from("/usr/bin/true"),
        ];
        assert_eq!(parse_exec_args(&path_args).unwrap_err().exit_code, 2);

        let fixture_args = vec![
            OsString::from("--fixture-fd"),
            OsString::from("3"),
            OsString::from("--"),
            OsString::from("/usr/bin/true"),
        ];
        let ferr = parse_exec_args(&fixture_args).unwrap_err();
        assert_eq!(ferr.exit_code, 2);
        assert_eq!(ferr.message, "unrecognized arguments: --fixture-fd");

        for bad_fd in ["0", "1", "2", "-1", "abc", ""] {
            let fd_args = vec![
                OsString::from("--receipt-fd"),
                OsString::from(bad_fd),
                OsString::from("--"),
                OsString::from("/usr/bin/true"),
            ];
            assert_eq!(
                parse_exec_args(&fd_args).unwrap_err().exit_code,
                2,
                "fd={bad_fd}"
            );
        }
    }

    #[test]
    fn supports_run_and_reap_subcommands_without_consuming_past_dashdash() {
        let r = vec![
            OsString::from("run"),
            OsString::from("--"),
            OsString::from("/usr/bin/true"),
            OsString::from("--fixture-fd"),
        ];
        let Invocation::Run(cfg) = parse_exec_args(&r).expect("run subcmd") else {
            panic!("expected Run");
        };
        assert_eq!(
            cfg.command,
            vec![
                OsString::from("/usr/bin/true"),
                OsString::from("--fixture-fd")
            ]
        );

        let a1 = vec![
            OsString::from("reap-stale-leases"),
            OsString::from("--lease-dir"),
            OsString::from("/tmp/l"),
        ];
        assert!(matches!(parse_exec_args(&a1), Ok(Invocation::Reap { .. })));

        let a2 = vec![
            OsString::from("--reap-stale-leases"),
            OsString::from("--lease-dir=/tmp/l"),
        ];
        assert!(matches!(parse_exec_args(&a2), Ok(Invocation::Reap { .. })));
    }

    #[test]
    fn validates_expected_ppid_and_unrepresentable_durations() {
        assert_eq!(parse_expected_ppid_raw(None).unwrap(), None);
        assert_eq!(
            parse_expected_ppid_raw(Some(OsStr::new("42"))).unwrap(),
            Some(42)
        );
        for bad in ["", "0", "-5", " 42", "abc", "999999999999999"] {
            assert_eq!(
                parse_expected_ppid_raw(Some(OsStr::new(bad)))
                    .unwrap_err()
                    .exit_code,
                2,
                "bad={bad}"
            );
        }

        for flag in ["--idle-timeout", "--wall-timeout", "--kill-grace"] {
            let args = vec![
                OsString::from(flag),
                OsString::from("1e100"),
                OsString::from("--"),
                OsString::from("/usr/bin/true"),
            ];
            assert_eq!(
                parse_exec_args(&args).unwrap_err().exit_code,
                2,
                "flag={flag}"
            );
        }
    }
}
