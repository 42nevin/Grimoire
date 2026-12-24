//! Zero-Tokio synchronous `headless-hook` fast path: shell lexer, allowlist,
//! `rtk rewrite` composition (with QA #3 CRLF/CR -> LF normalization), and JSON adapters.

use std::collections::BTreeMap;
use std::ffi::{CString, OsStr, OsString};
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, OwnedFd};
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

use crate::env_prep;
use crate::os;

pub const RTK_BUFFERED_IDLE_TIMEOUT: u64 = 900;
pub const RTK_BUFFERED_WALL_TIMEOUT: u64 = 900;
const RTK_REWRITE_TIMEOUT: Duration = Duration::from_millis(1500);
const RTK_POST_EXIT_EOF_CAP: Duration = Duration::from_millis(25);
const RTK_POLL_SLICE_MS: i32 = 2;
const RTK_REAP_CAP: Duration = Duration::from_millis(50);
const MAX_RTK_OUTPUT_BYTES: usize = 256 * 1024;

const OPT_OUT_VALS: &[&str] = &["1", "true", "yes"];
const HELP_VERSION_FLAGS: &[&str] = &["-h", "--help", "-V", "--version"];
const INTERACTIVE_FLAGS: &[&str] = &["watch", "--watch", "--interactive"];
const SKIP_WRAPPERS: &[&str] = &[
    "headless-run",
    "headless-exec",
    "headless_exec.py",
    "script",
    "nohup",
];
const CARGO_BATCH_SUBCMDS: &[&str] = &[
    "test", "nextest", "build", "check", "clippy", "run", "bench", "doc", "miri",
];
const NODE_PKG_MANAGERS: &[&str] = &["npm", "pnpm", "yarn", "bun"];
const NODE_RUN_SCRIPTS: &[&str] = &["test", "build", "check", "typecheck", "lint"];
const PYTHON_MODS: &[&str] = &["unittest", "pytest"];
const SWIFT_SUBCMDS: &[&str] = &["test", "build"];
const GO_SUBCMDS: &[&str] = &["test", "build", "vet"];
const BAZEL_SUBCMDS: &[&str] = &["test", "build"];
const XCODE_PROBE_FLAGS: &[&str] = &["-version", "-help", "-h", "-list", "-showsdks", "-usage"];

fn is_forbidden_unquoted(ch: char) -> bool {
    matches!(
        ch,
        ';' | '|' | '<' | '>' | '(' | ')' | '{' | '}' | '`' | '&' | '\n' | '\r'
    )
}

fn tokenize_simple_shell(segment: &str) -> Option<Vec<(usize, usize, String)>> {
    let bytes = segment.as_bytes();
    let n = bytes.len();
    let mut i = 0usize;
    let mut tokens = Vec::new();

    while i < n {
        while i < n && matches!(bytes[i], b' ' | b'\t') {
            i += 1;
        }
        if i >= n {
            break;
        }

        let tok_start = i;
        let mut buf = String::new();
        let mut in_single = false;
        let mut in_double = false;

        while i < n {
            let ch = segment[i..].chars().next()?;
            let clen = ch.len_utf8();
            if in_single {
                if ch == '\'' {
                    in_single = false;
                } else {
                    buf.push(ch);
                }
                i += clen;
            } else if in_double {
                if ch == '"' {
                    in_double = false;
                    i += clen;
                } else if ch == '\\' {
                    if i + 1 >= n {
                        return None;
                    }
                    let nxt = segment[i + 1..].chars().next()?;
                    let nlen = nxt.len_utf8();
                    if matches!(nxt, '"' | '\\' | '$' | '`' | '\n') {
                        if nxt != '\n' {
                            buf.push(nxt);
                        }
                    } else {
                        buf.push('\\');
                        buf.push(nxt);
                    }
                    i += 1 + nlen;
                } else if ch == '`' || (ch == '$' && i + 1 < n && bytes[i + 1] == b'(') {
                    return None;
                } else {
                    buf.push(ch);
                    i += clen;
                }
            } else {
                if ch == ' ' || ch == '\t' {
                    break;
                }
                if is_forbidden_unquoted(ch) {
                    return None;
                }
                if ch == '$' && i + 1 < n && bytes[i + 1] == b'(' {
                    return None;
                }
                if ch == '\'' {
                    in_single = true;
                    i += clen;
                } else if ch == '"' {
                    in_double = true;
                    i += clen;
                } else if ch == '\\' {
                    if i + 1 >= n {
                        return None;
                    }
                    let nxt = segment[i + 1..].chars().next()?;
                    buf.push(nxt);
                    i += 1 + nxt.len_utf8();
                } else {
                    buf.push(ch);
                    i += clen;
                }
            }
        }

        if in_single || in_double {
            return None;
        }
        tokens.push((tok_start, i, buf));
    }

    Some(tokens)
}

fn split_leading_cd(cmd: &str) -> Option<(Option<&str>, &str)> {
    let bytes = cmd.as_bytes();
    let n = bytes.len();
    let mut i = 0usize;
    let mut in_single = false;
    let mut in_double = false;
    let mut split_pos: Option<usize> = None;

    while i < n {
        let ch = cmd[i..].chars().next()?;
        let clen = ch.len_utf8();
        if in_single {
            if ch == '\'' {
                in_single = false;
            }
            i += clen;
        } else if in_double {
            if ch == '"' {
                in_double = false;
                i += clen;
            } else if ch == '\\' {
                if i + 1 >= n {
                    return None;
                }
                let nxt = cmd[i + 1..].chars().next()?;
                i += 1 + nxt.len_utf8();
            } else if ch == '`' || (ch == '$' && i + 1 < n && bytes[i + 1] == b'(') {
                return None;
            } else {
                i += clen;
            }
        } else {
            if matches!(
                ch,
                ';' | '|' | '<' | '>' | '(' | ')' | '{' | '}' | '`' | '\n' | '\r'
            ) {
                return None;
            }
            if ch == '$' && i + 1 < n && bytes[i + 1] == b'(' {
                return None;
            }
            if ch == '\'' {
                in_single = true;
                i += clen;
            } else if ch == '"' {
                in_double = true;
                i += clen;
            } else if ch == '\\' {
                if i + 1 >= n {
                    return None;
                }
                let nxt = cmd[i + 1..].chars().next()?;
                i += 1 + nxt.len_utf8();
            } else if ch == '&' {
                if i + 1 < n && bytes[i + 1] == b'&' {
                    if split_pos.is_some() {
                        return None;
                    }
                    split_pos = Some(i);
                    i += 2;
                } else {
                    return None;
                }
            } else {
                i += clen;
            }
        }
    }

    if in_single || in_double {
        return None;
    }
    let Some(pos) = split_pos else {
        return Some((None, cmd));
    };
    let cd_raw = cmd[..pos].trim();
    let rest_raw = cmd[pos + 2..].trim();
    let cd_tokens = tokenize_simple_shell(cd_raw)?;
    if cd_tokens.len() != 2 || cd_tokens[0].2 != "cd" {
        return None;
    }
    Some((Some(cd_raw), rest_raw))
}

fn basename(s: &str) -> &str {
    Path::new(s)
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or(s)
}

fn is_env_assignment(tok: &str) -> Option<(&str, &str)> {
    let (key, val) = tok.split_once('=')?;
    let mut chars = key.chars();
    let first = chars.next()?;
    if !(first.is_ascii_alphabetic() || first == '_') {
        return None;
    }
    if !chars.all(|c| c.is_ascii_alphanumeric() || c == '_') {
        return None;
    }
    Some((key, val))
}

fn is_allowed_non_rtk_argv(argv: &[&str]) -> bool {
    if argv.is_empty()
        || argv[1..]
            .iter()
            .any(|arg| HELP_VERSION_FLAGS.contains(arg) || INTERACTIVE_FLAGS.contains(arg))
    {
        return false;
    }
    let cmd0 = basename(argv[0]);
    if SKIP_WRAPPERS.contains(&cmd0) {
        return false;
    }
    if cmd0 == "cargo" {
        let subcmd = argv[1..]
            .iter()
            .copied()
            .find(|tok| !tok.starts_with('+') && !tok.starts_with('-'));
        return subcmd.is_some_and(|s| CARGO_BATCH_SUBCMDS.contains(&s));
    }
    if matches!(
        cmd0,
        "pytest" | "py.test" | "ctest" | "mvn" | "gradle" | "gradlew"
    ) {
        return true;
    }
    if cmd0 == "python" || cmd0.starts_with("python3") {
        return argv.len() >= 3 && argv[1] == "-m" && PYTHON_MODS.contains(&argv[2]);
    }
    if cmd0 == "uv" {
        return argv.len() >= 3 && argv[1] == "run" && is_allowed_non_rtk_argv(&argv[2..]);
    }
    if cmd0 == "swift" {
        return argv.len() >= 2 && SWIFT_SUBCMDS.contains(&argv[1]);
    }
    if cmd0 == "xcodebuild" {
        return !argv[1..].iter().any(|arg| XCODE_PROBE_FLAGS.contains(arg));
    }
    if NODE_PKG_MANAGERS.contains(&cmd0) {
        if argv.len() >= 2 && argv[1] == "test" {
            return true;
        }
        return argv.len() >= 3 && argv[1] == "run" && NODE_RUN_SCRIPTS.contains(&argv[2]);
    }
    if cmd0 == "go" {
        return argv.len() >= 2 && GO_SUBCMDS.contains(&argv[1]);
    }
    if cmd0 == "cmake" {
        return argv[1..].contains(&"--build");
    }
    if cmd0 == "bazel" {
        return argv.len() >= 2 && BAZEL_SUBCMDS.contains(&argv[1]);
    }
    false
}

fn is_allowed_batch_argv(argv: &[&str]) -> bool {
    if argv.is_empty() {
        return false;
    }
    let cmd0 = basename(argv[0]);
    if SKIP_WRAPPERS.contains(&cmd0) {
        return false;
    }
    if cmd0 == "rtk" {
        if argv.len() < 2 {
            return false;
        }
        if matches!(argv[1], "bypass" | "proxy") {
            return is_allowed_non_rtk_argv(&argv[2..]);
        }
        return is_allowed_non_rtk_argv(&argv[1..]);
    }
    is_allowed_non_rtk_argv(argv)
}

/// Normalize CRLF (`\r\n`) and lone CR (`\r`) to LF (`\n`) before outer trim.
pub fn normalize_rtk_output(raw: &[u8]) -> Option<String> {
    let text = std::str::from_utf8(raw).ok()?;
    let normalized = text.replace("\r\n", "\n").replace('\r', "\n");
    let trimmed = normalized.trim();
    (!trimmed.is_empty()).then(|| trimmed.to_owned())
}

fn rtk_poll_wait_ms(rem: Duration, observed: bool) -> Option<i32> {
    let ms = rem.as_millis().min(i32::MAX as u128) as i32;
    (ms > 0).then(|| {
        if observed {
            ms
        } else {
            ms.min(RTK_POLL_SLICE_MS)
        }
    })
}

fn run_rtk_rewrite(
    rtk_path: &Path,
    cmd: &str,
    env: &BTreeMap<OsString, OsString>,
    limits: (Duration, Duration),
    mut now_fn: impl FnMut() -> Instant,
) -> Option<String> {
    let (total_timeout, post_exit_eof_cap) = limits;
    let (r_fd, w_fd) = os::pipe_cloexec().ok()?;
    os::set_nonblocking_private(r_fd.as_raw_fd(), true).ok()?;

    let prog = CString::new(rtk_path.as_os_str().as_bytes()).ok()?;
    let argv = vec![
        CString::new("rtk").ok()?,
        CString::new("rewrite").ok()?,
        CString::new(cmd).ok()?,
    ];
    let envp: Vec<CString> = env
        .iter()
        .filter(|(k, _)| k.as_os_str() != OsStr::new("HEADLESS_EXPECTED_PPID"))
        .filter_map(|(k, v)| CString::new([k.as_bytes(), b"=", v.as_bytes()].concat()).ok())
        .collect();

    let pid = os::posix_spawn_helper(&prog, &argv, &envp, Some(w_fd.as_raw_fd())).ok()?;
    drop(w_fd);

    let mut anchor = os::ChildAnchor::new(pid, true);
    let mut r_fd = Some(r_fd);
    let hard_deadline = now_fn() + total_timeout;
    let mut active_deadline = hard_deadline;
    let mut observed: Option<os::WaitStatus> = None;
    let mut post_eof_polls = 0u32;
    let mut out = Vec::new();
    let mut chunk = [0u8; 4096];

    let abort = |anchor: &mut os::ChildAnchor, r_fd: &mut Option<OwnedFd>| -> Option<String> {
        drop(r_fd.take());
        let _ = anchor.terminate_and_reap_sync(Duration::ZERO, RTK_REAP_CAP);
        None
    };

    while r_fd.is_some() || observed.is_none() {
        if now_fn() > active_deadline {
            return abort(&mut anchor, &mut r_fd);
        }
        if let Some(fd) = r_fd.as_ref().map(AsRawFd::as_raw_fd) {
            loop {
                match os::read_raw(fd, &mut chunk) {
                    Ok(0) => {
                        drop(r_fd.take());
                        break;
                    }
                    Ok(n) => {
                        if out.len().saturating_add(n) > MAX_RTK_OUTPUT_BYTES
                            || now_fn() > active_deadline
                        {
                            return abort(&mut anchor, &mut r_fd);
                        }
                        out.extend_from_slice(&chunk[..n]);
                    }
                    Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                    Err(_) => return abort(&mut anchor, &mut r_fd),
                }
            }
        }

        if observed.is_none() {
            match anchor.observe() {
                Ok(Some(st)) => {
                    let rc = st.exit_code();
                    if rc != 0 && rc != 3 {
                        return abort(&mut anchor, &mut r_fd);
                    }
                    observed = Some(st);
                    if r_fd.is_some() {
                        active_deadline = hard_deadline.min(now_fn() + post_exit_eof_cap);
                        continue;
                    }
                }
                Ok(None) => {}
                Err(_) => return abort(&mut anchor, &mut r_fd),
            }
        }

        let now = now_fn();
        if now <= active_deadline && r_fd.is_none() && observed.is_some() {
            break;
        }
        if now >= active_deadline {
            return abort(&mut anchor, &mut r_fd);
        }

        let rem = active_deadline.saturating_duration_since(now);
        if let Some(fd) = r_fd.as_ref().map(AsRawFd::as_raw_fd) {
            if let Some(wait_ms) = rtk_poll_wait_ms(rem, observed.is_some()) {
                let _ = os::poll_readable(fd, wait_ms);
            } else {
                std::thread::sleep(rem.min(Duration::from_micros(200)));
            }
        } else {
            let backoff = Duration::from_micros(250_u64 << post_eof_polls.min(3));
            post_eof_polls = post_eof_polls.saturating_add(1);
            std::thread::sleep(rem.min(backoff));
        }
    }

    if anchor.consume().ok().flatten().is_none() && !anchor.is_consumed() {
        return abort(&mut anchor, &mut r_fd);
    }
    normalize_rtk_output(&out)
}

pub fn rewrite_command_with<F>(
    raw_cmd: &str,
    headless_present: bool,
    rtk_present: bool,
    disabled_env: bool,
    mut rtk_fn: F,
) -> Option<String>
where
    F: FnMut(&str) -> Option<String>,
{
    let stripped = raw_cmd.trim();
    if stripped.is_empty() || disabled_env || !headless_present {
        return None;
    }
    let (cd_prefix, rest_cmd) = split_leading_cd(stripped)?;
    let tokens = tokenize_simple_shell(rest_cmd)?;
    if tokens.is_empty() {
        return None;
    }

    let mut idx = 0usize;
    while idx < tokens.len() {
        let Some((key, val)) = is_env_assignment(&tokens[idx].2) else {
            break;
        };
        if key == "HEADLESS_DISABLED" && OPT_OUT_VALS.contains(&val.to_ascii_lowercase().as_str()) {
            return None;
        }
        idx += 1;
    }
    if idx >= tokens.len() {
        return None;
    }

    let env_prefix = rest_cmd[..tokens[idx].0].trim();
    let tail_cmd = rest_cmd[tokens[idx].0..].trim();
    let argv: Vec<&str> = tokens[idx..].iter().map(|t| t.2.as_str()).collect();
    if !is_allowed_batch_argv(&argv) {
        return None;
    }

    let cmd0 = basename(argv[0]);
    let (effective_tail, is_buffered_rtk) = if cmd0 == "rtk" {
        let buffered = !(argv.len() >= 2 && matches!(argv[1], "bypass" | "proxy"));
        (tail_cmd.to_owned(), buffered)
    } else if rtk_present {
        if let Some(rewritten) = rtk_fn(tail_cmd) {
            let buffered = tokenize_simple_shell(&rewritten).is_some_and(|rtoks| {
                let r0 = rtoks.first().map(|t| basename(&t.2)).unwrap_or("");
                let r1 = rtoks.get(1).map(|t| t.2.as_str()).unwrap_or("");
                r0 == "rtk" && !matches!(r1, "bypass" | "proxy")
            });
            (rewritten, buffered)
        } else {
            (tail_cmd.to_owned(), false)
        }
    } else {
        (tail_cmd.to_owned(), false)
    };

    let mut wrapped = if is_buffered_rtk {
        format!(
            "headless-run --idle-timeout {RTK_BUFFERED_IDLE_TIMEOUT} --wall-timeout {RTK_BUFFERED_WALL_TIMEOUT} -- {effective_tail}"
        )
    } else {
        format!("headless-run -- {effective_tail}")
    };
    if !env_prefix.is_empty() {
        wrapped = format!("{env_prefix} {wrapped}");
    }
    if let Some(cd) = cd_prefix {
        wrapped = format!("{cd} && {wrapped}");
    }
    Some(wrapped)
}

pub fn rewrite_command(raw_cmd: &str) -> Option<String> {
    let env = env_prep::current_env_map();
    let disabled_env = env
        .get(OsStr::new("HEADLESS_DISABLED"))
        .and_then(|v| v.to_str())
        .is_some_and(|s| OPT_OUT_VALS.contains(&s.to_ascii_lowercase().as_str()));
    let find = |bin: &str| env_prep::resolve_executable(OsStr::new(bin), &env).ok();
    if disabled_env || find("headless-run").is_none() {
        return None;
    }
    let rtk_path = find("rtk");
    let limits = (RTK_REWRITE_TIMEOUT, RTK_POST_EXIT_EOF_CAP);
    rewrite_command_with(raw_cmd, true, rtk_path.is_some(), false, |tail| {
        run_rtk_rewrite(rtk_path.as_deref()?, tail, &env, limits, Instant::now)
    })
}

fn handle_antigravity_value(payload: &Value) -> String {
    let cmd = if payload.pointer("/toolCall/name").and_then(Value::as_str) == Some("run_command") {
        payload.pointer("/toolCall/args/CommandLine")
    } else {
        payload.pointer("/toolCall/run_command/args/CommandLine")
    }
    .and_then(Value::as_str);
    let Some(cmd) = cmd else {
        return String::new();
    };
    if let Some(rewritten) = rewrite_command(cmd)
        && rewritten != cmd
    {
        return json!({
            "decision": "allow",
            "reason": "Wrapped batch command in headless-run.",
            "overwrite": {"CommandLine": rewritten},
        })
        .to_string();
    }
    String::new()
}

pub fn handle_antigravity(stdin_text: &str) -> String {
    serde_json::from_str::<Value>(stdin_text)
        .map(|v| handle_antigravity_value(&v))
        .unwrap_or_default()
}

fn handle_codex_value(payload: &Value) -> String {
    let cmd = if let Some(name) = payload.get("tool_name").and_then(Value::as_str) {
        matches!(name, "Bash" | "Execute")
            .then(|| {
                payload
                    .pointer("/tool_input/command")
                    .and_then(Value::as_str)
            })
            .flatten()
    } else if let Some(name) = payload.pointer("/toolCall/name").and_then(Value::as_str) {
        matches!(name, "Bash" | "Execute")
            .then(|| {
                payload
                    .pointer("/toolCall/args/command")
                    .and_then(Value::as_str)
            })
            .flatten()
    } else {
        None
    };
    let Some(cmd) = cmd else {
        return String::new();
    };
    if let Some(rewritten) = rewrite_command(cmd)
        && rewritten != cmd
    {
        return json!({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": "Wrapped batch command in headless-run",
                "updatedInput": {"command": rewritten},
            }
        })
        .to_string();
    }
    String::new()
}

pub fn handle_codex(stdin_text: &str) -> String {
    serde_json::from_str::<Value>(stdin_text)
        .map(|v| handle_codex_value(&v))
        .unwrap_or_default()
}

pub fn handle_auto(stdin_text: &str) -> String {
    let trimmed = stdin_text.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    if let Ok(payload) = serde_json::from_str::<Value>(trimmed) {
        let Some(obj) = payload.as_object() else {
            return String::new();
        };
        if let Some(tc) = obj.get("toolCall").and_then(Value::as_object) {
            if matches!(
                tc.get("name").and_then(Value::as_str),
                Some("Bash" | "Execute")
            ) {
                return handle_codex_value(&payload);
            }
            return handle_antigravity_value(&payload);
        }
        if obj.contains_key("tool_name") {
            return handle_codex_value(&payload);
        }
        return String::new();
    }
    // Malformed JSON (starts with '{' or '[') fails open with empty stdout (rc = 0).
    if trimmed.starts_with('{') || trimmed.starts_with('[') {
        return String::new();
    }
    // Plain command text in `auto` mode.
    rewrite_command(trimmed).unwrap_or_default()
}

/// Zero-Tokio synchronous entrypoint for `headless-hook`.
pub fn run_sync(args: &[OsString]) -> i32 {
    run_sync_with_seal(args, os::seal_entry_fds().is_ok())
}

fn run_sync_with_seal(args: &[OsString], fds_sealed: bool) -> i32 {
    let mut mode: Option<String> = None;
    let mut inline_cmd: Option<String> = None;
    let mut i = 0usize;

    while i < args.len() {
        let s = args[i].to_string_lossy();
        if s == "-h" || s == "--help" {
            let _ = writeln!(
                io::stdout(),
                "usage: headless-hook {{rewrite,antigravity,codex,auto}} [--cmd CMD]"
            );
            return 0;
        } else if let Some(val) = s.strip_prefix("--cmd=") {
            inline_cmd = Some(val.to_owned());
        } else if s == "--cmd" {
            if i + 1 >= args.len() {
                let _ = writeln!(io::stderr(), "headless-hook: --cmd requires an argument");
                return 2;
            }
            i += 1;
            inline_cmd = Some(args[i].to_string_lossy().into_owned());
        } else if !s.starts_with('-') && mode.is_none() {
            mode = Some(s.into_owned());
        } else {
            let _ = writeln!(io::stderr(), "headless-hook: unrecognized argument: {s}");
            return 2;
        }
        i += 1;
    }

    let Some(mode) = mode else {
        let _ = writeln!(
            io::stderr(),
            "headless-hook: mode required (rewrite|antigravity|codex|auto)"
        );
        return 2;
    };

    if !matches!(mode.as_str(), "rewrite" | "antigravity" | "codex" | "auto") {
        let _ = writeln!(io::stderr(), "headless-hook: invalid mode {mode:?}");
        return 2;
    }

    // On Linux, unsupported or denied entry `SYS_close_range` fails open without spawning `rtk`.
    if !fds_sealed {
        return i32::from(mode == "rewrite");
    }

    let input = match inline_cmd {
        Some(c) => c,
        None => {
            let mut buf = String::new();
            let _ = io::stdin().read_to_string(&mut buf);
            buf
        }
    };

    if mode == "rewrite" {
        if let Some(rewritten) = rewrite_command(&input)
            && rewritten != input.trim()
        {
            let _ = writeln!(io::stdout(), "{rewritten}");
            return 0;
        }
        return 1;
    }

    let out = match mode.as_str() {
        "antigravity" => handle_antigravity(&input),
        "codex" => handle_codex(&input),
        "auto" => handle_auto(&input),
        _ => String::new(),
    };
    if !out.is_empty() {
        let _ = io::stdout().write_all(out.as_bytes());
    }
    0
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::path::PathBuf;

    fn make_temp_dir(tag: &str) -> PathBuf {
        let base = std::env::temp_dir();
        let dir = base.join(format!(
            "hx_hook_test_{tag}_{}_{}",
            os::getpid(),
            os::random_hex(6)
        ));
        fs::create_dir_all(&dir).expect("mkdir temp");
        dir
    }

    fn write_exec_script(dir: &Path, name: &str, body: &str) -> PathBuf {
        let p = dir.join(name);
        fs::write(&p, body).expect("write script");
        fs::set_permissions(&p, fs::Permissions::from_mode(0o755)).expect("chmod script");
        p
    }

    fn pid_is_dead(pid: i32) -> bool {
        os::kill_child(pid, 0).err().and_then(|e| e.raw_os_error()) == Some(libc::ESRCH)
    }

    fn run_rtk_default(
        rtk_path: &Path,
        cmd: &str,
        env: &BTreeMap<OsString, OsString>,
    ) -> Option<String> {
        run_rtk_rewrite(
            rtk_path,
            cmd,
            env,
            (RTK_REWRITE_TIMEOUT, RTK_POST_EXIT_EOF_CAP),
            Instant::now,
        )
    }

    #[test]
    fn normalizes_crlf_and_cr_in_rtk_output_qa3() {
        let out = normalize_rtk_output(b"rtk cargo test 'a\r\nb\rc'\r\n").unwrap();
        assert_eq!(out, "rtk cargo test 'a\nb\nc'");
        assert!(!out.contains('\r'));
        assert!(normalize_rtk_output(b"  \r\n \r \n").is_none());
        assert!(normalize_rtk_output(&[0xff, 0xfe]).is_none());
    }

    #[test]
    fn rewrites_cargo_with_rtk_900_900_and_skips_ls() {
        let rw = rewrite_command_with("cargo test -p foo", true, true, false, |_| {
            Some("rtk cargo test -p foo".to_owned())
        });
        assert_eq!(
            rw.as_deref(),
            Some("headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo")
        );
        // Preserves leading cd and env prefix outside headless-run.
        let cd_env = rewrite_command_with(
            "cd /work/repo && CARGO_NET_OFFLINE=true cargo test -- --nocapture",
            true,
            true,
            false,
            |_| Some("rtk cargo test -- --nocapture".to_owned()),
        );
        assert_eq!(
            cd_env.as_deref(),
            Some(
                "cd /work/repo && CARGO_NET_OFFLINE=true headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -- --nocapture"
            )
        );
        // Streaming / rtk bypass / rtk proxy use default headless-run without 900/900.
        assert_eq!(
            rewrite_command_with("rtk bypass cargo test -p foo", true, true, false, |_| {
                panic!("rtk must not be called for existing rtk prefix")
            })
            .as_deref(),
            Some("headless-run -- rtk bypass cargo test -p foo")
        );
        assert_eq!(
            rewrite_command_with("rtk proxy cargo test -p foo", true, true, false, |_| None)
                .as_deref(),
            Some("headless-run -- rtk proxy cargo test -p foo")
        );
        // Pass-through negatives: non-batch, help, disabled, already-wrapped, unsafe-compound.
        for passthrough in [
            "ls -la",
            "git status",
            "cargo test --help",
            "pytest --version",
            "HEADLESS_DISABLED=1 cargo test",
            "headless-run cargo test",
            "headless-exec -- cargo test",
            "cargo test | tee out.log",
            "cargo test && echo done",
            "cargo test > out.log",
            "cargo test $(echo p)",
            "cargo test `echo p`",
            "cargo test\necho done",
            "cd a && cd b && cargo test",
        ] {
            assert!(
                rewrite_command_with(passthrough, true, true, false, |_| Some(
                    "rtk cargo test".to_owned()
                ))
                .is_none(),
                "expected pass-through for {passthrough:?}"
            );
        }
        assert!(rewrite_command_with("cargo test", true, true, true, |_| None).is_none());
        assert!(rewrite_command_with("cargo test", false, true, false, |_| None).is_none());
    }

    #[test]
    fn auto_fails_open_on_malformed_json() {
        assert_eq!(handle_auto("{not-valid-json"), "");
        assert_eq!(handle_auto("[1, 2"), "");
        assert_eq!(handle_codex("{malformed"), "");
    }

    #[test]
    fn qa_11_antigravity_passthrough_and_unknown_emit_empty() {
        assert_eq!(
            handle_antigravity(r#"{"toolCall":{"run_command":{"args":{"CommandLine":"ls -la"}}}}"#),
            ""
        );
        assert_eq!(
            handle_antigravity(
                r#"{"toolCall":{"name":"run_command","args":{"CommandLine":"ls -la"}}}"#
            ),
            ""
        );
        assert_eq!(
            handle_antigravity(r#"{"toolCall":{"name":"other_tool","args":{}}}"#),
            ""
        );
        assert_eq!(handle_antigravity("{malformed"), "");
    }

    #[test]
    fn unsealed_entry_fds_fail_open_without_spawning() {
        assert_eq!(
            run_sync_with_seal(
                &[
                    OsString::from("rewrite"),
                    OsString::from("--cmd=cargo test")
                ],
                false
            ),
            1
        );
        for mode in ["auto", "antigravity", "codex"] {
            assert_eq!(
                run_sync_with_seal(
                    &[OsString::from(mode), OsString::from("--cmd=cargo test")],
                    false
                ),
                0
            );
        }
        assert_eq!(run_sync_with_seal(&[OsString::from("--help")], false), 0);
        assert_eq!(run_sync_with_seal(&[OsString::from("bogus")], false), 2);
    }

    #[test]
    fn rtk_accepts_complete_exit_0_and_3_strips_expected_ppid_and_rejects_rc1() {
        let dir = make_temp_dir("complete");
        let ppid_log = dir.join("ppid.txt");
        let script = write_exec_script(
            &dir,
            "rtk",
            &format!(
                "#!/bin/sh\n\
                 printf '%s' \"${{HEADLESS_EXPECTED_PPID:-STRIPPED}}\" > '{}'\n\
                 case \"$2\" in\n\
                   *exit3*) printf 'rtk %s\\r\\n' \"$2\"; exit 3 ;;\n\
                   *fail1*) printf 'rtk %s\\n' \"$2\"; exit 1 ;;\n\
                   *) printf 'rtk %s\\r\\n' \"$2\"; exit 0 ;;\n\
                 esac\n",
                ppid_log.display()
            ),
        );
        let mut env = env_prep::current_env_map();
        env.insert(
            OsString::from("HEADLESS_EXPECTED_PPID"),
            OsString::from("99999"),
        );

        let r0 = run_rtk_default(&script, "cargo test -p ok0", &env);
        assert_eq!(r0.as_deref(), Some("rtk cargo test -p ok0"));
        assert_eq!(fs::read_to_string(&ppid_log).unwrap(), "STRIPPED");

        let r3 = run_rtk_default(&script, "cargo test -p exit3", &env);
        assert_eq!(r3.as_deref(), Some("rtk cargo test -p exit3"));

        let r1 = run_rtk_default(&script, "cargo test -p fail1", &env);
        assert!(r1.is_none(), "non-0/3 exit must fail open");

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn rtk_held_eof_by_descendant_cuts_off_at_25ms_kills_pgid_and_fails_open() {
        let dir = make_temp_dir("held_eof");
        let desc_pid_file = dir.join("desc.pid");
        let script = write_exec_script(
            &dir,
            "rtk_held",
            &format!(
                "#!/bin/sh\n\
                 case \"$2\" in\n\
                   warmup) printf 'rtk warmup\\n'; exit 0 ;;\n\
                   held0) rc=0 ;;\n\
                   held3) rc=3 ;;\n\
                   *) exit 1 ;;\n\
                 esac\n\
                 /bin/sleep 2 &\n\
                 printf '%s' \"$!\" > '{}'\n\
                 printf 'rtk %s\\n' \"$2\"\n\
                 exit \"$rc\"\n",
                desc_pid_file.display()
            ),
        );
        let env = env_prep::current_env_map();
        // Warm script once so macOS first-exec policy scan does not skew wall-clock bounds.
        assert_eq!(
            run_rtk_default(&script, "warmup", &env).as_deref(),
            Some("rtk warmup")
        );

        for (arg, rc) in [("held0", 0), ("held3", 3)] {
            let _ = fs::remove_file(&desc_pid_file);
            let started = Instant::now();
            let res = run_rtk_default(&script, arg, &env);
            let elapsed = started.elapsed();

            assert!(
                res.is_none(),
                "held EOF after rc={rc} must NEVER emit partial prefix"
            );
            assert!(
                elapsed < Duration::from_millis(100),
                "held EOF after rc={rc} must fail open < 100 ms, took {elapsed:?}"
            );
            assert!(
                elapsed >= Duration::from_millis(20),
                "held EOF cutoff should honor 25 ms post-exit grace, took {elapsed:?}"
            );
            let dpid: i32 = fs::read_to_string(&desc_pid_file)
                .expect("desc pid")
                .trim()
                .parse()
                .expect("parse pid");
            assert!(
                pid_is_dead(dpid),
                "2 s descendant {dpid} must be killed and absent after held-EOF cutoff"
            );
        }
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn rtk_eof_within_25ms_succeeds_and_original_deadline_caps_post_exit_grace() {
        let dir = make_temp_dir("cap_bounds");
        let cap_pid_file = dir.join("cap_desc.pid");
        let script = write_exec_script(
            &dir,
            "rtk_cap",
            &format!(
                "#!/bin/sh\n\
                 case \"$2\" in\n\
                   warmup) printf 'rtk warmup\\n'; exit 0 ;;\n\
                   fast_eof)\n\
                     ( /bin/sleep 0.005 ) &\n\
                     printf 'rtk %s\\n' \"$2\"\n\
                     exit 0 ;;\n\
                   cap_min)\n\
                     /bin/sleep 0.04\n\
                     /bin/sleep 2 &\n\
                     printf '%s' \"$!\" > '{}'\n\
                     printf 'rtk %s\\n' \"$2\"\n\
                     exit 0 ;;\n\
                 esac\n",
                cap_pid_file.display()
            ),
        );
        let env = env_prep::current_env_map();
        assert_eq!(
            run_rtk_default(&script, "warmup", &env).as_deref(),
            Some("rtk warmup")
        );

        // Positive control: descendant closes stdout quickly (< post-exit cap) -> accepted.
        let fast_res = run_rtk_rewrite(
            &script,
            "fast_eof",
            &env,
            (RTK_REWRITE_TIMEOUT, Duration::from_millis(80)),
            Instant::now,
        );
        assert_eq!(fast_res.as_deref(), Some("rtk fast_eof"));

        // Min-cap control: original 90 ms deadline caps a 400 ms post-exit EOF grace.
        let t0 = Instant::now();
        let cap_res = run_rtk_rewrite(
            &script,
            "cap_min",
            &env,
            (Duration::from_millis(90), Duration::from_millis(400)),
            Instant::now,
        );
        let elapsed = t0.elapsed();
        assert!(cap_res.is_none());
        assert!(
            elapsed < Duration::from_millis(220),
            "original 90 ms deadline must cap 400 ms post-exit grace, took {elapsed:?}"
        );
        let dpid: i32 = fs::read_to_string(&cap_pid_file)
            .expect("cap_min must spawn descendant before original deadline")
            .trim()
            .parse()
            .expect("parse cap pid");
        assert!(pid_is_dead(dpid), "descendant {dpid} must be killed");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn rtk_output_overflow_kills_group_and_fails_open() {
        let dir = make_temp_dir("overflow");
        let ovf_script = write_exec_script(
            &dir,
            "rtk_ovf",
            "#!/bin/sh\n\
             dd if=/dev/zero bs=4096 count=80 2>/dev/null | tr '\\0' 'A'\n\
             /bin/sleep 2\n",
        );
        let env = env_prep::current_env_map();
        let t0 = Instant::now();
        let res = run_rtk_default(&ovf_script, "cargo test -p ovf", &env);
        let elapsed = t0.elapsed();
        assert!(res.is_none(), "overflow > 256 KiB must fail open");
        assert!(
            elapsed < Duration::from_millis(500),
            "overflow must kill and reap immediately, took {elapsed:?}"
        );
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn rtk_poll_wait_never_rounds_sub_ms_up_to_1ms() {
        assert_eq!(rtk_poll_wait_ms(Duration::ZERO, true), None);
        assert_eq!(rtk_poll_wait_ms(Duration::from_micros(1), true), None);
        assert_eq!(rtk_poll_wait_ms(Duration::from_micros(600), true), None);
        assert_eq!(rtk_poll_wait_ms(Duration::from_micros(999), false), None);
        assert_eq!(rtk_poll_wait_ms(Duration::from_millis(1), true), Some(1));
        assert_eq!(
            rtk_poll_wait_ms(Duration::from_millis(25), false),
            Some(RTK_POLL_SLICE_MS)
        );
        assert_eq!(rtk_poll_wait_ms(Duration::from_millis(25), true), Some(25));
    }

    #[test]
    fn rtk_controlled_clock_rejects_late_eof_and_accepts_just_in_time_eof() {
        let dir = make_temp_dir("ctrl_clock");
        let trigger = dir.join("release.go");
        let rtk_pid_file = dir.join("rtk.pid");
        let desc_pid_file = dir.join("desc.pid");
        let script = write_exec_script(
            &dir,
            "rtk_ctrl",
            &format!(
                "#!/bin/sh\n\
                 ( while [ ! -f '{}' ]; do /bin/sleep 0.002; done ) &\n\
                 printf '%s' \"$!\" > '{}'\n\
                 printf '%s' \"$$\" > '{}'\n\
                 printf 'rtk %s\\n' \"$2\"\n\
                 /bin/sleep 0.015\n\
                 exit 0\n",
                trigger.display(),
                desc_pid_file.display(),
                rtk_pid_file.display()
            ),
        );
        let env = env_prep::current_env_map();
        let base = Instant::now();

        let rtk_is_zombie = |pid_file: &Path| -> bool {
            fs::read_to_string(pid_file)
                .ok()
                .and_then(|s| s.trim().parse::<i32>().ok())
                .and_then(|p| os::waitid_nowait(p).ok().flatten())
                .is_some()
        };
        let wait_desc_dead = |pid_file: &Path| {
            let dl = Instant::now() + Duration::from_secs(2);
            while Instant::now() < dl {
                if let Ok(raw) = fs::read_to_string(pid_file)
                    && let Ok(dpid) = raw.trim().parse::<i32>()
                    && pid_is_dead(dpid)
                {
                    return;
                }
                std::thread::sleep(Duration::from_millis(2));
            }
            panic!("descendant did not exit after release trigger");
        };

        // 1. Just-in-time EOF arriving within/at active_deadline (25 ms) succeeds.
        for f in [&trigger, &rtk_pid_file, &desc_pid_file] {
            let _ = fs::remove_file(f);
        }
        let mut z_calls = 0usize;
        let jit = run_rtk_rewrite(
            &script,
            "cargo test -p jit",
            &env,
            (RTK_REWRITE_TIMEOUT, RTK_POST_EXIT_EOF_CAP),
            || {
                if !rtk_is_zombie(&rtk_pid_file) {
                    return base;
                }
                z_calls += 1;
                if z_calls <= 2 {
                    return base;
                }
                if z_calls == 3 {
                    let _ = fs::write(&trigger, b"go");
                    wait_desc_dead(&desc_pid_file);
                    return base + Duration::from_millis(24);
                }
                base + RTK_POST_EXIT_EOF_CAP
            },
        );
        assert_eq!(
            jit.as_deref(),
            Some("rtk cargo test -p jit"),
            "EOF arriving within/at 25 ms cap must succeed"
        );

        // 2. Late EOF arriving past active_deadline (25 ms + 1 us) on the final wake fails open
        //    with zero prefix, even though real EOF is ready in the pipe.
        for f in [&trigger, &rtk_pid_file, &desc_pid_file] {
            let _ = fs::remove_file(f);
        }
        let mut late_calls = 0usize;
        let late = run_rtk_rewrite(
            &script,
            "cargo test -p late_eof",
            &env,
            (RTK_REWRITE_TIMEOUT, RTK_POST_EXIT_EOF_CAP),
            || {
                if !rtk_is_zombie(&rtk_pid_file) {
                    return base;
                }
                late_calls += 1;
                if late_calls <= 2 {
                    return base;
                }
                if late_calls == 3 {
                    let _ = fs::write(&trigger, b"go");
                    wait_desc_dead(&desc_pid_file);
                    return base + Duration::from_millis(24);
                }
                base + RTK_POST_EXIT_EOF_CAP + Duration::from_micros(1)
            },
        );
        assert!(
            late.is_none(),
            "late EOF past 25 ms cap on final wake must fail open with zero prefix"
        );

        // 3. Expired deadline while descendant still holds stdout kills & reaps via ChildAnchor.
        for f in [&trigger, &rtk_pid_file, &desc_pid_file] {
            let _ = fs::remove_file(f);
        }
        let mut held_calls = 0usize;
        let held = run_rtk_rewrite(
            &script,
            "cargo test -p late_held",
            &env,
            (RTK_REWRITE_TIMEOUT, RTK_POST_EXIT_EOF_CAP),
            || {
                if !rtk_is_zombie(&rtk_pid_file) {
                    return base;
                }
                held_calls += 1;
                if held_calls <= 2 {
                    base
                } else {
                    base + RTK_POST_EXIT_EOF_CAP + Duration::from_micros(1)
                }
            },
        );
        assert!(held.is_none(), "expired deadline must fail open");
        let dpid: i32 = fs::read_to_string(&desc_pid_file)
            .expect("desc pid")
            .trim()
            .parse()
            .expect("parse pid");
        assert!(
            pid_is_dead(dpid),
            "descendant {dpid} must be killed & reaped via ChildAnchor on deadline expiry"
        );
        let _ = fs::remove_dir_all(&dir);
    }
}
