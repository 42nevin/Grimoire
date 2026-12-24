//! Environment preparation (`baseline` / `clean`), 0700 isolated HOME RAII guard,
//! byte-exact `--set-env`, and POSIX `126`/`127` executable preflight resolution.

use std::collections::{BTreeMap, HashSet};
use std::ffi::{CString, OsStr, OsString};
use std::io;
use std::os::fd::AsRawFd;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::path::{Path, PathBuf};

use crate::cli::EnvMode;
use crate::os;

pub const CLEAN_DEFAULT_PATH: &str = "/usr/bin:/bin:/usr/sbin:/sbin";

/// Canonical 11-entry non-interactive baseline table (R3 §5.1 / G1).
pub const BASELINE_ENV_DEFAULTS: [(&str, &str); 11] = [
    ("CI", "1"),
    ("NONINTERACTIVE", "1"),
    ("TERM", "dumb"),
    ("GIT_TERMINAL_PROMPT", "0"),
    ("GIT_PAGER", "cat"),
    ("PAGER", "cat"),
    ("DEBIAN_FRONTEND", "noninteractive"),
    ("PIP_NO_INPUT", "1"),
    ("NPM_CONFIG_YES", "true"),
    ("CARGO_TERM_COLOR", "never"),
    ("NO_COLOR", "1"),
];

pub const NON_INTERACTIVE_BASELINE_EXTRAS: &[(&str, &str)] = &[
    ("GCM_INTERACTIVE", "never"),
    ("MANPAGER", "cat"),
    ("LESS", "-FRX"),
    ("HOMEBREW_NO_AUTO_UPDATE", "1"),
    ("SSH_ASKPASS_REQUIRE", "never"),
    ("EDITOR", "true"),
];

pub const CLEAN_DEFAULT_ALLOWLIST: &[&str] = &["TMPDIR", "LANG", "LC_ALL", "TZ", "USER", "LOGNAME"];

/// Verified identity of a private `0700` clean-mode `HOME` directory created by this wrapper.
#[derive(Debug, Clone)]
pub struct OwnedCleanHome {
    pub path: PathBuf,
    pub dev: u64,
    pub ino: u64,
}

impl OwnedCleanHome {
    pub fn remove_verified(&self) -> io::Result<()> {
        os::remove_owned_dir_by_identity(&self.path, self.dev, self.ino)
    }
}

/// Owns a private `0700` clean-mode `HOME` directory verified by `(dev, ino)`.
/// Supports explicit `cleanup_now()` before `libc::_exit()` as well as RAII `Drop`.
#[derive(Debug, Default)]
pub struct CleanHomeGuard {
    owned: Option<OwnedCleanHome>,
}

impl CleanHomeGuard {
    pub fn create(base_env: &BTreeMap<OsString, OsString>) -> io::Result<Self> {
        let base = base_env
            .get(OsStr::new("TMPDIR"))
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/tmp"));
        for _ in 0..32 {
            let candidate = base.join(format!(
                "headless-home-{}-{}",
                os::getpid(),
                os::random_hex(6)
            ));
            match os::mkdir_mode(&candidate, 0o700) {
                Ok(()) => {
                    let fd = os::open_dir_nofollow(&candidate)?;
                    os::fchmod_fd(fd.as_raw_fd(), 0o700)?;
                    drop(fd);
                    let priv_fd = os::open_private_dir_nofollow(&candidate)?;
                    let st = os::fstat(priv_fd.as_raw_fd())?;
                    return Ok(Self {
                        owned: Some(OwnedCleanHome {
                            path: candidate,
                            dev: st.dev,
                            ino: st.ino,
                        }),
                    });
                }
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(e),
            }
        }
        Err(io::Error::other(
            "failed to create unique clean HOME directory",
        ))
    }

    pub fn path(&self) -> Option<&Path> {
        self.owned.as_ref().map(|h| h.path.as_path())
    }

    pub fn take_owned(&mut self) -> Option<OwnedCleanHome> {
        self.owned.take()
    }

    /// Disarm automatic deletion and return the retained path when child stop is unconfirmed.
    pub fn retain(&mut self) -> Option<PathBuf> {
        self.owned.take().map(|h| h.path)
    }

    #[cfg(test)]
    pub fn from_path_for_test(path: PathBuf) -> Self {
        let (dev, ino) = os::open_dir_nofollow(&path)
            .and_then(|fd| os::fstat(fd.as_raw_fd()))
            .map(|st| (st.dev, st.ino))
            .unwrap_or((0, 0));
        Self {
            owned: Some(OwnedCleanHome { path, dev, ino }),
        }
    }

    pub fn cleanup_now(&mut self) {
        if let Some(h) = self.owned.take() {
            let _ = h.remove_verified();
        }
    }
}

impl Drop for CleanHomeGuard {
    fn drop(&mut self) {
        self.cleanup_now();
    }
}

pub fn current_env_map() -> BTreeMap<OsString, OsString> {
    std::env::vars_os().collect()
}

pub fn build_env(
    base_env: &BTreeMap<OsString, OsString>,
    env_mode: EnvMode,
    allow_env: &[OsString],
    set_env: &[OsString],
    clean_path: Option<&OsStr>,
    isolated_home: Option<&Path>,
) -> Result<BTreeMap<OsString, OsString>, String> {
    let mut env: BTreeMap<OsString, OsString> = match env_mode {
        EnvMode::Clean => {
            let allow_set: HashSet<&[u8]> = allow_env.iter().map(|s| s.as_bytes()).collect();
            let mut filtered = BTreeMap::new();
            for (k, v) in base_env {
                let kb = k.as_bytes();
                if CLEAN_DEFAULT_ALLOWLIST
                    .iter()
                    .any(|allowed| allowed.as_bytes() == kb)
                    || allow_set.contains(kb)
                {
                    filtered.insert(k.clone(), v.clone());
                }
            }
            if clean_path.is_some() || !allow_set.contains(b"PATH".as_slice()) {
                let path_val = clean_path
                    .map(OsStr::to_os_string)
                    .unwrap_or_else(|| OsString::from(CLEAN_DEFAULT_PATH));
                filtered.insert(OsString::from("PATH"), path_val);
            }
            if let Some(home) = isolated_home {
                let home_os = home.as_os_str().to_os_string();
                if !allow_set.contains(b"HOME".as_slice()) {
                    filtered.insert(OsString::from("HOME"), home_os.clone());
                }
                if !allow_set.contains(b"ZDOTDIR".as_slice()) {
                    filtered.insert(OsString::from("ZDOTDIR"), home_os);
                }
                if !allow_set.contains(b"XDG_CONFIG_HOME".as_slice()) {
                    filtered.insert(
                        OsString::from("XDG_CONFIG_HOME"),
                        home.join(".config").into_os_string(),
                    );
                }
            }
            filtered.insert(
                OsString::from("GIT_CONFIG_GLOBAL"),
                OsString::from("/dev/null"),
            );
            filtered.insert(OsString::from("GIT_CONFIG_NOSYSTEM"), OsString::from("1"));
            filtered.insert(OsString::from("BASH_ENV"), OsString::new());
            filtered.insert(OsString::from("ENV"), OsString::new());
            filtered
        }
        EnvMode::Baseline => base_env.clone(),
    };

    for &(k, v) in BASELINE_ENV_DEFAULTS
        .iter()
        .chain(NON_INTERACTIVE_BASELINE_EXTRAS)
    {
        env.insert(OsString::from(k), OsString::from(v));
    }

    for item in set_env {
        let bytes = item.as_bytes();
        let Some(eq) = bytes.iter().position(|&b| b == b'=') else {
            return Err("Invalid --set-env entry: expected KEY=VALUE".to_owned());
        };
        if eq == 0 || bytes.contains(&0) {
            return Err("Invalid --set-env entry: empty key or NUL byte".to_owned());
        }
        env.insert(
            OsString::from_vec(bytes[..eq].to_vec()),
            OsString::from_vec(bytes[eq + 1..].to_vec()),
        );
    }

    // Wrapper-only parent identity guard: never pass into workload processes.
    env.remove(OsStr::new("HEADLESS_EXPECTED_PPID"));

    Ok(env)
}

pub fn resolve_executable(
    cmd0: &OsStr,
    env: &BTreeMap<OsString, OsString>,
) -> Result<PathBuf, (i32, String)> {
    resolve_executable_in_dir(cmd0, env, None)
}

pub fn resolve_executable_in_dir(
    cmd0: &OsStr,
    env: &BTreeMap<OsString, OsString>,
    cwd: Option<&Path>,
) -> Result<PathBuf, (i32, String)> {
    let raw = cmd0.as_bytes();
    if raw.is_empty() {
        return Err((127, "empty command".to_owned()));
    }
    if raw.contains(&0) {
        return Err((126, "command contains NUL byte".to_owned()));
    }
    let rel_base = cwd.map(|d| {
        if d.is_absolute() {
            d.to_path_buf()
        } else {
            std::env::current_dir()
                .map(|c| c.join(d))
                .unwrap_or_else(|_| d.to_path_buf())
        }
    });
    let anchor = |p: &Path| match (&rel_base, p.is_absolute()) {
        (Some(base), false) => base.join(p),
        _ => p.to_path_buf(),
    };

    if raw.contains(&b'/') {
        let p = anchor(Path::new(cmd0));
        return match os::stat_path(&p) {
            Ok(st) if st.is_dir() => Err((126, format!("{}: Is a directory", p.display()))),
            Ok(_) if !os::access_x_ok(&p) => {
                Err((126, format!("{}: Permission denied", p.display())))
            }
            Ok(_) => Ok(p),
            Err(e) => Err((
                os::posix_spawn_exit_code(e.raw_os_error().unwrap_or(libc::ENOENT)),
                format!("{}: {e}", p.display()),
            )),
        };
    }

    let path_var = env
        .get(OsStr::new("PATH"))
        .cloned()
        .unwrap_or_else(|| OsString::from(CLEAN_DEFAULT_PATH));
    let mut denied: Option<(PathBuf, &'static str)> = None;

    for dir_bytes in path_var.as_bytes().split(|&b| b == b':') {
        let raw_cand = if dir_bytes.is_empty() {
            PathBuf::from(cmd0)
        } else {
            let mut full = Vec::with_capacity(dir_bytes.len() + 1 + raw.len());
            full.extend_from_slice(dir_bytes);
            if !dir_bytes.ends_with(b"/") {
                full.push(b'/');
            }
            full.extend_from_slice(raw);
            PathBuf::from(OsString::from_vec(full))
        };
        let cand = anchor(&raw_cand);
        if let Ok(st) = os::stat_path(&cand) {
            if !st.is_dir() && os::access_x_ok(&cand) {
                return Ok(cand);
            }
            if denied.is_none() {
                denied = Some((
                    cand,
                    if st.is_dir() {
                        "Is a directory"
                    } else {
                        "Permission denied"
                    },
                ));
            }
        }
    }

    if let Some((cand, reason)) = denied {
        Err((126, format!("{}: {reason}", cand.display())))
    } else {
        Err((
            127,
            format!("{}: command not found", Path::new(cmd0).display()),
        ))
    }
}

pub struct MaterializedExec {
    pub prog: CString,
    pub argv: Vec<CString>,
    pub envp: Vec<CString>,
}

pub fn materialize_exec(
    resolved_prog: &Path,
    command: &[OsString],
    env: &BTreeMap<OsString, OsString>,
) -> Result<MaterializedExec, String> {
    let prog = CString::new(resolved_prog.as_os_str().as_bytes())
        .map_err(|_| "resolved executable path contains NUL byte".to_owned())?;
    let mut argv = Vec::with_capacity(command.len());
    for arg in command {
        let c = CString::new(arg.as_bytes())
            .map_err(|_| "command argument contains NUL byte".to_owned())?;
        argv.push(c);
    }
    let mut envp = Vec::with_capacity(env.len());
    for (k, v) in env {
        let mut entry = Vec::with_capacity(k.len() + 1 + v.len());
        entry.extend_from_slice(k.as_bytes());
        entry.push(b'=');
        entry.extend_from_slice(v.as_bytes());
        let c =
            CString::new(entry).map_err(|_| "environment variable contains NUL byte".to_owned())?;
        envp.push(c);
    }
    Ok(MaterializedExec { prog, argv, envp })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn byte_exact_set_env_preserves_invalid_utf8() {
        let base = BTreeMap::new();
        let set_env = vec![OsString::from_vec(vec![b'K', b'=', 0xff, 0xfe, b'1'])];
        let built = build_env(&base, EnvMode::Baseline, &[], &set_env, None, None).unwrap();
        assert_eq!(
            built.get(OsStr::new("K")).unwrap().as_bytes(),
            &[0xff, 0xfe, b'1']
        );
        assert_eq!(built.get(OsStr::new("CI")).unwrap(), "1");
        assert_eq!(built.get(OsStr::new("TERM")).unwrap(), "dumb");
    }

    #[test]
    fn resolve_directory_returns_126_and_missing_returns_127() {
        let env = BTreeMap::new();
        let dir_err = resolve_executable(OsStr::new("/tmp"), &env).unwrap_err();
        assert_eq!(dir_err.0, 126);
        let miss_err = resolve_executable(OsStr::new("/no/such/binary-xyz"), &env).unwrap_err();
        assert_eq!(miss_err.0, 127);
    }

    #[test]
    fn resolve_executable_in_dir_resolves_relative_cmd_and_path_under_cwd() {
        let cwd = std::env::temp_dir().join(format!("hx-cwd-resolve-{}", os::random_hex(6)));
        let relbin = cwd.join("relbin");
        std::fs::create_dir_all(&relbin).unwrap();
        let tool = cwd.join("tool");
        let ptool = relbin.join("pathtool");
        std::fs::write(&tool, b"#!/bin/sh\nexit 0\n").unwrap();
        std::fs::write(&ptool, b"#!/bin/sh\nexit 0\n").unwrap();
        os::chmod_path(&tool, 0o755).unwrap();
        os::chmod_path(&ptool, 0o755).unwrap();

        let mut env = BTreeMap::new();
        env.insert(OsString::from("PATH"), OsString::from("relbin:/usr/bin"));

        // Without --cwd, ./tool is absent in wrapper cwd -> 127.
        assert_eq!(
            resolve_executable(OsStr::new("./tool"), &env)
                .unwrap_err()
                .0,
            127
        );
        // With --cwd, ./tool resolves inside --cwd to an absolute path valid pre/post chdir.
        let r1 = resolve_executable_in_dir(OsStr::new("./tool"), &env, Some(&cwd)).unwrap();
        assert_eq!(r1, cwd.join("./tool"));
        assert!(r1.is_absolute());

        // Relative PATH component (`relbin`) resolves against --cwd.
        let r2 = resolve_executable_in_dir(OsStr::new("pathtool"), &env, Some(&cwd)).unwrap();
        assert_eq!(r2, cwd.join("relbin/pathtool"));
        assert!(r2.is_absolute());

        let _ = std::fs::remove_dir_all(&cwd);
    }

    #[test]
    fn clean_home_guard_preserves_replaced_directory() {
        let base = std::env::temp_dir().join(format!("hx-clean-home-id-{}", os::random_hex(6)));
        std::fs::create_dir_all(&base).unwrap();
        let mut env = BTreeMap::new();
        env.insert(OsString::from("TMPDIR"), base.as_os_str().to_os_string());
        let mut guard = CleanHomeGuard::create(&env).unwrap();
        let home_path = guard.path().unwrap().to_path_buf();
        let backup = base.join("orig-moved");
        std::fs::rename(&home_path, &backup).unwrap();
        os::mkdir_mode(&home_path, 0o700).unwrap();
        std::fs::write(home_path.join("sentinel"), b"do-not-delete").unwrap();

        let owned = guard.take_owned().unwrap();
        assert!(owned.remove_verified().is_err());
        assert_eq!(
            std::fs::read(home_path.join("sentinel")).unwrap(),
            b"do-not-delete"
        );
        let _ = std::fs::remove_dir_all(&base);
    }
}
