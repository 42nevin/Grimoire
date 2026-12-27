//! Phased `SingleThreadedToken -> Tokio current_thread` dual-clock `-PGID` watchdog:
//! - 1B launch: direct `posix_spawn` on unleased Darwin, pre-Tokio gated `fork` otherwise.
//! - 5 s prep fuse (`126`) covering setup/lease waits before admission; single `t_go` origin.
//! - Monotonic outcome reducer (`WrapperSignal > CallerDied > WallTimeout > IdleTimeout > Completed`)
//!   evaluated strictly before read credit, with credit-aware rotating stdout/stderr reads.
//! - Single `ChildAnchor` (`waitid(WNOWAIT)` through final delivery -> single `waitpid(pid)`).
//! - Single settlement envelope anchored at `S = t_reaped` (`S+20` failed drain, `S+50` Completed
//!   drain, `S+90` receipt cutoff, `S+100` hard `_exit`); mid-settle signals shorten without relabeling.

use std::future::{Future, poll_fn};
use std::io::{self, Write};
use std::os::fd::{AsRawFd, OwnedFd};
use std::path::Path;
use std::pin::{Pin, pin};
use std::task::{Context, Poll};
use std::time::Duration;

use tokio::io::unix::AsyncFd;
use tokio::signal::unix::{Signal, SignalKind, signal};
use tokio::sync::oneshot;
use tokio::time::{Instant, Interval, MissedTickBehavior, Sleep};

use crate::cli::{EnvMode, ExecConfig, ForensicsMode};
use crate::env_prep::{self, CleanHomeGuard, OwnedCleanHome};
use crate::lease::{self, LeaseHandle, PendingLease};
use crate::os::{
    self, CallerWatch, ChildAnchor, GatedSpawnResult, SingleThreadedToken, WaitStatus,
};
use crate::probe::{self, ActiveProbe, ProbeCleanup};
use crate::receipt::{self, ReceiptCommitOutcome, ReceiptPayload, ReceiptTarget};
use crate::sink::{ReadCredit, SinkController, SinkStats};

const EXIT_IDLE_TIMEOUT: i32 = 124;
const EXIT_WALL_TIMEOUT: i32 = 125;
const EXIT_PREP_FAILED: i32 = 126;
const EXIT_CALLER_DIED: i32 = 129;

pub(crate) const PREP_FUSE_DURATION: Duration = Duration::from_secs(5);
const FAILED_DRAIN_BUDGET: Duration = Duration::from_millis(20);
const COMPLETED_DRAIN_BUDGET: Duration = Duration::from_millis(50);
const PROBE_JOIN_BUDGET: Duration = Duration::from_millis(50);
const RECEIPT_CUTOFF_BUDGET: Duration = Duration::from_millis(90);
const HARD_EXIT_BUDGET: Duration = Duration::from_millis(100);
const POST_SIGKILL_CAP: Duration = Duration::from_millis(50);
const MAX_FORENSICS_LEAD: Duration = Duration::from_millis(250);
const CALLER_WATCH_INTERVAL: Duration = Duration::from_millis(10);
const SETTLE_IO_STACK: usize = 65_536;
const MAX_ALERT_LINE_BYTES: usize = 512;
const REAP_BACKOFF_US: [u64; 4] = [500, 1_000, 2_000, 5_000];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Outcome {
    Completed(WaitStatus),
    IdleTimeout,
    WallTimeout,
    CallerDied,
    Signal(i32),
}

impl Outcome {
    fn as_str(self) -> &'static str {
        match self {
            Self::Completed(_) => "completed",
            Self::IdleTimeout => "idle_timeout",
            Self::WallTimeout => "wall_timeout",
            Self::CallerDied => "caller_died",
            Self::Signal(_) => "signal",
        }
    }

    pub(crate) fn exit_code(self) -> i32 {
        match self {
            Self::Completed(ws) => ws.exit_code(),
            Self::IdleTimeout => EXIT_IDLE_TIMEOUT,
            Self::WallTimeout => EXIT_WALL_TIMEOUT,
            Self::CallerDied => EXIT_CALLER_DIED,
            Self::Signal(sig) => 128 + sig,
        }
    }

    fn is_timeout(self) -> bool {
        matches!(self, Self::IdleTimeout | Self::WallTimeout)
    }

    fn signal_num(self) -> Option<i32> {
        match self {
            Self::Signal(sig) | Self::Completed(WaitStatus::Signaled(sig)) => Some(sig),
            _ => None,
        }
    }

    fn child_status(self) -> Option<i32> {
        match self {
            Self::Completed(ws) => Some(ws.exit_code()),
            _ => None,
        }
    }
}

pub(crate) struct SignalSet {
    pub term: Signal,
    pub int: Signal,
    pub hup: Signal,
    pub quit: Signal,
    pub chld: Signal,
}

impl SignalSet {
    fn install() -> Self {
        let s = Self {
            term: signal(SignalKind::terminate()).expect("SIGTERM handler"),
            int: signal(SignalKind::interrupt()).expect("SIGINT handler"),
            hup: signal(SignalKind::hangup()).expect("SIGHUP handler"),
            quit: signal(SignalKind::quit()).expect("SIGQUIT handler"),
            chld: signal(SignalKind::child()).expect("SIGCHLD handler"),
        };
        os::unblock_wrapper_signals();
        s
    }

    pub(crate) fn poll_term(&mut self, cx: &mut Context<'_>) -> Option<i32> {
        for (sig, stream) in [
            (libc::SIGTERM, &mut self.term),
            (libc::SIGINT, &mut self.int),
            (libc::SIGHUP, &mut self.hup),
            (libc::SIGQUIT, &mut self.quit),
        ] {
            if stream.poll_recv(cx).is_ready() {
                return Some(sig);
            }
        }
        None
    }

    pub(crate) async fn try_poll_term(&mut self) -> Option<i32> {
        poll_fn(|cx| Poll::Ready(self.poll_term(cx))).await
    }

    async fn poll_with_backoff(&mut self, deadline: Instant, mut done: impl FnMut() -> bool) {
        let mut step = 0usize;
        while !done() {
            let now = Instant::now();
            if now >= deadline {
                break;
            }
            let us = REAP_BACKOFF_US[step.min(REAP_BACKOFF_US.len() - 1)];
            step = step.saturating_add(1);
            let mut sleep = pin!(tokio::time::sleep_until(
                (now + Duration::from_micros(us)).min(deadline)
            ));
            let _ = poll_fn(|cx| {
                if self.chld.poll_recv(cx).is_ready() || sleep.as_mut().poll(cx).is_ready() {
                    Poll::Ready(())
                } else {
                    Poll::Pending
                }
            })
            .await;
        }
    }

    async fn await_cleanup(
        &mut self,
        mut rx: oneshot::Receiver<io::Result<()>>,
        deadline: Instant,
    ) -> (bool, Option<i32>) {
        if Instant::now() >= deadline {
            return (false, None);
        }
        let mut sleep = pin!(tokio::time::sleep_until(deadline));
        poll_fn(|cx| {
            if let Some(sig) = self.poll_term(cx) {
                return Poll::Ready((false, Some(sig)));
            }
            if let Poll::Ready(res) = Pin::new(&mut rx).poll(cx) {
                return Poll::Ready((matches!(res, Ok(Ok(()))), None));
            }
            if sleep.as_mut().poll(cx).is_ready() {
                return Poll::Ready((false, None));
            }
            Poll::Pending
        })
        .await
    }
}

/// Single-origin post-reap settlement envelope anchored at `S = t_reaped`.
/// Mid-settle signals may shorten remaining bounds, never restart or relabel the outcome.
#[derive(Debug, Clone, Copy)]
pub(crate) struct SettlementBudget {
    pub failed_drain: Instant,
    pub completed_drain: Instant,
    pub probe_join: Instant,
    pub receipt_cutoff: Instant,
    pub hard_exit: Instant,
    pub shortened: bool,
}

impl SettlementBudget {
    pub(crate) fn from_origin(origin: Instant) -> Self {
        Self {
            failed_drain: origin + FAILED_DRAIN_BUDGET,
            completed_drain: origin + COMPLETED_DRAIN_BUDGET,
            probe_join: origin + PROBE_JOIN_BUDGET,
            receipt_cutoff: origin + RECEIPT_CUTOFF_BUDGET,
            hard_exit: origin + HARD_EXIT_BUDGET,
            shortened: false,
        }
    }

    pub(crate) fn drain_deadline(&self, is_completed: bool) -> Instant {
        if is_completed {
            self.completed_drain
        } else {
            self.failed_drain
        }
    }

    pub(crate) fn shorten(&mut self) {
        if !self.shortened {
            self.shortened = true;
            let now = Instant::now();
            self.failed_drain = self.failed_drain.min(now);
            self.completed_drain = self.completed_drain.min(now);
            self.probe_join = self.probe_join.min(now);
            self.receipt_cutoff = self.receipt_cutoff.min(now);
            self.hard_exit = self.hard_exit.min(now + Duration::from_millis(5));
        }
    }

    pub(crate) fn note_sig(&mut self, sig: Option<i32>) {
        if sig.is_some() {
            self.shorten();
        }
    }
}

/// Sole pre-execve admission owner for gated fork children.
struct GateGrant {
    gate_w: Option<OwnedFd>,
    never_grant: bool,
}

impl GateGrant {
    fn new(gate_w: Option<OwnedFd>) -> Self {
        Self {
            gate_w,
            never_grant: false,
        }
    }

    fn is_gated(&self) -> bool {
        self.gate_w.is_some()
    }

    fn deny(&mut self) {
        self.never_grant = true;
        drop(self.gate_w.take());
    }

    fn deny_err(
        &mut self,
        rc: i32,
        out: &'static str,
        sig: Option<i32>,
        msg: &'static str,
    ) -> Result<Instant, (i32, &'static str, Option<i32>, &'static str)> {
        self.deny();
        Err((rc, out, sig, msg))
    }

    async fn try_grant(
        &mut self,
        anchor: &mut ChildAnchor,
        prep_deadline: Instant,
        caller_watch: Option<&CallerWatch>,
        sigs: &mut SignalSet,
    ) -> Result<Instant, (i32, &'static str, Option<i32>, &'static str)> {
        if self.never_grant {
            return self.deny_err(EXIT_PREP_FAILED, "prep_error", None, "gate already denied");
        }
        if let Some(sig) = sigs.try_poll_term().await {
            return self.deny_err(128 + sig, "signal", Some(sig), "cancelled before gate");
        }
        if caller_watch.is_some_and(CallerWatch::poll_now) {
            return self.deny_err(
                EXIT_CALLER_DIED,
                "caller_died",
                None,
                "caller died pre-gate",
            );
        }
        if Instant::now() >= prep_deadline {
            return self.deny_err(EXIT_PREP_FAILED, "prep_timeout", None, "prep fuse expired");
        }
        if !matches!(anchor.observe(), Ok(None)) {
            return self.deny_err(
                EXIT_PREP_FAILED,
                "prep_error",
                None,
                "child exited pre-gate",
            );
        }
        let Some(gate_w) = self.gate_w.take() else {
            return self.deny_err(EXIT_PREP_FAILED, "prep_error", None, "missing gate fd");
        };
        if os::write_raw(gate_w.as_raw_fd(), b"G").ok() == Some(1) {
            Ok(Instant::now())
        } else {
            self.never_grant = true;
            Err((EXIT_PREP_FAILED, "prep_error", None, "gate write failed"))
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ProbeKind {
    Wall,
    Idle,
}

struct WatchdogTimers {
    wall_sleep: Pin<Box<Sleep>>,
    idle_sleep: Pin<Box<Sleep>>,
    forensics_sleep: Option<Pin<Box<Sleep>>>,
    next_probe_kind: ProbeKind,
}

struct PreparedPhase1 {
    spawn: GatedSpawnResult,
    direct_t_go: Option<std::time::Instant>,
    direct_initial_outcome: Option<Outcome>,
    prep_deadline_std: std::time::Instant,
    stdout_r: OwnedFd,
    stderr_r: OwnedFd,
    caller_watch: Option<CallerWatch>,
    caller_watch_warn: Option<String>,
    receipt_fd: Option<ReceiptTarget>,
    clean_home: CleanHomeGuard,
    wrapper_pid: i32,
}

fn duration_from_validated_secs(secs: f64) -> Duration {
    Duration::try_from_secs_f64(secs.max(0.0)).unwrap_or(Duration::from_secs(600))
}

fn make_caller_interval(enabled: bool) -> Option<Interval> {
    if !enabled {
        return None;
    }
    let mut iv = tokio::time::interval_at(
        Instant::now() + CALLER_WATCH_INTERVAL,
        CALLER_WATCH_INTERVAL,
    );
    iv.set_missed_tick_behavior(MissedTickBehavior::Skip);
    Some(iv)
}

fn dispatch_off_reactor_clean_home(home: OwnedCleanHome) -> oneshot::Receiver<io::Result<()>> {
    let (tx, rx) = oneshot::channel();
    let _ = std::thread::Builder::new()
        .name("hx-settle-io".to_owned())
        .stack_size(SETTLE_IO_STACK)
        .spawn(move || {
            let _ = tx.send(home.remove_verified());
        });
    rx
}

/// Format a non-completed outcome alert strictly within `MAX_ALERT_LINE_BYTES` (`<= 512 B`).
pub(crate) fn format_outcome_alert(
    outcome_str: &str,
    exit_code: i32,
    elapsed_ms: u64,
    forensics: Option<&Path>,
) -> Vec<u8> {
    let mut line = format!(
        "[headless-exec] outcome={outcome_str} exit_code={exit_code} elapsed_ms={elapsed_ms}"
    );
    if let Some(p) = forensics {
        let raw = p.to_string_lossy();
        let tag = " forensics=";
        let avail = MAX_ALERT_LINE_BYTES.saturating_sub(line.len() + tag.len() + 1);
        if raw.len() <= avail {
            line.push_str(tag);
            line.push_str(&raw);
        } else if avail > 4 {
            let mut start = raw.len().saturating_sub(avail - 3);
            while start < raw.len() && !raw.is_char_boundary(start) {
                start += 1;
            }
            line.push_str(tag);
            line.push_str("...");
            line.push_str(&raw[start..]);
        }
    }
    line.push('\n');
    line.into_bytes()
}

async fn emit_receipt_fd(
    target: Option<&ReceiptTarget>,
    payload: &ReceiptPayload,
    budget: &mut SettlementBudget,
    sigs: &mut SignalSet,
    sink: &mut SinkController,
) -> bool {
    let Some(target) = target else {
        return false;
    };
    let frame = payload.to_frame_bytes().unwrap_or_default();
    if let ReceiptCommitOutcome::AbortedImmediateExit { signal, .. } = receipt::commit_receipt_fd(
        target,
        &frame,
        budget.shortened,
        budget.receipt_cutoff,
        &mut sigs.term,
        &mut sigs.int,
        &mut sigs.hup,
        &mut sigs.quit,
        sink,
    )
    .await
    {
        budget.note_sig(signal);
        return true;
    }
    false
}

fn take_or_retain_clean_home(
    clean_home: &mut CleanHomeGuard,
    stop_confirmed: bool,
    shortened: bool,
    sink: &mut SinkController,
) -> Result<Option<oneshot::Receiver<io::Result<()>>>, ()> {
    if !stop_confirmed || shortened {
        if let Some(p) = clean_home.retain() {
            let why = if !stop_confirmed {
                "child stop unconfirmed"
            } else {
                "mid-settle signal"
            };
            sink.warn(&format!("clean HOME retained at {} ({why})", p.display()));
            return Err(());
        }
        return Ok(None);
    }
    Ok(clean_home.take_owned().map(dispatch_off_reactor_clean_home))
}

async fn cleanup_clean_home_if_confirmed(
    clean_home: &mut CleanHomeGuard,
    stop_confirmed: bool,
    budget: &mut SettlementBudget,
    sigs: &mut SignalSet,
    sink: &mut SinkController,
) -> bool {
    let Ok(rx_opt) = take_or_retain_clean_home(clean_home, stop_confirmed, budget.shortened, sink)
    else {
        return false;
    };
    let Some(rx) = rx_opt else {
        return true;
    };
    let (ok, sig) = sigs.await_cleanup(rx, budget.receipt_cutoff).await;
    budget.note_sig(sig);
    if !ok {
        sink.warn("clean HOME removal unconfirmed or identity mismatched");
    }
    ok
}

#[cfg(test)]
type ExitRequestHook = std::sync::Arc<dyn Fn(i32, bool, Instant) -> bool + Send + Sync>;

#[cfg(test)]
std::thread_local! {
    static TEST_EXIT_REQUEST_HOOK: std::cell::RefCell<Option<ExitRequestHook>> =
        const { std::cell::RefCell::new(None) };
}

/// Signal-aware async bounded teardown funnel. Never relabels `exit_code` on mid-settle signal.
async fn finish_bounded_async(
    sink: &mut SinkController,
    budget: &mut SettlementBudget,
    retained_lease: Option<LeaseHandle>,
    retained_pending: Option<PendingLease>,
    exit_code: i32,
    mut force_immediate_exit: bool,
    sigs: &mut SignalSet,
) -> i32 {
    let (sink_clean, finish_sig) = sink
        .finish_alerts_async(
            budget.hard_exit,
            &mut sigs.term,
            &mut sigs.int,
            &mut sigs.hup,
            &mut sigs.quit,
        )
        .await;
    if finish_sig.is_some() {
        budget.shorten();
        force_immediate_exit = true;
    }
    let immediate = force_immediate_exit
        || !sink_clean
        || retained_lease.is_some()
        || retained_pending.is_some()
        || Instant::now() >= budget.hard_exit;
    #[cfg(test)]
    if TEST_EXIT_REQUEST_HOOK
        .with(|h| h.borrow().clone())
        .is_some_and(|hook| hook(exit_code, immediate, Instant::now()))
    {
        return exit_code;
    }
    if immediate {
        os::exit_immediate(exit_code);
    }
    drop(retained_lease);
    drop(retained_pending);
    exit_code
}

struct AbortSpec {
    rc: i32,
    out: &'static str,
    sig: Option<i32>,
    msg: Option<String>,
    pending: Option<PendingLease>,
    lh: Option<LeaseHandle>,
}

impl AbortSpec {
    fn new(rc: i32, out: &'static str, sig: Option<i32>, msg: Option<String>) -> Self {
        Self {
            rc,
            out,
            sig,
            msg,
            pending: None,
            lh: None,
        }
    }

    fn msg(rc: i32, out: &'static str, sig: Option<i32>, text: String) -> Self {
        Self::new(rc, out, sig, Some(format!("{text}; exit_code={rc}")))
    }

    fn with_lease(mut self, pending: Option<PendingLease>, lh: Option<LeaseHandle>) -> Self {
        self.pending = pending;
        self.lh = lh;
        self
    }
}

/// Shared abort-and-settle funnel for FD registration, pre-gate, lease staging, and exec-error paths.
#[allow(clippy::too_many_arguments)]
async fn abort_and_settle(
    anchor: &mut ChildAnchor,
    grant: &mut GateGrant,
    clean_home: &mut CleanHomeGuard,
    spec: AbortSpec,
    receipt_fd: Option<&ReceiptTarget>,
    sink: &mut SinkController,
    sigs: &mut SignalSet,
) -> i32 {
    if let Some(ref p) = spec.pending {
        p.mark_aborted();
    }
    grant.deny();
    let (_, stop_confirmed) =
        anchor.terminate_and_reap_sync(Duration::ZERO, Duration::from_millis(200));

    let mut budget = SettlementBudget::from_origin(Instant::now());
    let stats = sink.freeze_bulk_and_snapshot(false);
    let (mut retained_pending, mut retained_lease, mut lease_ok) = (spec.pending, spec.lh, true);

    if stop_confirmed {
        if let Some(ref p) = retained_pending {
            p.signal_child_stopped();
            let (ok, sig) = sigs
                .await_cleanup(
                    p.dispatch_off_reactor_abort_cleanup(),
                    budget.receipt_cutoff,
                )
                .await;
            budget.note_sig(sig);
            if ok {
                retained_pending = None;
                retained_lease = None;
            } else {
                lease_ok = false;
                sink.warn("lease abort cleanup unconfirmed; retaining lock to exit");
            }
        } else if let Some(lh) = retained_lease.take() {
            let (ok, sig) = sigs
                .await_cleanup(lh.dispatch_off_reactor_unlink(), budget.receipt_cutoff)
                .await;
            budget.note_sig(sig);
            if !ok {
                lease_ok = false;
                sink.warn("lease unlink unconfirmed; retaining lock to exit");
                retained_lease = Some(lh);
            }
        }
    } else if retained_pending.is_some() || retained_lease.is_some() {
        lease_ok = false;
        sink.warn("child stop unconfirmed during abort; retaining lock to exit");
    }

    let home_ok =
        cleanup_clean_home_if_confirmed(clean_home, stop_confirmed, &mut budget, sigs, sink).await;
    if let Some(msg) = spec.msg {
        sink.warn(&msg);
    }
    let payload = ReceiptPayload::from_stats(
        lease::SCHEMA_VERSION,
        spec.out,
        spec.rc,
        None,
        spec.sig,
        anchor.verified_pgid(),
        0,
        &stats,
        stop_confirmed && lease_ok && home_ok,
    );
    let rcpt_force = emit_receipt_fd(receipt_fd, &payload, &mut budget, sigs, sink).await;
    let force_exit =
        rcpt_force || budget.shortened || !home_ok || !stop_confirmed || retained_pending.is_some();
    finish_bounded_async(
        sink,
        &mut budget,
        retained_lease,
        retained_pending,
        spec.rc,
        force_exit,
        sigs,
    )
    .await
}

fn check_phase1_cancel(caller_watch: Option<&CallerWatch>) -> Result<(), (i32, Option<String>)> {
    if let Some(sig) = os::pending_wrapper_signal() {
        return Err((128 + sig, None));
    }
    if caller_watch.is_some_and(CallerWatch::poll_now) {
        return Err((EXIT_CALLER_DIED, None));
    }
    Ok(())
}

fn prepare_phase1(
    cfg: &ExecConfig,
    orig_ppid: i32,
    token: &SingleThreadedToken,
) -> Result<PreparedPhase1, (i32, Option<String>)> {
    let err = |code: i32, msg: String| (code, Some(format!("[headless-exec] error: {msg}")));
    let arg_err = |msg: String| (2, Some(format!("[headless-exec] argument error: {msg}")));

    os::seal_entry_fds().map_err(|e| {
        err(
            EXIT_PREP_FAILED,
            format!("entry close_range seal failed: {e}"),
        )
    })?;
    if let Some(sig) = os::pending_wrapper_signal() {
        return Err((128 + sig, None));
    }
    if cfg.expected_ppid.is_some_and(|exp| exp != orig_ppid) {
        return Err((EXIT_CALLER_DIED, None));
    }
    let prep_deadline_std = std::time::Instant::now() + PREP_FUSE_DURATION;
    let receipt_fd = cfg
        .receipt_fd
        .map(receipt::prepare_receipt_fd)
        .transpose()
        .map_err(arg_err)?;

    let (caller_watch, caller_watch_warn) = if cfg.no_parent_watch {
        (None, None)
    } else {
        match CallerWatch::new(orig_ppid) {
            Ok(w) => (Some(w), None),
            Err(e) => (
                Some(CallerWatch::ppid_fallback(orig_ppid)),
                Some(format!("caller watch fallback to getppid polling: {e}")),
            ),
        }
    };
    check_phase1_cancel(caller_watch.as_ref())?;

    let base_env = env_prep::current_env_map();
    let clean_home = if cfg.env_mode == EnvMode::Clean {
        CleanHomeGuard::create(&base_env).map_err(|e| err(1, format!("clean HOME failed: {e}")))?
    } else {
        CleanHomeGuard::default()
    };
    let child_env = env_prep::build_env(
        &base_env,
        cfg.env_mode,
        &cfg.allow_env,
        &cfg.set_env,
        cfg.clean_path.as_deref(),
        clean_home.path(),
    )
    .map_err(arg_err)?;

    let cwd_cstr = match cfg.cwd {
        Some(ref dir) => {
            if !os::stat_path(dir).is_ok_and(|st| st.is_dir()) {
                return Err(err(
                    EXIT_PREP_FAILED,
                    format!("--cwd {} is not a directory", dir.display()),
                ));
            }
            Some(os::path_to_cstring(dir).map_err(|e| arg_err(format!("invalid --cwd: {e}")))?)
        }
        None => None,
    };
    let resolved_prog =
        env_prep::resolve_executable_in_dir(&cfg.command[0], &child_env, cfg.cwd.as_deref())
            .map_err(|(c, m)| err(c, m))?;
    let mat = env_prep::materialize_exec(&resolved_prog, &cfg.command, &child_env)
        .map_err(|m| err(EXIT_PREP_FAILED, m))?;

    let devnull = os::open_devnull_ro().map_err(|_| err(1, "cannot open /dev/null".to_owned()))?;
    let (stdout_r, stdout_w) =
        os::pipe_cloexec().map_err(|_| err(1, "cannot create stdout pipe".to_owned()))?;
    let (stderr_r, stderr_w) =
        os::pipe_cloexec().map_err(|_| err(1, "cannot create stderr pipe".to_owned()))?;
    os::set_nonblocking_private(stdout_r.as_raw_fd(), true)
        .and_then(|()| os::set_nonblocking_private(stderr_r.as_raw_fd(), true))
        .map_err(|_| err(1, "cannot mark child pipes nonblocking".to_owned()))?;

    // Checkpoint #2 (Path A pre-spawn): pending signal > caller death > 5 s prep fuse.
    check_phase1_cancel(caller_watch.as_ref())?;
    if std::time::Instant::now() >= prep_deadline_std {
        return Err(err(
            EXIT_PREP_FAILED,
            "preparation fuse expired before spawn".to_owned(),
        ));
    }

    let spawn = spawn_phase1_workload(
        cfg.lease_dir.is_none(),
        &mat,
        cwd_cstr.as_ref(),
        devnull.as_raw_fd(),
        stdout_w.as_raw_fd(),
        stderr_w.as_raw_fd(),
        token,
    )
    .map_err(|(c, m)| err(c, m))?;
    let direct_t_go = spawn.gate_w.is_none().then(std::time::Instant::now);
    let direct_initial_outcome = if spawn.gate_w.is_none() {
        os::pending_wrapper_signal()
            .map(Outcome::Signal)
            .or_else(|| {
                caller_watch
                    .as_ref()
                    .is_some_and(CallerWatch::poll_now)
                    .then_some(Outcome::CallerDied)
            })
    } else {
        None
    };

    Ok(PreparedPhase1 {
        spawn,
        direct_t_go,
        direct_initial_outcome,
        prep_deadline_std,
        stdout_r,
        stderr_r,
        caller_watch,
        caller_watch_warn,
        receipt_fd,
        clean_home,
        wrapper_pid: os::getpid(),
    })
}

fn spawn_phase1_workload(
    unleased: bool,
    mat: &env_prep::MaterializedExec,
    cwd: Option<&std::ffi::CString>,
    devnull_fd: std::os::fd::RawFd,
    stdout_w: std::os::fd::RawFd,
    stderr_w: std::os::fd::RawFd,
    token: &SingleThreadedToken,
) -> Result<GatedSpawnResult, (i32, String)> {
    #[cfg(target_os = "macos")]
    if unleased {
        return os::spawn_workload_posix_spawn(
            &mat.prog, &mat.argv, &mat.envp, cwd, devnull_fd, stdout_w, stderr_w, token,
        )
        .map_err(|e| {
            (
                os::posix_spawn_exit_code(e),
                format!("posix_spawn failed: {}", io::Error::from_raw_os_error(e)),
            )
        });
    }
    #[cfg(not(target_os = "macos"))]
    let _ = unleased;
    os::spawn_workload_gated_fork(
        &mat.prog, &mat.argv, &mat.envp, cwd, devnull_fd, stdout_w, stderr_w, token,
    )
    .map_err(|e| {
        (
            os::posix_spawn_exit_code(e.raw_os_error().unwrap_or(libc::EACCES)),
            format!("fork failed: {e}"),
        )
    })
}

/// Phase 1 (Single-Threaded, borrows `&SingleThreadedToken`) -> Phase 2 (consumes token into Tokio).
pub fn run_exec(cfg: ExecConfig, orig_ppid: i32, token: SingleThreadedToken) -> i32 {
    os::ignore_sigpipe();
    os::init_nonce_seed();
    match prepare_phase1(&cfg, orig_ppid, &token) {
        Ok(prep) => enter_tokio_and_supervise(token, cfg, prep),
        Err((code, msg)) => {
            if let Some(m) = msg {
                let _ = writeln!(io::stderr(), "{m}");
            }
            code
        }
    }
}

/// Consumes `SingleThreadedToken` by value before building the single-threaded Tokio reactor.
fn enter_tokio_and_supervise(
    _consumed_token: SingleThreadedToken,
    cfg: ExecConfig,
    mut prep: PreparedPhase1,
) -> i32 {
    let rt = match tokio::runtime::Builder::new_current_thread()
        .enable_io()
        .enable_time()
        .build()
    {
        Ok(rt) => rt,
        Err(e) => {
            let pgid_verified = prep.spawn.gate_w.is_none() && prep.spawn.exec_err_r.is_none();
            drop(prep.spawn.gate_w.take());
            let mut anchor = ChildAnchor::new(prep.spawn.child_pid, pgid_verified);
            let (_, stop_confirmed) =
                anchor.terminate_and_reap_sync(Duration::ZERO, Duration::from_millis(200));
            let mut sink = SinkController::new(cfg.tail_lines);
            if !stop_confirmed {
                sink.warn("failed to confirm child reap/empty group after runtime init failure");
                if let Some(p) = prep.clean_home.retain() {
                    sink.warn(&format!("clean HOME retained at {}", p.display()));
                }
            } else {
                prep.clean_home.cleanup_now();
            }
            sink.warn(&format!("tokio runtime init failed: {e}"));
            let _ = sink.finish_bounded(true, std::time::Instant::now() + HARD_EXIT_BUDGET);
            os::exit_immediate(1);
        }
    };
    rt.block_on(supervise_async(cfg, prep))
}

enum PipeDrain {
    Eof,
    WouldBlock,
    Paused,
    BudgetReached,
}

#[allow(clippy::too_many_arguments)]
fn drain_afd_lane(
    afd_slot: &mut Option<AsyncFd<OwnedFd>>,
    sink: &mut SinkController,
    is_stdout: bool,
    buf: &mut [u8; 16_384],
    max_chunk: usize,
    max_reads: usize,
    deadline: Option<Instant>,
    mut cx: Option<&mut Context<'_>>,
) -> (PipeDrain, usize) {
    let Some(ref afd) = *afd_slot else {
        return (PipeDrain::Eof, 0);
    };
    let mut total = 0usize;
    for _ in 0..max_reads {
        if deadline.is_some_and(|dl| Instant::now() >= dl) {
            return (PipeDrain::BudgetReached, total);
        }
        let credit = match cx.as_deref_mut() {
            Some(c) => sink.poll_read_credit(is_stdout, max_chunk, c),
            None => sink.available_read_credit(is_stdout, max_chunk),
        };
        let ReadCredit::Ready(allowed) = credit else {
            return (PipeDrain::Paused, total);
        };
        let slice_len = allowed.min(buf.len()).max(1);
        match os::read_raw(afd.as_raw_fd(), &mut buf[..slice_len]) {
            Ok(0) => {
                sink.note_lane_eof(is_stdout);
                *afd_slot = None;
                return (PipeDrain::Eof, total);
            }
            Ok(n) => {
                total += n;
                if is_stdout {
                    sink.push_stdout(&buf[..n]);
                } else {
                    sink.push_stderr(&buf[..n]);
                }
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                return (PipeDrain::WouldBlock, total);
            }
            Err(_) => {
                *afd_slot = None;
                return (PipeDrain::Eof, total);
            }
        }
    }
    (PipeDrain::BudgetReached, total)
}

/// Single monotonic control-plane precedence check: `Signal > CallerDied > Wall > Idle`.
async fn poll_control_outcome<F: FnMut() -> bool>(
    sigs: &mut SignalSet,
    is_dead: &mut F,
    wall_deadline: Instant,
    idle_deadline: Instant,
) -> Option<Outcome> {
    if let Some(sig) = sigs.try_poll_term().await {
        return Some(Outcome::Signal(sig));
    }
    if is_dead() {
        return Some(Outcome::CallerDied);
    }
    let now = Instant::now();
    if now >= wall_deadline {
        return Some(Outcome::WallTimeout);
    }
    if now >= idle_deadline {
        return Some(Outcome::IdleTimeout);
    }
    None
}

/// Checkpoint #4: evaluate strict control-plane precedence synchronously before latching `Completed`.
pub(crate) async fn resolve_completion_against_control_plane(
    ws: WaitStatus,
    wall_deadline: Instant,
    idle_deadline: Instant,
    caller_watch: Option<&CallerWatch>,
    sigs: &mut SignalSet,
) -> Outcome {
    poll_control_outcome(
        sigs,
        &mut || caller_watch.is_some_and(CallerWatch::poll_now),
        wall_deadline,
        idle_deadline,
    )
    .await
    .unwrap_or(Outcome::Completed(ws))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ErrReadStep {
    Pending,
    Eof,
    Errno(i32),
}

fn read_exec_err_nonblocking(
    afd: &AsyncFd<OwnedFd>,
    bytes: &mut [u8; 4],
    filled: &mut usize,
) -> ErrReadStep {
    loop {
        match os::read_raw(afd.as_raw_fd(), &mut bytes[*filled..]) {
            Ok(0) => {
                return if *filled == 4 {
                    ErrReadStep::Errno(i32::from_ne_bytes(*bytes))
                } else {
                    ErrReadStep::Eof
                };
            }
            Ok(n) => {
                *filled += n;
                if *filled == 4 {
                    return ErrReadStep::Errno(i32::from_ne_bytes(*bytes));
                }
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                let _ = afd.try_io(tokio::io::Interest::READABLE, |_| {
                    Err::<(), io::Error>(io::Error::from(io::ErrorKind::WouldBlock))
                });
                return ErrReadStep::Pending;
            }
            Err(_) => return ErrReadStep::Eof,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum PreGateOutcome {
    PgidReady,
    ExecError(i32),
    EarlyEof,
    Signal(i32),
    CallerDied,
    PrepTimeout,
}

#[allow(clippy::too_many_arguments)]
pub(crate) async fn wait_pre_gate_pgid_ready<F>(
    child_pid: i32,
    exec_err_afd: &AsyncFd<OwnedFd>,
    bytes: &mut [u8; 4],
    filled: &mut usize,
    prep_deadline: Instant,
    caller_watch: Option<&CallerWatch>,
    sigs: &mut SignalSet,
    mut pgid_fn: F,
) -> PreGateOutcome
where
    F: FnMut(i32) -> io::Result<i32>,
{
    let mut prep_sleep = pin!(tokio::time::sleep_until(prep_deadline));
    let mut tick = pin!(tokio::time::sleep(Duration::from_millis(2)));

    loop {
        if let Some(sig) = sigs.try_poll_term().await {
            return PreGateOutcome::Signal(sig);
        }
        if caller_watch.is_some_and(CallerWatch::poll_now) {
            return PreGateOutcome::CallerDied;
        }
        if Instant::now() >= prep_deadline {
            return PreGateOutcome::PrepTimeout;
        }
        if pgid_fn(child_pid).ok() == Some(child_pid) {
            return PreGateOutcome::PgidReady;
        }

        enum Step {
            Signal(i32),
            PrepTimeout,
            Readable,
            Tick,
        }
        let step = poll_fn(|cx| {
            if let Some(sig) = sigs.poll_term(cx) {
                return Poll::Ready(Step::Signal(sig));
            }
            if prep_sleep.as_mut().poll(cx).is_ready() {
                return Poll::Ready(Step::PrepTimeout);
            }
            if let Poll::Ready(Ok(mut guard)) = exec_err_afd.poll_read_ready(cx) {
                guard.retain_ready();
                return Poll::Ready(Step::Readable);
            }
            if tick.as_mut().poll(cx).is_ready() {
                return Poll::Ready(Step::Tick);
            }
            Poll::Pending
        })
        .await;

        match step {
            Step::PrepTimeout => {
                if let Some(sig) = sigs.try_poll_term().await {
                    return PreGateOutcome::Signal(sig);
                }
                if caller_watch.is_some_and(CallerWatch::poll_now) {
                    return PreGateOutcome::CallerDied;
                }
                return PreGateOutcome::PrepTimeout;
            }
            Step::Signal(sig) => return PreGateOutcome::Signal(sig),
            Step::Tick => tick
                .as_mut()
                .reset(Instant::now() + Duration::from_millis(2)),
            Step::Readable => match read_exec_err_nonblocking(exec_err_afd, bytes, filled) {
                ErrReadStep::Pending => {}
                res @ (ErrReadStep::Eof | ErrReadStep::Errno(_)) => {
                    if let Some(sig) = sigs.try_poll_term().await {
                        return PreGateOutcome::Signal(sig);
                    }
                    if caller_watch.is_some_and(CallerWatch::poll_now) {
                        return PreGateOutcome::CallerDied;
                    }
                    return match res {
                        ErrReadStep::Errno(e) => PreGateOutcome::ExecError(e),
                        _ => PreGateOutcome::EarlyEof,
                    };
                }
            },
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum ExecHandshake {
    Started,
    ExecError(i32),
    Cancelled(Outcome),
}

#[allow(clippy::too_many_arguments)]
pub(crate) async fn await_exec_err_handshake_with<F>(
    afd: &AsyncFd<OwnedFd>,
    bytes: &mut [u8; 4],
    filled: &mut usize,
    wall_deadline: Instant,
    idle_deadline: Instant,
    mut is_caller_dead: F,
    sigs: &mut SignalSet,
    #[cfg(test)] on_read_branch: Option<&dyn Fn(usize, [u8; 4])>,
) -> ExecHandshake
where
    F: FnMut() -> bool,
{
    let mut wall_sleep = pin!(tokio::time::sleep_until(wall_deadline));
    let mut idle_sleep = pin!(tokio::time::sleep_until(idle_deadline));
    let mut caller_interval = make_caller_interval(true);

    loop {
        if let Some(o) =
            poll_control_outcome(sigs, &mut is_caller_dead, wall_deadline, idle_deadline).await
        {
            return ExecHandshake::Cancelled(o);
        }

        enum Step {
            Signal(i32),
            CallerTick,
            WallTimeout,
            IdleTimeout,
            Readable,
        }
        let step = poll_fn(|cx| {
            if let Some(sig) = sigs.poll_term(cx) {
                return Poll::Ready(Step::Signal(sig));
            }
            if let Some(ref mut iv) = caller_interval
                && iv.poll_tick(cx).is_ready()
            {
                return Poll::Ready(Step::CallerTick);
            }
            if wall_sleep.as_mut().poll(cx).is_ready() {
                return Poll::Ready(Step::WallTimeout);
            }
            if idle_sleep.as_mut().poll(cx).is_ready() {
                return Poll::Ready(Step::IdleTimeout);
            }
            if let Poll::Ready(Ok(mut guard)) = afd.poll_read_ready(cx) {
                guard.retain_ready();
                return Poll::Ready(Step::Readable);
            }
            Poll::Pending
        })
        .await;

        match step {
            Step::WallTimeout | Step::IdleTimeout => {
                let fallback = if matches!(step, Step::WallTimeout) {
                    Outcome::WallTimeout
                } else {
                    Outcome::IdleTimeout
                };
                return ExecHandshake::Cancelled(
                    poll_control_outcome(sigs, &mut is_caller_dead, wall_deadline, idle_deadline)
                        .await
                        .unwrap_or(fallback),
                );
            }
            Step::Signal(sig) => return ExecHandshake::Cancelled(Outcome::Signal(sig)),
            Step::CallerTick => {
                if let Some(sig) = sigs.try_poll_term().await {
                    return ExecHandshake::Cancelled(Outcome::Signal(sig));
                }
                if is_caller_dead() {
                    return ExecHandshake::Cancelled(Outcome::CallerDied);
                }
            }
            Step::Readable => match read_exec_err_nonblocking(afd, bytes, filled) {
                ErrReadStep::Pending => {}
                res @ (ErrReadStep::Eof | ErrReadStep::Errno(_)) => {
                    #[cfg(test)]
                    if let Some(cb) = on_read_branch {
                        cb(*filled, *bytes);
                    }
                    // Checkpoint #3: synchronous control-plane check on both EOF and errno arrival.
                    if let Some(o) = poll_control_outcome(
                        sigs,
                        &mut is_caller_dead,
                        wall_deadline,
                        idle_deadline,
                    )
                    .await
                    {
                        return ExecHandshake::Cancelled(o);
                    }
                    return match res {
                        ErrReadStep::Errno(e) => ExecHandshake::ExecError(e),
                        _ => ExecHandshake::Started,
                    };
                }
            },
        }
    }
}

fn compute_single_forensics_fire_at(deadline: Instant, window: Duration, budget_s: f64) -> Instant {
    let lead = MAX_FORENSICS_LEAD
        .min(duration_from_validated_secs(budget_s))
        .min(window.mul_f64(0.5));
    deadline.checked_sub(lead).unwrap_or(deadline)
}

fn compute_next_forensics_schedule(
    idle_deadline: Instant,
    wall_deadline: Instant,
    idle_dur: Duration,
    wall_dur: Duration,
    budget_s: f64,
) -> (Instant, ProbeKind) {
    let wall_at = compute_single_forensics_fire_at(wall_deadline, wall_dur, budget_s);
    let idle_at = compute_single_forensics_fire_at(idle_deadline, idle_dur, budget_s);
    if wall_at <= idle_at {
        (wall_at, ProbeKind::Wall)
    } else {
        (idle_at, ProbeKind::Idle)
    }
}

/// Register all reactor FDs (`exec_err_r`, `stdout_r`, `stderr_r`) BEFORE releasing `b'G'`.
fn register_all_fds<F>(
    exec_err_r: Option<OwnedFd>,
    stdout_r: OwnedFd,
    stderr_r: OwnedFd,
    mut reg: F,
) -> Result<(Option<AsyncFd<OwnedFd>>, AsyncFd<OwnedFd>, AsyncFd<OwnedFd>), String>
where
    F: FnMut(OwnedFd) -> io::Result<AsyncFd<OwnedFd>>,
{
    let exec_afd = exec_err_r
        .map(&mut reg)
        .transpose()
        .map_err(|e| format!("failed to register exec_err_r AsyncFd: {e}"))?;
    let out_afd = reg(stdout_r).map_err(|e| format!("failed to register stdout AsyncFd: {e}"))?;
    let err_afd = reg(stderr_r).map_err(|e| format!("failed to register stderr AsyncFd: {e}"))?;
    Ok((exec_afd, out_afd, err_afd))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum LoopEvent {
    Signal(i32),
    CallerTick,
    WallTimeout,
    IdleTimeout,
    SigChld,
    StartForensics(ProbeKind),
}

/// Consolidated watchdog state polled in two strict phases (Control Plane before Read Credit).
struct WatchdogState {
    check_initial_caller: bool,
    caller_interval: Option<Interval>,
    check_initial_exit: bool,
    timers: Option<WatchdogTimers>,
    forensics_enabled: bool,
    forensic_budget: f64,
    probe_gen: u64,
    active_probe: Option<ActiveProbe>,
    armed_probe: Option<(u64, ProbeKind)>,
    cleanup_confirmed: bool,
    force_immediate_exit: bool,
    stdout_afd: Option<AsyncFd<OwnedFd>>,
    stderr_afd: Option<AsyncFd<OwnedFd>>,
    sink: SinkController,
    io_buf: [u8; 16_384],
    prefer_stderr: bool,
    idle_deadline: Instant,
    idle_dur: Duration,
    wall_deadline: Instant,
    wall_dur: Duration,
}

impl WatchdogState {
    fn mark_unconfirmed(&mut self, reason: &str) {
        self.sink.warn(reason);
        self.cleanup_confirmed = false;
        self.force_immediate_exit = true;
    }

    fn drain_lane(
        &mut self,
        is_stdout: bool,
        max_chunk: usize,
        max_reads: usize,
        deadline: Option<Instant>,
    ) -> (PipeDrain, usize) {
        let afd_slot = if is_stdout {
            &mut self.stdout_afd
        } else {
            &mut self.stderr_afd
        };
        drain_afd_lane(
            afd_slot,
            &mut self.sink,
            is_stdout,
            &mut self.io_buf,
            max_chunk,
            max_reads,
            deadline,
            None,
        )
    }

    fn build_timers(&self) -> WatchdogTimers {
        let (f_at, f_kind) = compute_next_forensics_schedule(
            self.idle_deadline,
            self.wall_deadline,
            self.idle_dur,
            self.wall_dur,
            self.forensic_budget,
        );
        WatchdogTimers {
            wall_sleep: Box::pin(tokio::time::sleep_until(self.wall_deadline)),
            idle_sleep: Box::pin(tokio::time::sleep_until(self.idle_deadline)),
            forensics_sleep: self
                .forensics_enabled
                .then(|| Box::pin(tokio::time::sleep_until(f_at))),
            next_probe_kind: f_kind,
        }
    }

    fn poll_step(
        &mut self,
        cx: &mut Context<'_>,
        sigs: &mut SignalSet,
        cap_dual: usize,
        cap_single: usize,
    ) -> Poll<LoopEvent> {
        // Phase A (Control Plane): strictly before read credit!
        if let Some(sig) = sigs.poll_term(cx) {
            return Poll::Ready(LoopEvent::Signal(sig));
        }
        if self.check_initial_caller
            || self
                .caller_interval
                .as_mut()
                .is_some_and(|iv| iv.poll_tick(cx).is_ready())
        {
            return Poll::Ready(LoopEvent::CallerTick);
        }
        let now = Instant::now();
        if now >= self.wall_deadline
            || self
                .timers
                .as_mut()
                .is_some_and(|tm| tm.wall_sleep.as_mut().poll(cx).is_ready())
        {
            return Poll::Ready(LoopEvent::WallTimeout);
        }
        if now >= self.idle_deadline
            || self
                .timers
                .as_mut()
                .is_some_and(|tm| tm.idle_sleep.as_mut().poll(cx).is_ready())
        {
            return Poll::Ready(LoopEvent::IdleTimeout);
        }
        if self.check_initial_exit || sigs.chld.poll_recv(cx).is_ready() {
            return Poll::Ready(LoopEvent::SigChld);
        }
        if self.forensics_enabled
            && self.armed_probe.is_none()
            && let Some(tm) = self.timers.as_mut()
            && let Some(ref mut fs) = tm.forensics_sleep
            && fs.as_mut().poll(cx).is_ready()
        {
            return Poll::Ready(LoopEvent::StartForensics(tm.next_probe_kind));
        }

        // Phase B (Credit-Aware Fair Data Plane): check credit before polling/reading each lane.
        let credit_for = |is_stdout: bool,
                          afd: &Option<AsyncFd<OwnedFd>>,
                          sink: &SinkController,
                          cx: &mut Context<'_>| {
            afd.as_ref()
                .and_then(|_| match sink.poll_read_credit(is_stdout, 16_384, cx) {
                    ReadCredit::Ready(n) if n > 0 => Some(n.min(16_384)),
                    _ => None,
                })
        };
        let out_cap = credit_for(true, &self.stdout_afd, &self.sink, cx);
        let err_cap = credit_for(false, &self.stderr_afd, &self.sink, cx);

        let out_rdy = out_cap.is_some() && poll_afd_ready(&mut self.stdout_afd, cx);
        let err_rdy = err_cap.is_some() && poll_afd_ready(&mut self.stderr_afd, cx);

        if out_rdy || err_rdy {
            let per_lane = if out_rdy && err_rdy {
                cap_dual
            } else {
                cap_single
            };
            let mut bytes_read = 0usize;
            let mut budget_reached = false;
            let mut re_ready = false;

            let order = if self.prefer_stderr {
                [false, true]
            } else {
                [true, false]
            };
            for is_stdout in order {
                let (rdy, cap) = if is_stdout {
                    (out_rdy, out_cap)
                } else {
                    (err_rdy, err_cap)
                };
                if !rdy {
                    continue;
                }
                let afd_slot = if is_stdout {
                    &mut self.stdout_afd
                } else {
                    &mut self.stderr_afd
                };
                let (res, n) = drain_afd_lane(
                    afd_slot,
                    &mut self.sink,
                    is_stdout,
                    &mut self.io_buf,
                    cap.unwrap_or(16_384),
                    per_lane,
                    None,
                    Some(cx),
                );
                bytes_read += n;
                match res {
                    PipeDrain::Eof | PipeDrain::Paused => {}
                    PipeDrain::WouldBlock => re_ready |= rearm_afd_after_wouldblock(afd_slot, cx),
                    PipeDrain::BudgetReached => budget_reached = true,
                }
            }
            self.prefer_stderr = !self.prefer_stderr;

            if bytes_read > 0 {
                self.idle_deadline = Instant::now()
                    .checked_add(self.idle_dur)
                    .unwrap_or(self.wall_deadline);
                if let Some(tm) = self.timers.as_mut() {
                    tm.idle_sleep.as_mut().reset(self.idle_deadline);
                }
                if let Some((g, ProbeKind::Idle)) = self.armed_probe {
                    self.armed_probe = None;
                    if let Some(ref probe) = self.active_probe {
                        probe.discard_generation(g);
                    }
                }
                if self.forensics_enabled
                    && self.armed_probe.is_none()
                    && let Some(tm) = self.timers.as_mut()
                {
                    let (next_at, next_kind) = compute_next_forensics_schedule(
                        self.idle_deadline,
                        self.wall_deadline,
                        self.idle_dur,
                        self.wall_dur,
                        self.forensic_budget,
                    );
                    tm.next_probe_kind = next_kind;
                    if let Some(ref mut fs) = tm.forensics_sleep {
                        fs.as_mut().reset(next_at);
                    }
                }
            }

            if budget_reached || re_ready {
                if let Some(tm) = self.timers.as_mut() {
                    let _ = tm.idle_sleep.as_mut().poll(cx);
                    if let Some(ref mut fs) = tm.forensics_sleep {
                        let _ = fs.as_mut().poll(cx);
                    }
                }
                cx.waker().wake_by_ref();
            }
        }
        Poll::Pending
    }
}

/// Async group teardown through the single `ChildAnchor`.
/// Returns `S = t_reaped` immediately upon single `waitpid` consumption (or conservative cap).
async fn teardown_anchored_child(
    anchor: &mut ChildAnchor,
    final_outcome: Outcome,
    kill_grace_dur: Duration,
    wd: &mut WatchdogState,
    sigs: &mut SignalSet,
) -> Instant {
    let is_completed = matches!(final_outcome, Outcome::Completed(_));
    let is_quiescent = |a: &mut ChildAnchor| {
        let leader_done = is_completed || a.observe().ok().flatten().is_some() || a.is_consumed();
        leader_done && a.has_non_leader_members() == Some(false)
    };
    if is_completed {
        let _ = wd.drain_lane(true, 16_384, 4, None);
        let _ = wd.drain_lane(false, 16_384, 4, None);
    } else if final_outcome.is_timeout() {
        wd.sink.inhibit_diagnostic_bulk();
    }

    // Skip teardown ONLY on `Completed` when membership is positively proven empty (`Some(false)`).
    // Unknown/uncertain membership (`None`: Linux or Darwin census error) keeps the anchor
    // unconsumed across full `--kill-grace` (never cut short on pipe EOF) and sends SIGKILL.
    if !is_completed || anchor.has_non_leader_members() != Some(false) {
        let _ = anchor.signal(libc::SIGTERM);
        let grace_end = Instant::now()
            .checked_add(kill_grace_dur)
            .unwrap_or_else(|| Instant::now() + Duration::from_secs(3));
        sigs.poll_with_backoff(grace_end, || {
            if is_completed {
                let _ = wd.drain_lane(true, 16_384, 2, None);
                let _ = wd.drain_lane(false, 16_384, 2, None);
            }
            is_quiescent(anchor)
        })
        .await;
        if !is_quiescent(anchor) {
            let _ = anchor.signal(libc::SIGKILL);
            if anchor.has_non_leader_members().is_some() || !is_completed {
                sigs.poll_with_backoff(Instant::now() + POST_SIGKILL_CAP, || {
                    if anchor.has_non_leader_members().is_some() {
                        is_quiescent(anchor)
                    } else {
                        anchor.observe().ok().flatten().is_some() || anchor.is_consumed()
                    }
                })
                .await;
            }
        }
    }

    // Consume ONCE after final delivery; zero signals after this point!
    let consume_end = Instant::now() + POST_SIGKILL_CAP;
    sigs.poll_with_backoff(consume_end, || {
        let _ = anchor.consume();
        anchor.is_consumed()
    })
    .await;
    Instant::now()
}

fn poll_afd_ready(afd: &mut Option<AsyncFd<OwnedFd>>, cx: &mut Context<'_>) -> bool {
    afd.as_mut().is_some_and(|a| match a.poll_read_ready(cx) {
        Poll::Ready(Ok(mut g)) => {
            g.retain_ready();
            true
        }
        _ => false,
    })
}

fn rearm_afd_after_wouldblock(afd: &Option<AsyncFd<OwnedFd>>, cx: &mut Context<'_>) -> bool {
    let Some(a) = afd else {
        return false;
    };
    let _ = a.try_io(tokio::io::Interest::READABLE, |_| {
        Err::<(), io::Error>(io::Error::from(io::ErrorKind::WouldBlock))
    });
    if let Poll::Ready(Ok(mut g)) = a.poll_read_ready(cx) {
        g.retain_ready();
        true
    } else {
        false
    }
}

/// Async credit-aware post-reap pipe drain bounded by `drain_cap` (`S+50 ms` / `S+20 ms`).
async fn drain_post_reap_pipes_async(
    wd: &mut WatchdogState,
    drain_cap: Instant,
    sigs: &mut SignalSet,
) -> Option<i32> {
    if wd.stdout_afd.is_none() && wd.stderr_afd.is_none() {
        return None;
    }
    let mut cap_sleep = pin!(tokio::time::sleep_until(drain_cap));
    poll_fn(|cx| {
        if let Some(sig) = sigs.poll_term(cx) {
            return Poll::Ready(Some(sig));
        }
        if Instant::now() >= drain_cap || cap_sleep.as_mut().poll(cx).is_ready() {
            return Poll::Ready(None);
        }
        let mut wake_again = false;
        for is_stdout in [true, false] {
            let afd_slot = if is_stdout {
                &mut wd.stdout_afd
            } else {
                &mut wd.stderr_afd
            };
            if afd_slot.is_none() {
                continue;
            }
            let ReadCredit::Ready(cap) = wd.sink.poll_read_credit(is_stdout, 16_384, cx) else {
                continue;
            };
            if !poll_afd_ready(afd_slot, cx) {
                continue;
            }
            let (res, _) = drain_afd_lane(
                afd_slot,
                &mut wd.sink,
                is_stdout,
                &mut wd.io_buf,
                cap,
                4,
                Some(drain_cap),
                Some(cx),
            );
            match res {
                PipeDrain::Eof | PipeDrain::Paused => {}
                PipeDrain::WouldBlock => wake_again |= rearm_afd_after_wouldblock(afd_slot, cx),
                PipeDrain::BudgetReached => wake_again = true,
            }
        }
        if wd.stdout_afd.is_none() && wd.stderr_afd.is_none() {
            return Poll::Ready(None);
        }
        if wake_again {
            cx.waker().wake_by_ref();
        }
        Poll::Pending
    })
    .await
}

#[allow(clippy::too_many_arguments)]
async fn stage_lease_pre_admit(
    lease_dir: &Path,
    wrapper_pid: i32,
    child_pid: i32,
    command: &[std::ffi::OsString],
    prep_deadline: Instant,
    anchor: &mut ChildAnchor,
    grant: &mut GateGrant,
    caller_watch: Option<&CallerWatch>,
    sigs: &mut SignalSet,
) -> Result<(Instant, LeaseHandle), AbortSpec> {
    let mut pending = lease::spawn_lease_stager_until(
        lease_dir.to_path_buf(),
        wrapper_pid,
        child_pid,
        command.to_vec(),
        prep_deadline.into_std(),
    );
    let mut prep_sleep = pin!(tokio::time::sleep_until(prep_deadline));
    let mut caller_interval = make_caller_interval(caller_watch.is_some());

    enum LeaseEvent {
        Signal(i32),
        CallerDied,
        PrepTimeout,
        Done(Result<Result<LeaseHandle, String>, oneshot::error::RecvError>),
    }
    let ev = loop {
        if let Some(sig) = sigs.try_poll_term().await {
            break LeaseEvent::Signal(sig);
        }
        if caller_watch.is_some_and(CallerWatch::poll_now) {
            break LeaseEvent::CallerDied;
        }
        if Instant::now() >= prep_deadline {
            break LeaseEvent::PrepTimeout;
        }
        let step = poll_fn(|cx| {
            if let Some(sig) = sigs.poll_term(cx) {
                return Poll::Ready(Some(LeaseEvent::Signal(sig)));
            }
            if caller_interval
                .as_mut()
                .is_some_and(|iv| iv.poll_tick(cx).is_ready())
                || prep_sleep.as_mut().poll(cx).is_ready()
            {
                return Poll::Ready(None);
            }
            if let Poll::Ready(r) = Pin::new(&mut pending.rx).poll(cx) {
                return Poll::Ready(Some(LeaseEvent::Done(r)));
            }
            Poll::Pending
        })
        .await;
        if let Some(ev) = step {
            break ev;
        }
    };

    let (rc, out, sig, msg) =
        match ev {
            LeaseEvent::Done(Ok(Ok(lh))) => {
                anchor.refresh_pgid_verified();
                return match grant
                    .try_grant(anchor, prep_deadline, caller_watch, sigs)
                    .await
                {
                    Ok(go) => Ok((go, lh)),
                    Err((rc, out, sig, r)) => Err(AbortSpec::msg(rc, out, sig, r.to_owned())
                        .with_lease(Some(pending), Some(lh))),
                };
            }
            LeaseEvent::Done(Ok(Err(m))) if lease::is_prep_timeout_err(&m) => {
                (EXIT_PREP_FAILED, "prep_timeout", None, m)
            }
            LeaseEvent::Done(Ok(Err(m))) => (1, "lease_error", None, format!("lease failed: {m}")),
            LeaseEvent::Done(Err(_)) => (1, "lease_error", None, "lease worker aborted".to_owned()),
            LeaseEvent::Signal(s) => (
                128 + s,
                "signal",
                Some(s),
                format!("signal {s} during lease"),
            ),
            LeaseEvent::CallerDied => (
                EXIT_CALLER_DIED,
                "caller_died",
                None,
                "caller died during lease".to_owned(),
            ),
            LeaseEvent::PrepTimeout => (
                EXIT_PREP_FAILED,
                "prep_timeout",
                None,
                "prep fuse expired during lease".to_owned(),
            ),
        };
    Err(AbortSpec::msg(rc, out, sig, msg).with_lease(Some(pending), None))
}

/// Arm bulk worker deadline before pipe drain, drain post-reap pipes & sink bulk, and freeze once.
async fn drain_and_freeze_bulk(
    wd: &mut WatchdogState,
    is_completed: bool,
    budget: &mut SettlementBudget,
    sigs: &mut SignalSet,
) -> SinkStats {
    let drain_cap = budget.drain_deadline(is_completed);
    wd.sink.arm_bulk_deadline(drain_cap);
    if !budget.shortened {
        let pipe_sig = drain_post_reap_pipes_async(wd, drain_cap, sigs).await;
        budget.note_sig(pipe_sig);
    }
    drop(wd.stdout_afd.take());
    drop(wd.stderr_afd.take());
    if !budget.shortened {
        let drain_sig = wd
            .sink
            .drain_bulk_progress_gated_async(
                drain_cap,
                &mut sigs.term,
                &mut sigs.int,
                &mut sigs.hup,
                &mut sigs.quit,
            )
            .await;
        budget.note_sig(drain_sig);
    }
    wd.sink.freeze_bulk_and_snapshot(false)
}

async fn supervise_async(cfg: ExecConfig, mut prep: PreparedPhase1) -> i32 {
    let wall_dur = duration_from_validated_secs(cfg.wall_timeout);
    let idle_dur = duration_from_validated_secs(cfg.idle_timeout);
    let mut sigs = SignalSet::install();

    let mut sink = SinkController::new(cfg.tail_lines);
    if let Some(msg) = prep.caller_watch_warn.take() {
        sink.warn(&msg);
    }

    let child_pid = prep.spawn.child_pid;
    let pgid_verified_init = prep.spawn.gate_w.is_none() && prep.spawn.exec_err_r.is_none();
    let mut anchor = ChildAnchor::new(child_pid, pgid_verified_init);
    let mut grant = GateGrant::new(prep.spawn.gate_w.take());
    let caller_watch = prep.caller_watch.take();
    let prep_deadline = Instant::from_std(prep.prep_deadline_std);

    // Register all reactor FDs BEFORE releasing `b'G'`.
    let (exec_err_afd, stdout_afd_init, stderr_afd_init) = match register_all_fds(
        prep.spawn.exec_err_r.take(),
        prep.stdout_r,
        prep.stderr_r,
        os::register_async_fd,
    ) {
        Ok(fds) => fds,
        Err(msg) => {
            let spec = AbortSpec::new(1, "prep_error", None, Some(msg));
            return abort_and_settle(
                &mut anchor,
                &mut grant,
                &mut prep.clean_home,
                spec,
                prep.receipt_fd.as_ref(),
                &mut sink,
                &mut sigs,
            )
            .await;
        }
    };
    let mut exec_err_bytes = [0u8; 4];
    let mut exec_err_filled = 0usize;

    // Phase 2a: Pre-admission setup (lease staging or unleased gated fork) under 5 s prep fuse.
    let mut lease_handle: Option<LeaseHandle> = None;
    let pre_admit: Result<Instant, AbortSpec> = if let Some(ref ldir) = cfg.lease_dir {
        stage_lease_pre_admit(
            ldir,
            prep.wrapper_pid,
            child_pid,
            &cfg.command,
            prep_deadline,
            &mut anchor,
            &mut grant,
            caller_watch.as_ref(),
            &mut sigs,
        )
        .await
        .map(|(go, lh)| {
            lease_handle = Some(lh);
            go
        })
    } else if grant.is_gated() {
        match exec_err_afd {
            None => Err(AbortSpec::msg(
                1,
                "prep_error",
                None,
                "missing exec_err_afd on gated fork".to_owned(),
            )),
            Some(ref afd) => match wait_pre_gate_pgid_ready(
                child_pid,
                afd,
                &mut exec_err_bytes,
                &mut exec_err_filled,
                prep_deadline,
                caller_watch.as_ref(),
                &mut sigs,
                os::child_pgid,
            )
            .await
            {
                PreGateOutcome::PgidReady => {
                    anchor.refresh_pgid_verified();
                    grant
                        .try_grant(&mut anchor, prep_deadline, caller_watch.as_ref(), &mut sigs)
                        .await
                        .map_err(|(rc, out, sig, r)| AbortSpec::msg(rc, out, sig, r.to_owned()))
                }
                PreGateOutcome::ExecError(e) => Err(AbortSpec::msg(
                    os::posix_spawn_exit_code(e),
                    "exec_error",
                    None,
                    format!("pre-exec setup failed: {}", io::Error::from_raw_os_error(e)),
                )),
                PreGateOutcome::EarlyEof => {
                    Err(AbortSpec::new(EXIT_PREP_FAILED, "prep_error", None, None))
                }
                PreGateOutcome::Signal(s) => Err(AbortSpec::msg(
                    128 + s,
                    "signal",
                    Some(s),
                    format!("cancelled on signal {s} pre-gate"),
                )),
                PreGateOutcome::CallerDied => {
                    Err(AbortSpec::new(EXIT_CALLER_DIED, "caller_died", None, None))
                }
                PreGateOutcome::PrepTimeout => Err(AbortSpec::msg(
                    EXIT_PREP_FAILED,
                    "prep_timeout",
                    None,
                    "preparation fuse expired pre-gate".to_owned(),
                )),
            },
        }
    } else {
        let elapsed = prep
            .direct_t_go
            .map(|t| t.elapsed())
            .unwrap_or(Duration::ZERO);
        Ok(Instant::now()
            .checked_sub(elapsed)
            .unwrap_or_else(Instant::now))
    };

    let t_go = match pre_admit {
        Ok(go) => go,
        Err(spec) => {
            return abort_and_settle(
                &mut anchor,
                &mut grant,
                &mut prep.clean_home,
                spec,
                prep.receipt_fd.as_ref(),
                &mut sink,
                &mut sigs,
            )
            .await;
        }
    };

    // Single `t_go` anchors both Wall and Idle clocks.
    let wall_deadline = t_go
        .checked_add(wall_dur)
        .unwrap_or_else(|| t_go + Duration::from_secs(600));
    let idle_deadline = t_go.checked_add(idle_dur).unwrap_or(wall_deadline);

    // Phase 2a': Post-`G` exec handshake (Checkpoint #3 on both EOF and errno) or direct-return check.
    let mut outcome: Option<Outcome> = prep.direct_initial_outcome.take();
    if let Some(ref afd) = exec_err_afd {
        match await_exec_err_handshake_with(
            afd,
            &mut exec_err_bytes,
            &mut exec_err_filled,
            wall_deadline,
            idle_deadline,
            || caller_watch.as_ref().is_some_and(CallerWatch::poll_now),
            &mut sigs,
            #[cfg(test)]
            None,
        )
        .await
        {
            ExecHandshake::Started => {}
            ExecHandshake::ExecError(errno) => {
                let code = os::posix_spawn_exit_code(errno);
                let spec = AbortSpec::new(
                    code,
                    "exec_error",
                    None,
                    Some(format!(
                        "exec failed: {}",
                        io::Error::from_raw_os_error(errno)
                    )),
                )
                .with_lease(None, lease_handle.take());
                return abort_and_settle(
                    &mut anchor,
                    &mut grant,
                    &mut prep.clean_home,
                    spec,
                    prep.receipt_fd.as_ref(),
                    &mut sink,
                    &mut sigs,
                )
                .await;
            }
            ExecHandshake::Cancelled(o) => outcome = Some(o),
        }
    } else if outcome.is_none() {
        outcome = poll_control_outcome(
            &mut sigs,
            &mut || caller_watch.as_ref().is_some_and(CallerWatch::poll_now),
            wall_deadline,
            idle_deadline,
        )
        .await;
    }
    drop(exec_err_afd);

    let defer_timers = !cfg.idle_timeout_explicit
        && !cfg.wall_timeout_explicit
        && cfg.lease_dir.is_none()
        && cfg.receipt_fd.is_none();
    let forensics_enabled = cfg.forensics == ForensicsMode::Auto && cfg.forensic_budget > 0.0;
    let forensic_base = probe::resolve_forensic_base(cfg.forensic_dir.as_deref());

    let mut wd = WatchdogState {
        check_initial_caller: caller_watch.is_some(),
        caller_interval: make_caller_interval(caller_watch.is_some() || defer_timers),
        check_initial_exit: true,
        timers: None,
        forensics_enabled,
        forensic_budget: cfg.forensic_budget,
        probe_gen: 0,
        active_probe: None,
        armed_probe: None,
        cleanup_confirmed: true,
        force_immediate_exit: false,
        stdout_afd: Some(stdout_afd_init),
        stderr_afd: Some(stderr_afd_init),
        sink,
        io_buf: [0u8; 16_384],
        prefer_stderr: false,
        idle_deadline,
        idle_dur,
        wall_deadline,
        wall_dur,
    };

    // Fast-path anchored observation (`waitid(WNOWAIT)`) skips timer allocation on fast exit.
    if outcome.is_none()
        && let Ok(Some(ws)) = anchor.observe()
    {
        outcome = Some(
            resolve_completion_against_control_plane(
                ws,
                wd.wall_deadline,
                wd.idle_deadline,
                caller_watch.as_ref(),
                &mut sigs,
            )
            .await,
        );
    }

    if outcome.is_none() {
        if !defer_timers {
            wd.timers = Some(wd.build_timers());
        }
        while outcome.is_none() {
            match poll_fn(|cx| wd.poll_step(cx, &mut sigs, 2, 4)).await {
                LoopEvent::Signal(sig) => outcome = Some(Outcome::Signal(sig)),
                LoopEvent::CallerTick => {
                    let was_initial = wd.check_initial_caller;
                    wd.check_initial_caller = false;
                    if let Some(sig) = sigs.try_poll_term().await {
                        outcome = Some(Outcome::Signal(sig));
                    } else if caller_watch.as_ref().is_some_and(CallerWatch::poll_now) {
                        outcome = Some(Outcome::CallerDied);
                    } else if !was_initial && wd.timers.is_none() {
                        wd.timers = Some(wd.build_timers());
                    }
                }
                LoopEvent::WallTimeout | LoopEvent::IdleTimeout => {
                    let candidate = if Instant::now() >= wd.wall_deadline {
                        Outcome::WallTimeout
                    } else {
                        Outcome::IdleTimeout
                    };
                    outcome = Some(
                        poll_control_outcome(
                            &mut sigs,
                            &mut || caller_watch.as_ref().is_some_and(CallerWatch::poll_now),
                            wd.wall_deadline,
                            wd.idle_deadline,
                        )
                        .await
                        .unwrap_or(candidate),
                    );
                }
                LoopEvent::SigChld => {
                    wd.check_initial_exit = false;
                    if let Ok(Some(ws)) = anchor.observe() {
                        outcome = Some(
                            resolve_completion_against_control_plane(
                                ws,
                                wd.wall_deadline,
                                wd.idle_deadline,
                                caller_watch.as_ref(),
                                &mut sigs,
                            )
                            .await,
                        );
                    }
                }
                LoopEvent::StartForensics(kind) => {
                    wd.probe_gen = wd.probe_gen.saturating_add(1);
                    let g = wd.probe_gen;
                    if let Some(ref probe) = wd.active_probe {
                        probe.refresh(g);
                        wd.armed_probe = Some((g, kind));
                    } else if let Ok(probe) = ActiveProbe::start(&forensic_base, child_pid, g) {
                        wd.active_probe = Some(probe);
                        wd.armed_probe = Some((g, kind));
                    } else if let Some(tm) = wd.timers.as_mut() {
                        tm.forensics_sleep = None;
                    }
                }
            }
        }
    }

    let final_outcome = outcome.expect("watchdog terminated with outcome");
    let kill_grace_dur = duration_from_validated_secs(cfg.kill_grace);

    // Stage 2: Single `ChildAnchor` teardown; returns `S = t_reaped` at actual reap consumption.
    let t_reaped = teardown_anchored_child(
        &mut anchor,
        final_outcome,
        kill_grace_dur,
        &mut wd,
        &mut sigs,
    )
    .await;

    // Stage 3: Single-Origin Settlement anchored strictly at `S = t_reaped`.
    let mut budget = SettlementBudget::from_origin(t_reaped);
    let is_completed = matches!(final_outcome, Outcome::Completed(_));

    // 1. Arm bulk cutoff BEFORE pipe drain, drain post-reap pipes & sink bulk (`S+50` Completed /
    //    `S+20` failed), and freeze sink immediately BEFORE slower probe/lease/HOME retirement.
    // First winner sticks through cleanup: mid-settle signal NEVER relabels outcome or exit code!
    let selected_exit_code = final_outcome.exit_code();
    let stats = drain_and_freeze_bulk(&mut wd, is_completed, &mut budget, &mut sigs).await;
    let elapsed_ms = t_go.elapsed().as_millis() as u64;

    // 2. Confirm post-reap group absence (`kill(-pgid, 0) == ESRCH`) within settlement envelope.
    if anchor.is_consumed() && !anchor.confirm_group_empty() && !budget.shortened {
        let esrch_cap = (t_reaped + POST_SIGKILL_CAP).min(budget.receipt_cutoff);
        sigs.poll_with_backoff(esrch_cap, || anchor.confirm_group_empty())
            .await;
    }
    let stop_confirmed = anchor.confirm_group_empty();
    if !stop_confirmed {
        wd.cleanup_confirmed = false;
        wd.force_immediate_exit = true;
    }

    // 3. Resolve single lazy forensics probe (matching timeout publishes; otherwise discard).
    let published_forensics = if let Some(p) = wd.active_probe.take() {
        let pub_gen = wd
            .armed_probe
            .take()
            .filter(|_| final_outcome.is_timeout())
            .map(|(g, _)| g);
        let dl = if pub_gen.is_some() {
            budget.probe_join.min(budget.receipt_cutoff)
        } else {
            budget.receipt_cutoff
        };
        let (res, sig) = p
            .finalize_cancellable(
                pub_gen,
                dl,
                [&mut sigs.term, &mut sigs.int, &mut sigs.hup, &mut sigs.quit],
            )
            .await;
        budget.note_sig(sig);
        if let ProbeCleanup::Unconfirmed(reason) = res.cleanup {
            wd.mark_unconfirmed(reason);
        }
        res.published
    } else {
        wd.armed_probe = None;
        None
    };

    // 4. Lease teardown & Clean HOME removal strictly after confirmed stop (bounded by `S+90 ms`).
    let mut retained_lease: Option<LeaseHandle> = None;
    let lease_rx = lease_handle.take().and_then(|lh| {
        if !budget.shortened && stop_confirmed {
            let rx = lh.dispatch_off_reactor_unlink();
            Some((lh, rx))
        } else {
            wd.mark_unconfirmed("lease cleanup unconfirmed or cancelled; retaining lock to exit");
            retained_lease = Some(lh);
            None
        }
    });
    let home_rx = match take_or_retain_clean_home(
        &mut prep.clean_home,
        stop_confirmed,
        budget.shortened,
        &mut wd.sink,
    ) {
        Ok(rx) => rx,
        Err(()) => {
            wd.cleanup_confirmed = false;
            wd.force_immediate_exit = true;
            None
        }
    };
    if let Some((lh, rx)) = lease_rx {
        let (ok, sig) = sigs.await_cleanup(rx, budget.receipt_cutoff).await;
        budget.note_sig(sig);
        if !ok {
            wd.mark_unconfirmed("lease cleanup unconfirmed or cancelled; retaining lock to exit");
            retained_lease = Some(lh);
        }
    }
    if let Some(rx) = home_rx {
        let (ok, sig) = sigs.await_cleanup(rx, budget.receipt_cutoff).await;
        budget.note_sig(sig);
        if !ok {
            wd.mark_unconfirmed("clean HOME removal unconfirmed or identity mismatched");
        }
    }

    if !is_completed {
        wd.sink.push_timeout_alert(format_outcome_alert(
            final_outcome.as_str(),
            selected_exit_code,
            elapsed_ms,
            published_forensics.as_deref(),
        ));
    }
    wd.sink.warn_if_incomplete();

    // 5. Receipt admission (`--receipt-fd N` only) strictly before `S + 90 ms`.
    let rcpt_payload = ReceiptPayload::from_stats(
        lease::SCHEMA_VERSION,
        final_outcome.as_str(),
        selected_exit_code,
        final_outcome.child_status(),
        final_outcome.signal_num(),
        Some(child_pid),
        elapsed_ms,
        &stats,
        wd.cleanup_confirmed,
    );
    if emit_receipt_fd(
        prep.receipt_fd.as_ref(),
        &rcpt_payload,
        &mut budget,
        &mut sigs,
        &mut wd.sink,
    )
    .await
    {
        wd.force_immediate_exit = true;
    }

    let force_exit = wd.force_immediate_exit || budget.shortened;
    finish_bounded_async(
        &mut wd.sink,
        &mut budget,
        retained_lease,
        None,
        selected_exit_code,
        force_exit,
        &mut sigs,
    )
    .await
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ffi::OsString;
    use std::os::fd::RawFd;
    use std::os::unix::process::CommandExt;
    use std::path::{Path, PathBuf};
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
    use std::task::{Context, Wake, Waker};

    struct CountingWaker(AtomicUsize);
    impl Wake for CountingWaker {
        fn wake(self: Arc<Self>) {
            self.0.fetch_add(1, Ordering::SeqCst);
        }
        fn wake_by_ref(self: &Arc<Self>) {
            self.0.fetch_add(1, Ordering::SeqCst);
        }
    }

    /// Non-blocking prefill helper: fills `fd` with `payload` (capped by `max_prefill`) without
    /// ever blocking the calling thread, then restores blocking mode on `fd`.
    fn prefill_pipe_nonblocking(fd: RawFd, payload: &[u8], max_prefill: Option<usize>) -> usize {
        os::set_nonblocking_private(fd, true).unwrap();
        let target = max_prefill.map_or(payload.len(), |cap| cap.min(payload.len()));
        let mut written = 0usize;
        while written < target {
            match os::write_raw(fd, &payload[written..target]) {
                Ok(0) => break,
                Ok(n) => written += n,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => panic!("prefill_pipe_nonblocking failed: {e}"),
            }
        }
        os::set_nonblocking_private(fd, false).unwrap();
        written
    }

    /// Bounded concurrent pipe writer: prefills non-blocking (never deadlocking on 512 B pipes),
    /// then feeds any remaining tail on a stop-bounded worker thread using `poll_writable`.
    struct BoundedPipeWriter {
        prefilled: usize,
        written: Arc<AtomicUsize>,
        stop: Arc<AtomicBool>,
        release_tail: Arc<(std::sync::Mutex<bool>, std::sync::Condvar)>,
        held_fd: Option<OwnedFd>,
        handle: Option<std::thread::JoinHandle<()>>,
    }

    impl BoundedPipeWriter {
        fn start(
            w_fd: OwnedFd,
            payload: Vec<u8>,
            max_prefill: Option<usize>,
            hold_tail: bool,
        ) -> Self {
            let prefilled = prefill_pipe_nonblocking(w_fd.as_raw_fd(), &payload, max_prefill);
            let written = Arc::new(AtomicUsize::new(prefilled));
            let stop = Arc::new(AtomicBool::new(false));
            let release_tail =
                Arc::new((std::sync::Mutex::new(!hold_tail), std::sync::Condvar::new()));
            if prefilled >= payload.len() {
                return Self {
                    prefilled,
                    written,
                    stop,
                    release_tail,
                    held_fd: Some(w_fd),
                    handle: None,
                };
            }
            os::set_nonblocking_private(w_fd.as_raw_fd(), true).unwrap();
            let (written_c, stop_c, rel_c) = (
                Arc::clone(&written),
                Arc::clone(&stop),
                Arc::clone(&release_tail),
            );
            let handle = std::thread::spawn(move || {
                let mut off = prefilled;
                {
                    let mut go = rel_c.0.lock().unwrap();
                    while !*go && !stop_c.load(Ordering::SeqCst) {
                        let (g, _) = rel_c.1.wait_timeout(go, Duration::from_millis(5)).unwrap();
                        go = g;
                    }
                }
                while off < payload.len() && !stop_c.load(Ordering::SeqCst) {
                    match os::poll_writable(w_fd.as_raw_fd(), 5) {
                        Ok(os::PollWrite::Ready) => {
                            match os::write_raw(w_fd.as_raw_fd(), &payload[off..]) {
                                Ok(0) => break,
                                Ok(n) => {
                                    off += n;
                                    written_c.store(off, Ordering::SeqCst);
                                }
                                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {}
                                Err(_) => break,
                            }
                        }
                        Ok(os::PollWrite::Timeout) => {}
                        Ok(os::PollWrite::Hangup) | Err(_) => break,
                    }
                }
                drop(w_fd);
            });
            Self {
                prefilled,
                written,
                stop,
                release_tail,
                held_fd: None,
                handle: Some(handle),
            }
        }

        fn prefilled(&self) -> usize {
            self.prefilled
        }

        fn release_tail(&self) {
            *self.release_tail.0.lock().unwrap() = true;
            self.release_tail.1.notify_all();
        }

        fn wait_written_gt(&self, threshold: usize, timeout: Duration) -> bool {
            let dl = std::time::Instant::now() + timeout;
            while std::time::Instant::now() < dl {
                if self.written.load(Ordering::SeqCst) > threshold {
                    return true;
                }
                std::thread::sleep(Duration::from_millis(1));
            }
            self.written.load(Ordering::SeqCst) > threshold
        }

        fn stop_and_join(&mut self) {
            self.stop.store(true, Ordering::SeqCst);
            self.release_tail.1.notify_all();
            drop(self.held_fd.take());
            if let Some(h) = self.handle.take() {
                let _ = h.join();
            }
        }
    }

    impl Drop for BoundedPipeWriter {
        fn drop(&mut self) {
            self.stop_and_join();
        }
    }

    /// Bounded concurrent pipe drainer: continuously drains a sink output pipe read end so
    /// `drain_to_completion_for_test` never deadlocks on 512 B pressured host pipes.
    struct BoundedPipeDrainer {
        stop: Arc<AtomicBool>,
        eof: Arc<AtomicBool>,
        handle: Option<std::thread::JoinHandle<Vec<u8>>>,
    }

    impl BoundedPipeDrainer {
        fn start(r_fd: OwnedFd) -> Self {
            os::set_nonblocking_private(r_fd.as_raw_fd(), true).unwrap();
            let stop = Arc::new(AtomicBool::new(false));
            let eof = Arc::new(AtomicBool::new(false));
            let (stop_c, eof_c) = (Arc::clone(&stop), Arc::clone(&eof));
            let handle = std::thread::spawn(move || {
                let mut acc = Vec::new();
                let mut buf = [0u8; 4096];
                loop {
                    let mut saw_eof = false;
                    loop {
                        match os::read_raw(r_fd.as_raw_fd(), &mut buf) {
                            Ok(0) => {
                                saw_eof = true;
                                break;
                            }
                            Ok(n) => acc.extend_from_slice(&buf[..n]),
                            Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                            Err(_) => {
                                saw_eof = true;
                                break;
                            }
                        }
                    }
                    if saw_eof {
                        eof_c.store(true, Ordering::SeqCst);
                        break;
                    }
                    if stop_c.load(Ordering::SeqCst) {
                        break;
                    }
                    let _ = os::poll_readable(r_fd.as_raw_fd(), 5);
                }
                drop(r_fd);
                acc
            });
            Self {
                stop,
                eof,
                handle: Some(handle),
            }
        }

        fn finish(mut self) -> Vec<u8> {
            let dl = std::time::Instant::now() + Duration::from_secs(1);
            while !self.eof.load(Ordering::SeqCst) && std::time::Instant::now() < dl {
                std::thread::sleep(Duration::from_millis(1));
            }
            self.stop.store(true, Ordering::SeqCst);
            self.handle
                .take()
                .map(|h| h.join().unwrap_or_default())
                .unwrap_or_default()
        }
    }

    impl Drop for BoundedPipeDrainer {
        fn drop(&mut self) {
            self.stop.store(true, Ordering::SeqCst);
            if let Some(h) = self.handle.take() {
                let _ = h.join();
            }
        }
    }

    fn make_test_wd(
        sink: SinkController,
        stdout_afd: Option<AsyncFd<OwnedFd>>,
        stderr_afd: Option<AsyncFd<OwnedFd>>,
        idle_dl: Instant,
        wall_dl: Instant,
    ) -> WatchdogState {
        let mut wd = WatchdogState {
            check_initial_caller: false,
            caller_interval: None,
            check_initial_exit: false,
            timers: None,
            forensics_enabled: false,
            forensic_budget: 0.0,
            probe_gen: 0,
            active_probe: None,
            armed_probe: None,
            cleanup_confirmed: true,
            force_immediate_exit: false,
            stdout_afd,
            stderr_afd,
            sink,
            io_buf: [0u8; 16_384],
            prefer_stderr: false,
            idle_deadline: idle_dl,
            idle_dur: Duration::from_secs(2),
            wall_deadline: wall_dl,
            wall_dur: Duration::from_secs(5),
        };
        wd.timers = Some(wd.build_timers());
        wd
    }

    fn poll_step_ignoring_sibling_sigchld(
        wd: &mut WatchdogState,
        cx: &mut Context<'_>,
        sigs: &mut SignalSet,
        cap_dual: usize,
        cap_single: usize,
    ) -> Poll<LoopEvent> {
        loop {
            let r = wd.poll_step(cx, sigs, cap_dual, cap_single);
            if r != Poll::Ready(LoopEvent::SigChld) {
                return r;
            }
        }
    }

    #[test]
    fn pre_gate_cancel_and_post_g_checkpoint3_oracles() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let mut stuck_child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .spawn()
            .unwrap();
        let cpid = stuck_child.id() as i32;
        let (exec_r, _exec_w) = os::pipe_cloexec().unwrap();
        os::set_nonblocking_private(exec_r.as_raw_fd(), true).unwrap();

        let dead_caller = CallerWatch::ppid_fallback(999_999);
        let pre = rt.block_on(async {
            let afd = os::register_async_fd(exec_r).unwrap();
            let mut sigs = SignalSet::install();
            let mut buf = [0u8; 4];
            let mut filled = 0usize;
            wait_pre_gate_pgid_ready(
                cpid,
                &afd,
                &mut buf,
                &mut filled,
                Instant::now() + Duration::from_secs(5),
                Some(&dead_caller),
                &mut sigs,
                |_pid| Ok(os::getpid()),
            )
            .await
        });
        assert_eq!(pre, PreGateOutcome::CallerDied);
        let mut anchor = ChildAnchor::new(cpid, false);
        assert!(
            anchor
                .terminate_and_reap_sync(Duration::ZERO, Duration::from_millis(500))
                .1
        );
        let _ = stuck_child.try_wait();

        for flip_dead in [true, false] {
            let (eof_r, eof_w) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(eof_r.as_raw_fd(), true).unwrap();
            drop(eof_w);
            let caller_dead = Arc::new(AtomicBool::new(false));
            let hits = Arc::new(AtomicUsize::new(0));
            let cd = Arc::clone(&caller_dead);
            let bh = Arc::clone(&hits);
            let cb = move |filled: usize, _: [u8; 4]| {
                assert_eq!(filled, 0);
                bh.fetch_add(1, Ordering::SeqCst);
                if flip_dead {
                    cd.store(true, Ordering::SeqCst);
                }
            };
            let hs = rt.block_on(async {
                let afd = os::register_async_fd(eof_r).unwrap();
                let mut sigs = SignalSet::install();
                let mut buf = [0u8; 4];
                let mut filled = 0usize;
                let future = Instant::now() + Duration::from_secs(5);
                await_exec_err_handshake_with(
                    &afd,
                    &mut buf,
                    &mut filled,
                    future,
                    future,
                    || caller_dead.load(Ordering::SeqCst),
                    &mut sigs,
                    Some(&cb),
                )
                .await
            });
            assert_eq!(hits.load(Ordering::SeqCst), 1);
            assert_eq!(
                hs,
                if flip_dead {
                    ExecHandshake::Cancelled(Outcome::CallerDied)
                } else {
                    ExecHandshake::Started
                }
            );

            let (err_r, err_w) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(err_r.as_raw_fd(), true).unwrap();
            os::write_all_raw(err_w.as_raw_fd(), &(libc::ENOENT as i32).to_ne_bytes()).unwrap();
            drop(err_w);
            let caller_dead2 = Arc::new(AtomicBool::new(false));
            let hits2 = Arc::new(AtomicUsize::new(0));
            let cd2 = Arc::clone(&caller_dead2);
            let bh2 = Arc::clone(&hits2);
            let cb2 = move |filled: usize, bytes: [u8; 4]| {
                assert_eq!(filled, 4);
                assert_eq!(i32::from_ne_bytes(bytes), libc::ENOENT);
                bh2.fetch_add(1, Ordering::SeqCst);
                if flip_dead {
                    cd2.store(true, Ordering::SeqCst);
                }
            };
            let hs_err = rt.block_on(async {
                let afd = os::register_async_fd(err_r).unwrap();
                let mut sigs = SignalSet::install();
                let mut buf = [0u8; 4];
                let mut filled = 0usize;
                let future = Instant::now() + Duration::from_secs(5);
                await_exec_err_handshake_with(
                    &afd,
                    &mut buf,
                    &mut filled,
                    future,
                    future,
                    || caller_dead2.load(Ordering::SeqCst),
                    &mut sigs,
                    Some(&cb2),
                )
                .await
            });
            assert_eq!(hits2.load(Ordering::SeqCst), 1);
            assert_eq!(
                hs_err,
                if flip_dead {
                    ExecHandshake::Cancelled(Outcome::CallerDied)
                } else {
                    ExecHandshake::ExecError(libc::ENOENT)
                }
            );
        }
    }

    #[test]
    fn register_failure_fails_closed_with_anchored_reap_and_grandchild_cleanup() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hx-reg-fail-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();

        for fail_step in [0usize, 1, 2] {
            let marker = dir.join(format!("pathb_{fail_step}.marker"));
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
            let cpid = child.id() as i32;
            let mut grant = GateGrant::new(Some(OwnedFd::from(child.stdin.take().unwrap())));
            let mut anchor = ChildAnchor::new(cpid, false);
            let (exec_r, _exec_w) = os::pipe_cloexec().unwrap();
            let (so_r, _so_w) = os::pipe_cloexec().unwrap();
            let (se_r, _se_w) = os::pipe_cloexec().unwrap();
            for fd in [exec_r.as_raw_fd(), so_r.as_raw_fd(), se_r.as_raw_fd()] {
                os::set_nonblocking_private(fd, true).unwrap();
            }
            let mut call_idx = 0usize;
            let res = rt.block_on(async {
                register_all_fds(Some(exec_r), so_r, se_r, |fd| {
                    let idx = call_idx;
                    call_idx += 1;
                    if idx == fail_step {
                        Err(io::Error::other(format!("injected fail at step {idx}")))
                    } else {
                        os::register_async_fd(fd)
                    }
                })
            });
            assert!(res.is_err());
            grant.deny();
            assert!(
                anchor
                    .terminate_and_reap_sync(Duration::ZERO, Duration::from_millis(500))
                    .1
            );
            assert!(anchor.is_consumed());
            assert!(!marker.exists());
            let _ = child.try_wait();
        }

        // Zombie leader + live pipe-holding grandchild stays anchored until grandchild killed!
        {
            let (hold_r, hold_w) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(hold_r.as_raw_fd(), true).unwrap();
            let mut child = std::process::Command::new("/bin/sh")
                .args(["-c", "/bin/sleep 30 & exit 0"])
                .stdout(std::process::Stdio::from(hold_w))
                .stderr(std::process::Stdio::null())
                .process_group(0)
                .spawn()
                .unwrap();
            let cpid = child.id() as i32;
            let mut anchor = ChildAnchor::new(cpid, true);
            let dl = std::time::Instant::now() + Duration::from_secs(2);
            while std::time::Instant::now() < dl && anchor.observe().ok().flatten().is_none() {
                std::thread::sleep(Duration::from_millis(5));
            }
            assert!(anchor.observe().unwrap().is_some());
            assert!(!anchor.is_consumed(), "WNOWAIT must keep zombie anchored");
            assert!(
                anchor
                    .terminate_and_reap_sync(Duration::ZERO, Duration::from_millis(500))
                    .1
            );
            assert_eq!(
                anchor.signal(libc::SIGTERM).unwrap_err().raw_os_error(),
                Some(libc::ESRCH)
            );
            let mut pbuf = [0u8; 8];
            let eof_dl = std::time::Instant::now() + Duration::from_millis(500);
            let mut saw_eof = false;
            while std::time::Instant::now() < eof_dl {
                if matches!(os::read_raw(hold_r.as_raw_fd(), &mut pbuf), Ok(0)) {
                    saw_eof = true;
                    break;
                }
                std::thread::sleep(Duration::from_millis(2));
            }
            assert!(saw_eof);
            drop(hold_r);
            let _ = child.try_wait();
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn control_plane_precedence_and_due_before_read_credit() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let now = Instant::now();
        let dl_60ms = now + Duration::from_millis(60);
        assert_eq!(
            dl_60ms.duration_since(compute_single_forensics_fire_at(
                dl_60ms,
                Duration::from_millis(60),
                2.0
            )),
            Duration::from_millis(30)
        );
        let dl_10s = now + Duration::from_secs(10);
        assert_eq!(
            dl_10s.duration_since(compute_single_forensics_fire_at(
                dl_10s,
                Duration::from_secs(10),
                2.0
            )),
            Duration::from_millis(250)
        );

        rt.block_on(async {
            let mut sigs = SignalSet::install();
            let future = Instant::now() + Duration::from_secs(10);
            let past = Instant::now() - Duration::from_millis(5);
            let dead_caller = CallerWatch::ppid_fallback(999_999);

            assert_eq!(
                resolve_completion_against_control_plane(
                    WaitStatus::Exited(0),
                    past,
                    past,
                    Some(&dead_caller),
                    &mut sigs
                )
                .await
                .exit_code(),
                129
            );
            assert_eq!(
                resolve_completion_against_control_plane(
                    WaitStatus::Exited(0),
                    past,
                    past,
                    None,
                    &mut sigs
                )
                .await
                .exit_code(),
                125
            );
            assert_eq!(
                resolve_completion_against_control_plane(
                    WaitStatus::Exited(0),
                    future,
                    past,
                    None,
                    &mut sigs
                )
                .await
                .exit_code(),
                124
            );
            assert_eq!(
                resolve_completion_against_control_plane(
                    WaitStatus::Exited(0),
                    future,
                    future,
                    None,
                    &mut sigs
                )
                .await
                .exit_code(),
                0
            );

            // Due Idle with primed readable stdout MUST fire IdleTimeout (124) with 0 bytes read!
            {
                let (r_p, w_p) = os::pipe_cloexec().unwrap();
                os::set_nonblocking_private(r_p.as_raw_fd(), true).unwrap();
                os::write_all_raw(w_p.as_raw_fd(), b"late-bytes\n").unwrap();
                let out_afd = Some(os::register_async_fd(r_p).unwrap());
                out_afd
                    .as_ref()
                    .unwrap()
                    .readable()
                    .await
                    .unwrap()
                    .retain_ready();
                let (ro, wo) = os::pipe_cloexec().unwrap();
                let (re, we) = os::pipe_cloexec().unwrap();
                let sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());
                let mut wd = make_test_wd(
                    sink,
                    out_afd,
                    None,
                    Instant::now() - Duration::from_millis(5),
                    Instant::now() + Duration::from_secs(5),
                );
                let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
                let waker = Waker::from(Arc::clone(&cw));
                let mut cx = Context::from_waker(&waker);
                assert_eq!(
                    poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 2, 4),
                    Poll::Ready(LoopEvent::IdleTimeout)
                );
                assert_eq!(
                    wd.sink.stats().stdout_bytes,
                    0,
                    "due IdleTimeout must fire BEFORE read credit"
                );
                drop(wd);
                drop((w_p, ro, wo, re, we));
            }

            // Active idle + cap=1 reads one bounded chunk (<= 16 KiB), advances idle, self-wakes,
            // then Wall beats retained bytes — safe on both roomy and 512 B pressured host pipes!
            {
                let (r_p, w_p) = os::pipe_cloexec().unwrap();
                os::set_nonblocking_private(r_p.as_raw_fd(), true).unwrap();
                let mut writer = BoundedPipeWriter::start(w_p, vec![b'Y'; 32 * 1024], None, false);
                let prefilled = writer.prefilled();
                assert!(prefilled > 0, "pipe prefill must commit at least 1 byte");
                let out_afd = Some(os::register_async_fd(r_p).unwrap());
                out_afd
                    .as_ref()
                    .unwrap()
                    .readable()
                    .await
                    .unwrap()
                    .retain_ready();
                let (ro, wo) = os::pipe_cloexec().unwrap();
                let (re, we) = os::pipe_cloexec().unwrap();
                let out_drainer = BoundedPipeDrainer::start(ro);
                let err_drainer = BoundedPipeDrainer::start(re);
                let sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());
                let orig_idle = Instant::now() + Duration::from_secs(1);
                let mut wd = make_test_wd(
                    sink,
                    out_afd,
                    None,
                    orig_idle,
                    Instant::now() + Duration::from_secs(5),
                );
                let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
                let waker = Waker::from(Arc::clone(&cw));
                let mut cx = Context::from_waker(&waker);

                assert_eq!(
                    poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 1, 1),
                    Poll::Pending
                );
                let first_read = wd.sink.stats().stdout_bytes as usize;
                if prefilled >= 16_384 {
                    assert_eq!(first_read, 16_384);
                } else {
                    assert!(
                        first_read >= prefilled && first_read <= 16_384 && first_read < 32 * 1024,
                        "pressured pipe first read out of range: first_read={first_read}, prefilled={prefilled}"
                    );
                }
                assert!(wd.idle_deadline > orig_idle + Duration::from_millis(500));
                assert!(cw.0.load(Ordering::SeqCst) >= 1);

                // Ensure retained bytes are still present on the pipe before Wall fires.
                if prefilled <= first_read {
                    assert!(
                        writer.wait_written_gt(first_read, Duration::from_secs(1)),
                        "bounded writer must deliver retained tail bytes before Wall check"
                    );
                }
                wd.wall_deadline = Instant::now() - Duration::from_millis(2);
                assert_eq!(
                    poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 1, 1),
                    Poll::Ready(LoopEvent::WallTimeout)
                );
                assert_eq!(
                    wd.sink.stats().stdout_bytes as usize,
                    first_read,
                    "due WallTimeout must beat retained bytes without reading more"
                );
                assert!(wd.sink.drain_to_completion_for_test(Duration::from_secs(1)));
                assert!(
                    wd.sink
                        .wait_worker_finished_for_test(Duration::from_secs(1))
                );
                drop(wd);
                drop((wo, we));
                writer.stop_and_join();
                assert_eq!(out_drainer.finish(), vec![b'Y'; first_read]);
                assert!(err_drainer.finish().is_empty());
            }

            // Explicit 512 B pressured-pipe control: caps initial source prefill to 512 B and
            // fills destination pipe to measured capacity minus 512 B (restoring blocking mode)
            // before starting concurrent drainer, proving zero deadlock and exact retention.
            {
                let (r_p, w_p) = os::pipe_cloexec().unwrap();
                os::set_nonblocking_private(r_p.as_raw_fd(), true).unwrap();
                let mut writer =
                    BoundedPipeWriter::start(w_p, vec![b'P'; 32 * 1024], Some(512), true);
                assert_eq!(writer.prefilled(), 512);
                let out_afd = Some(os::register_async_fd(r_p).unwrap());
                out_afd
                    .as_ref()
                    .unwrap()
                    .readable()
                    .await
                    .unwrap()
                    .retain_ready();

                // Measure destination pipe capacity via non-blocking fill, drain 512 B so only
                // 512 B of headroom remains, restore blocking mode, then attach concurrent drainer.
                let (ro, wo) = os::pipe_cloexec().unwrap();
                let (re, we) = os::pipe_cloexec().unwrap();
                let pad_probe = vec![b'Z'; 256 * 1024];
                let dest_cap = prefill_pipe_nonblocking(wo.as_raw_fd(), &pad_probe, None);
                assert!(dest_cap >= 512, "destination pipe capacity {dest_cap} < 512 B");
                let mut tmp = [0u8; 512];
                let mut drained_init = 0usize;
                while drained_init < 512 {
                    drained_init += os::read_raw(ro.as_raw_fd(), &mut tmp[drained_init..]).unwrap();
                }
                let expected_pad = dest_cap - drained_init;
                let out_drainer = BoundedPipeDrainer::start(ro);
                let err_drainer = BoundedPipeDrainer::start(re);

                let sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());
                let orig_idle = Instant::now() + Duration::from_secs(1);
                let mut wd = make_test_wd(
                    sink,
                    out_afd,
                    None,
                    orig_idle,
                    Instant::now() + Duration::from_secs(5),
                );
                let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
                let waker = Waker::from(Arc::clone(&cw));
                let mut cx = Context::from_waker(&waker);

                assert_eq!(
                    poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 1, 1),
                    Poll::Pending
                );
                assert_eq!(wd.sink.stats().stdout_bytes, 512);
                assert!(wd.idle_deadline > orig_idle + Duration::from_millis(500));
                assert!(cw.0.load(Ordering::SeqCst) >= 1);

                // Release tail into source pipe and confirm Wall beats the retained bytes.
                writer.release_tail();
                assert!(writer.wait_written_gt(512, Duration::from_secs(1)));
                wd.stdout_afd
                    .as_ref()
                    .unwrap()
                    .readable()
                    .await
                    .unwrap()
                    .retain_ready();
                wd.wall_deadline = Instant::now() - Duration::from_millis(2);
                assert_eq!(
                    poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 1, 1),
                    Poll::Ready(LoopEvent::WallTimeout)
                );
                assert_eq!(wd.sink.stats().stdout_bytes, 512);
                assert!(wd.sink.drain_to_completion_for_test(Duration::from_secs(1)));
                assert!(
                    wd.sink
                        .wait_worker_finished_for_test(Duration::from_secs(1))
                );
                drop(wd);
                drop((wo, we));
                writer.stop_and_join();
                let drained = out_drainer.finish();
                assert_eq!(drained.len(), expected_pad + 512);
                assert_eq!(&drained[expected_pad..], &[b'P'; 512]);
                assert!(err_drainer.finish().is_empty());
            }
        });
    }

    #[test]
    fn idle_reset_invalidates_idle_generation_while_reusing_single_probe() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hx-wd-probe-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        rt.block_on(async {
            let mut sigs = SignalSet::install();
            let (r_p, w_p) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(r_p.as_raw_fd(), true).unwrap();
            os::write_all_raw(w_p.as_raw_fd(), b"heartbeat\n").unwrap();
            let out_afd = Some(os::register_async_fd(r_p).unwrap());
            out_afd
                .as_ref()
                .unwrap()
                .readable()
                .await
                .unwrap()
                .retain_ready();
            let (ro, wo) = os::pipe_cloexec().unwrap();
            let (re, we) = os::pipe_cloexec().unwrap();
            let out_drainer = BoundedPipeDrainer::start(ro);
            let err_drainer = BoundedPipeDrainer::start(re);
            let sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());
            let mut wd = make_test_wd(
                sink,
                out_afd,
                None,
                Instant::now() + Duration::from_secs(1),
                Instant::now() + Duration::from_secs(5),
            );
            wd.forensics_enabled = true;
            wd.forensic_budget = 0.25;
            wd.probe_gen = 1;
            wd.active_probe = Some(ActiveProbe::start(&dir, 999_999, 1).unwrap());
            wd.armed_probe = Some((1, ProbeKind::Idle));

            let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
            let waker = Waker::from(Arc::clone(&cw));
            let mut cx = Context::from_waker(&waker);
            assert_eq!(
                poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 2, 4),
                Poll::Pending
            );
            assert_eq!(
                wd.armed_probe, None,
                "idle reset must disarm idle generation"
            );
            let probe = wd
                .active_probe
                .take()
                .expect("single hx-probe handle must remain reusable");
            let (out, _) = probe
                .finalize_cancellable(
                    Some(1),
                    Instant::now() + Duration::from_millis(300),
                    [&mut sigs.term, &mut sigs.int, &mut sigs.hup, &mut sigs.quit],
                )
                .await;
            assert_eq!(out.published, None, "stale gen 1 must not publish");
            assert_eq!(out.cleanup, ProbeCleanup::Confirmed);
            assert!(wd.sink.drain_to_completion_for_test(Duration::from_secs(1)));
            assert!(
                wd.sink
                    .wait_worker_finished_for_test(Duration::from_secs(1))
            );
            drop(wd);
            drop((w_p, wo, we));
            assert_eq!(out_drainer.finish(), b"heartbeat\n");
            assert!(err_drainer.finish().is_empty());
        });
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 0);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn mid_settle_signal_shortens_without_relabeling() {
        if let Ok(mode) = std::env::var("HX_SETTLE_SIGNAL_CHILD_MODE") {
            let err_path = std::env::var("HX_SETTLE_SIGNAL_ERR_FILE").unwrap();
            let err_fd = os::open_raw_nofollow(
                Path::new(&err_path),
                libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
                0o600,
            )
            .unwrap();
            let devnull = os::open_devnull_ro().unwrap();

            os::block_wrapper_signals();
            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_io()
                .enable_time()
                .build()
                .unwrap();
            let rc = rt.block_on(async {
                let mut sigs = SignalSet::install();
                let mut sink =
                    SinkController::with_fds(40, devnull.as_raw_fd(), err_fd.as_raw_fd());
                if mode == "blocked" {
                    let entered = Arc::new(std::sync::Barrier::new(2));
                    let e_c = Arc::clone(&entered);
                    sink.set_test_before_write(Arc::new(move |_| {
                        e_c.wait();
                        std::thread::sleep(Duration::from_secs(30));
                    }));
                    sink.warn("blocked-warning");
                    entered.wait();
                    let self_pid = os::getpid();
                    sink.set_test_on_finish_first_pending(Arc::new(move || {
                        let _ = os::kill_child(self_pid, libc::SIGTERM);
                    }));
                } else {
                    sink.warn("writable-warning");
                }
                let mut budget = SettlementBudget::from_origin(Instant::now());
                finish_bounded_async(&mut sink, &mut budget, None, None, 7, false, &mut sigs).await
            });
            os::exit_immediate(rc);
        }

        let dir = std::env::temp_dir().join(format!("hx-settle-sig-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let exe = std::env::current_exe().unwrap();

        let err_blocked = dir.join("blocked_err.log");
        let t0 = std::time::Instant::now();
        let st_b = std::process::Command::new(&exe)
            .args([
                "--exact",
                "supervisor::tests::mid_settle_signal_shortens_without_relabeling",
                "--nocapture",
            ])
            .env("HX_SETTLE_SIGNAL_CHILD_MODE", "blocked")
            .env("HX_SETTLE_SIGNAL_ERR_FILE", &err_blocked)
            .status()
            .unwrap();
        assert_eq!(st_b.code(), Some(7));
        assert!(t0.elapsed() <= Duration::from_millis(250));

        let err_ok = dir.join("writable_err.log");
        let st_w = std::process::Command::new(&exe)
            .args([
                "--exact",
                "supervisor::tests::mid_settle_signal_shortens_without_relabeling",
                "--nocapture",
            ])
            .env("HX_SETTLE_SIGNAL_CHILD_MODE", "writable")
            .env("HX_SETTLE_SIGNAL_ERR_FILE", &err_ok)
            .status()
            .unwrap();
        assert_eq!(st_w.code(), Some(7));
        assert!(
            std::fs::read_to_string(&err_ok)
                .unwrap()
                .contains("writable-warning")
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn lease_abort_preserves_latched_caller_died_without_relabeling_or_exec() {
        if let Ok(dir_str) = std::env::var("HX_LEASE_ABORT_DIR") {
            let dir = PathBuf::from(dir_str);
            let marker = dir.join("exec.marker");
            let ldir = dir.join("leases");
            let clean_home_dir = dir.join("clean_home");
            std::fs::create_dir_all(&ldir).unwrap();
            std::fs::create_dir_all(&clean_home_dir).unwrap();
            let err_path = dir.join("stderr.log");
            let err_fd = os::open_raw_nofollow(
                &err_path,
                libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
                0o600,
            )
            .unwrap();
            let devnull = os::open_devnull_ro().unwrap();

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
            let cpid = child.id() as i32;
            let mut grant = GateGrant::new(Some(OwnedFd::from(child.stdin.take().unwrap())));
            let mut anchor = ChildAnchor::new(cpid, false);

            os::block_wrapper_signals();
            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_io()
                .enable_time()
                .build()
                .unwrap();
            let rc = rt.block_on(async {
                let mut sigs = SignalSet::install();
                let mut sink =
                    SinkController::with_fds(40, devnull.as_raw_fd(), err_fd.as_raw_fd());
                let pending = lease::spawn_lease_stager(
                    ldir.clone(),
                    os::getpid(),
                    cpid,
                    vec![OsString::from("/bin/sh")],
                );
                let mut clean_home = CleanHomeGuard::from_path_for_test(clean_home_dir.clone());
                let _ = os::kill_child(os::getpid(), libc::SIGTERM);
                abort_and_settle(
                    &mut anchor,
                    &mut grant,
                    &mut clean_home,
                    AbortSpec::new(
                        EXIT_CALLER_DIED,
                        "caller_died",
                        None,
                        Some("caller died during lease staging; exit_code=129".to_owned()),
                    )
                    .with_lease(Some(pending), None),
                    None,
                    &mut sink,
                    &mut sigs,
                )
                .await
            });
            os::exit_immediate(rc);
        }

        let exe = std::env::current_exe().unwrap();
        let dir = std::env::temp_dir().join(format!("hx-lease-abort-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let st = std::process::Command::new(&exe)
            .args(["--exact", "supervisor::tests::lease_abort_preserves_latched_caller_died_without_relabeling_or_exec", "--nocapture"])
            .env("HX_LEASE_ABORT_DIR", &dir)
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(129));
        assert!(
            std::fs::read_to_string(dir.join("stderr.log"))
                .unwrap()
                .contains("exit_code=129")
        );
        assert!(!dir.join("exec.marker").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn credit_aware_read_seam_pauses_only_full_lane() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        rt.block_on(async {
            let mut sigs = SignalSet::install();
            let (r_out_p, w_out_p) = os::pipe_cloexec().unwrap();
            let (r_err_p, w_err_p) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(r_out_p.as_raw_fd(), true).unwrap();
            os::set_nonblocking_private(r_err_p.as_raw_fd(), true).unwrap();
            os::write_all_raw(w_out_p.as_raw_fd(), b"STDOUT_HOLD").unwrap();
            os::write_all_raw(w_err_p.as_raw_fd(), b"STDERR_PASS").unwrap();

            let out_afd = Some(os::register_async_fd(r_out_p).unwrap());
            let err_afd = Some(os::register_async_fd(r_err_p).unwrap());
            out_afd
                .as_ref()
                .unwrap()
                .readable()
                .await
                .unwrap()
                .retain_ready();
            err_afd
                .as_ref()
                .unwrap()
                .readable()
                .await
                .unwrap()
                .retain_ready();

            let (ro, wo) = os::pipe_cloexec().unwrap();
            let (re, we) = os::pipe_cloexec().unwrap();
            let out_drainer = BoundedPipeDrainer::start(ro);
            let err_drainer = BoundedPipeDrainer::start(re);
            let mut sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());
            sink.set_test_pause_stdout_credit(true);

            let mut wd = make_test_wd(
                sink,
                out_afd,
                err_afd,
                Instant::now() + Duration::from_secs(2),
                Instant::now() + Duration::from_secs(5),
            );
            let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
            let waker = Waker::from(Arc::clone(&cw));
            let mut cx = Context::from_waker(&waker);

            assert_eq!(
                poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 2, 4),
                Poll::Pending
            );
            assert_eq!(wd.sink.stats().stdout_bytes, 0);
            assert_eq!(wd.sink.stats().stderr_bytes, 11);

            wd.sink.set_test_pause_stdout_credit(false);
            let _ = poll_step_ignoring_sibling_sigchld(&mut wd, &mut cx, &mut sigs, 2, 4);
            assert_eq!(wd.sink.stats().stdout_bytes, 11);
            assert!(wd.sink.drain_to_completion_for_test(Duration::from_secs(1)));
            assert!(
                wd.sink
                    .wait_worker_finished_for_test(Duration::from_secs(1))
            );
            drop(wd);
            drop((w_out_p, w_err_p, wo, we));
            assert_eq!(out_drainer.finish(), b"STDOUT_HOLD");
            assert_eq!(err_drainer.finish(), b"STDERR_PASS");
        });
    }

    #[test]
    fn prep_fuse_expiry_and_gate_grant_never_grant_latch() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hx-prep-fuse-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let marker = dir.join("never_exec.marker");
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
        let cpid = child.id() as i32;
        let mut grant = GateGrant::new(Some(OwnedFd::from(child.stdin.take().unwrap())));
        let mut anchor = ChildAnchor::new(cpid, true);

        let expired = Instant::now() - Duration::from_millis(5);
        let (r1, r2) = rt.block_on(async {
            let mut sigs = SignalSet::install();
            let a = grant.try_grant(&mut anchor, expired, None, &mut sigs).await;
            let b = grant
                .try_grant(
                    &mut anchor,
                    Instant::now() + Duration::from_secs(5),
                    None,
                    &mut sigs,
                )
                .await;
            (a, b)
        });
        assert!(matches!(r1, Err((126, "prep_timeout", None, _))));
        assert!(matches!(r2, Err((126, "prep_error", None, _))));
        assert!(
            anchor
                .terminate_and_reap_sync(Duration::ZERO, Duration::from_millis(500))
                .1
        );
        assert!(!marker.exists());
        let _ = child.try_wait();
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn pending_sigterm_before_direct_spawn_aborts_without_workload() {
        if let Ok(dir_str) = std::env::var("HX_TEST_PRE_SPAWN_TERM_DIR") {
            let dir = PathBuf::from(dir_str);
            let marker = dir.join("ran.marker");
            os::block_wrapper_signals();
            let token = SingleThreadedToken::acquire_once();
            os::raise_self_signal_for_test(libc::SIGTERM);
            let cfg = ExecConfig {
                idle_timeout: 5.0,
                wall_timeout: 5.0,
                idle_timeout_explicit: true,
                wall_timeout_explicit: true,
                kill_grace: 0.1,
                env_mode: EnvMode::Baseline,
                allow_env: vec![],
                set_env: vec![],
                clean_path: None,
                cwd: None,
                tail_lines: 40,
                forensics: ForensicsMode::Off,
                forensic_dir: None,
                forensic_budget: 0.0,
                lease_dir: None,
                receipt_fd: None,
                no_parent_watch: true,
                expected_ppid: None,
                command: vec![
                    OsString::from("/bin/sh"),
                    OsString::from("-c"),
                    OsString::from(format!("touch '{}'", marker.display())),
                ],
            };
            let rc = run_exec(cfg, os::getppid(), token);
            os::exit_immediate(rc);
        }

        let exe = std::env::current_exe().unwrap();
        let dir = std::env::temp_dir().join(format!("hx-pre-term-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let st = std::process::Command::new(&exe)
            .args([
                "--exact",
                "supervisor::tests::pending_sigterm_before_direct_spawn_aborts_without_workload",
                "--test-threads=1",
                "--nocapture",
            ])
            .env("HX_TEST_PRE_SPAWN_TERM_DIR", &dir)
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(128 + libc::SIGTERM));
        assert!(!dir.join("ran.marker").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn delayed_gated_setup_before_setsid_expires_prep_fuse_126_without_exec() {
        if let Ok(dir_str) = std::env::var("HX_TEST_PRE_SETSID_DIR") {
            let dir = PathBuf::from(dir_str);
            let marker = dir.join("never_ran.marker");
            os::block_wrapper_signals();

            // Simulate a gated child stalled before `setsid()` (FD setup / slow `chdir`):
            // child stays in parent PGID (`getpgid(child) != child`) while holding `gate_r`
            // and `exec_err_w` open, so `wait_pre_gate_pgid_ready` MUST expire the prep fuse.
            let (exec_r, exec_w) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(exec_r.as_raw_fd(), true).unwrap();
            let mut child = std::process::Command::new("/bin/sh")
                .args([
                    "-c",
                    "IFS= read -r line; [ \"$line\" = G ] && touch \"$1\" && sleep 30",
                    "sh",
                    marker.to_str().unwrap(),
                ])
                .stdin(std::process::Stdio::piped())
                .spawn()
                .unwrap();
            let cpid = child.id() as i32;
            let gate_w = OwnedFd::from(child.stdin.take().unwrap());

            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_io()
                .enable_time()
                .build()
                .unwrap();
            let rc = rt.block_on(async {
                let mut sigs = SignalSet::install();
                let mut anchor = ChildAnchor::new(cpid, false);
                let mut grant = GateGrant::new(Some(gate_w));
                let exec_afd = os::register_async_fd(exec_r).unwrap();
                let mut bytes = [0u8; 4];
                let mut filled = 0usize;
                let pre = wait_pre_gate_pgid_ready(
                    cpid,
                    &exec_afd,
                    &mut bytes,
                    &mut filled,
                    Instant::now() + Duration::from_millis(60),
                    None,
                    &mut sigs,
                    os::child_pgid,
                )
                .await;
                assert_eq!(pre, PreGateOutcome::PrepTimeout);
                let mut clean_home = CleanHomeGuard::default();
                let mut sink = SinkController::new(40);
                abort_and_settle(
                    &mut anchor,
                    &mut grant,
                    &mut clean_home,
                    AbortSpec::new(EXIT_PREP_FAILED, "prep_timeout", None, None),
                    None,
                    &mut sink,
                    &mut sigs,
                )
                .await
            });
            drop(exec_w);
            let _ = child.try_wait();
            os::exit_immediate(rc);
        }

        let exe = std::env::current_exe().unwrap();
        let dir = std::env::temp_dir().join(format!("hx-pre-setsid-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let st = std::process::Command::new(&exe)
            .args([
                "--exact",
                "supervisor::tests::delayed_gated_setup_before_setsid_expires_prep_fuse_126_without_exec",
                "--test-threads=1",
                "--nocapture",
            ])
            .env("HX_TEST_PRE_SETSID_DIR", &dir)
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(126));
        std::thread::sleep(Duration::from_millis(350));
        assert!(!dir.join("never_ran.marker").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn priority_ties_signal_over_caller_and_caller_over_timeout_between_ticks() {
        if std::env::var("HX_TEST_PRIORITY_TIES").as_deref() == Ok("1") {
            os::block_wrapper_signals();
            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_io()
                .enable_time()
                .build()
                .unwrap();
            rt.block_on(async {
                let mut sigs = SignalSet::install();

                // Tie 1: WrapperSignal > CallerDied > PrepTimeout in wait_pre_gate_pgid_ready.
                let (r1, _w1) = os::pipe_cloexec().unwrap();
                os::set_nonblocking_private(r1.as_raw_fd(), true).unwrap();
                let afd1 = os::register_async_fd(r1).unwrap();
                let dead_watch = CallerWatch::ppid_fallback(999_999);
                assert!(dead_watch.poll_now());
                os::kill_child(os::getpid(), libc::SIGTERM).unwrap();
                tokio::time::sleep(Duration::from_millis(5)).await;
                let mut b = [0u8; 4];
                let mut f = 0usize;
                let pre = wait_pre_gate_pgid_ready(
                    os::getpid(),
                    &afd1,
                    &mut b,
                    &mut f,
                    Instant::now() - Duration::from_millis(1),
                    Some(&dead_watch),
                    &mut sigs,
                    |_| Ok(1),
                )
                .await;
                assert_eq!(pre, PreGateOutcome::Signal(libc::SIGTERM));

                // Tie 2: CallerDied > WallTimeout > IdleTimeout between 10 ms caller ticks.
                let (r2, _w2) = os::pipe_cloexec().unwrap();
                os::set_nonblocking_private(r2.as_raw_fd(), true).unwrap();
                let afd2 = os::register_async_fd(r2).unwrap();
                let dead_flag = Arc::new(AtomicBool::new(false));
                let dead_clone = Arc::clone(&dead_flag);
                // Set caller dead after 2 ms (between 10 ms ticks) while wall expires at 4 ms!
                let now = Instant::now();
                let wall = now + Duration::from_millis(4);
                let idle = now + Duration::from_millis(3);
                tokio::spawn(async move {
                    tokio::time::sleep(Duration::from_millis(1)).await;
                    dead_clone.store(true, Ordering::SeqCst);
                });
                let res = await_exec_err_handshake_with(
                    &afd2,
                    &mut b,
                    &mut f,
                    wall,
                    idle,
                    || dead_flag.load(Ordering::SeqCst),
                    &mut sigs,
                    None,
                )
                .await;
                assert_eq!(res, ExecHandshake::Cancelled(Outcome::CallerDied));
            });
            os::exit_immediate(0);
        }

        let exe = std::env::current_exe().unwrap();
        let st = std::process::Command::new(&exe)
            .args([
                "--exact",
                "supervisor::tests::priority_ties_signal_over_caller_and_caller_over_timeout_between_ticks",
                "--nocapture",
            ])
            .env("HX_TEST_PRIORITY_TIES", "1")
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(0));
    }

    #[test]
    fn unknown_membership_keeps_anchor_through_grace_and_kills_grandchild_without_pipes() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        for with_open_pipe in [false, true] {
            let dir = std::env::temp_dir()
                .join(format!("hx-unk-grp-{with_open_pipe}-{}", os::random_hex(6)));
            std::fs::create_dir_all(&dir).unwrap();
            let pid_file = dir.join("grandchild.pid");
            // Leader spawns a SIGTERM-ignoring grandchild with redirected FDs, writes its PID, and exits 0.
            let script = format!(
                "python3 -c 'import os, signal, subprocess, time\n\
                 p = subprocess.Popen([\"python3\", \"-c\", \"import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)\"], \
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n\
                 open({:?}, \"w\").write(str(p.pid))\n\
                 time.sleep(0.05)'",
                pid_file.to_str().unwrap()
            );
            let mut cmd = std::process::Command::new("/bin/sh");
            cmd.args(["-c", &script])
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::piped())
                .stderr(std::process::Stdio::piped())
                .process_group(0);
            let mut child = cmd.spawn().unwrap();
            let cpid = child.id() as i32;
            let out_fd = OwnedFd::from(child.stdout.take().unwrap());
            let err_fd = OwnedFd::from(child.stderr.take().unwrap());
            os::set_nonblocking_private(out_fd.as_raw_fd(), true).unwrap();
            os::set_nonblocking_private(err_fd.as_raw_fd(), true).unwrap();

            // Wait for leader to exit (zombie) while grandchild is alive.
            let mut anchor = ChildAnchor::new(cpid, true);
            anchor.set_unknown_membership_for_test(true);
            let wait_dl = std::time::Instant::now() + Duration::from_secs(3);
            while std::time::Instant::now() < wait_dl {
                if anchor.observe().ok().flatten().is_some() && pid_file.exists() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            let gpid: i32 = std::fs::read_to_string(&pid_file)
                .unwrap()
                .trim()
                .parse()
                .unwrap();
            assert!(
                os::kill_child(gpid, 0).is_ok(),
                "grandchild must be alive before teardown"
            );

            rt.block_on(async {
                let mut sigs = SignalSet::install();
                let (out_afd, err_afd, _keep_w) = if with_open_pipe {
                    let (rp, wp) = os::pipe_cloexec().unwrap();
                    os::set_nonblocking_private(rp.as_raw_fd(), true).unwrap();
                    (Some(os::register_async_fd(rp).unwrap()), None, Some(wp))
                } else {
                    (None, None, None)
                };
                let mut wd = make_test_wd(
                    SinkController::new(40),
                    out_afd,
                    err_afd,
                    Instant::now() + Duration::from_secs(5),
                    Instant::now() + Duration::from_secs(5),
                );
                let grace = Duration::from_millis(60);
                let t0 = Instant::now();
                let t_reaped = teardown_anchored_child(
                    &mut anchor,
                    Outcome::Completed(WaitStatus::Exited(0)),
                    grace,
                    &mut wd,
                    &mut sigs,
                )
                .await;
                assert!(
                    t_reaped.saturating_duration_since(t0) >= Duration::from_millis(45),
                    "unknown membership MUST wait full kill_grace even when pipes are EOF"
                );
                assert!(anchor.is_consumed());
                // Poll briefly for post-SIGKILL kernel cleanup.
                let mut dead = false;
                for _ in 0..40 {
                    if os::kill_child(gpid, 0).is_err() && anchor.confirm_group_empty() {
                        dead = true;
                        break;
                    }
                    tokio::time::sleep(Duration::from_millis(5)).await;
                }
                assert!(dead, "TERM-ignoring grandchild must be killed by SIGKILL");
            });
            drop((out_fd, err_fd));
            let _ = child.try_wait();
            let _ = std::fs::remove_dir_all(&dir);
        }
    }

    #[test]
    fn pre_g_abort_emits_bounded_129_receipt_with_zero_work() {
        if let Ok(dir_str) = std::env::var("HX_TEST_PREG_RECEIPT_DIR") {
            let dir = PathBuf::from(dir_str);
            let marker = dir.join("never.marker");
            let rcpt_fd: i32 = std::env::var("HX_TEST_PREG_RECEIPT_FD")
                .unwrap()
                .parse()
                .unwrap();
            let target = receipt::prepare_receipt_fd(rcpt_fd).unwrap();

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
            let cpid = child.id() as i32;
            let mut anchor = ChildAnchor::new(cpid, true);
            let mut grant = GateGrant::new(Some(OwnedFd::from(child.stdin.take().unwrap())));
            let mut clean_home = CleanHomeGuard::default();

            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_io()
                .enable_time()
                .build()
                .unwrap();
            let rc = rt.block_on(async {
                let mut sigs = SignalSet::install();
                let mut sink = SinkController::new(40);
                abort_and_settle(
                    &mut anchor,
                    &mut grant,
                    &mut clean_home,
                    AbortSpec::new(
                        EXIT_CALLER_DIED,
                        "caller_died",
                        None,
                        Some("caller died pre-G".to_owned()),
                    ),
                    Some(&target),
                    &mut sink,
                    &mut sigs,
                )
                .await
            });
            drop(target);
            let _ = child.try_wait();
            os::exit_immediate(rc);
        }

        let exe = std::env::current_exe().unwrap();
        let dir = std::env::temp_dir().join(format!("hx-preg-rcpt-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        // Use a connected Unix socketpair (inheritable when FD_CLOEXEC is cleared via Stdio::from)
        // or pass the pipe write end via `stdout` -> dup inside child. Simplest safe approach:
        // pass the pipe write end as child stdout, and child passes FD 1? No, receipt-fd rejects stdio!
        // Use `os::pipe_cloexec` + `os::dup_cloexec`? Wait: we have no unsafe in supervisor.rs,
        // so pass a temp FIFO path OR spawn via python3 with pass_fds=(w,)!
        let py = [
            "import os, subprocess, sys",
            "r, w = os.pipe()",
            "os.set_inheritable(w, True)",
            "env = dict(os.environ)",
            &format!("env['HX_TEST_PREG_RECEIPT_DIR'] = {:?}", dir.to_str().unwrap()),
            "env['HX_TEST_PREG_RECEIPT_FD'] = str(w)",
            &format!(
                "p = subprocess.Popen([{:?}, '--exact', 'supervisor::tests::pre_g_abort_emits_bounded_129_receipt_with_zero_work', '--test-threads=1', '--nocapture'], env=env, pass_fds=(w,))",
                exe.to_str().unwrap()
            ),
            "os.close(w)",
            "rc = p.wait()",
            "chunks = []",
            "while True:",
            "    b = os.read(r, 4096)",
            "    if not b: break",
            "    chunks.append(b)",
            "os.close(r)",
            &format!(
                "open({:?}, 'wb').write(b''.join(chunks))",
                dir.join("receipt.json").to_str().unwrap()
            ),
            "sys.exit(rc)",
        ]
        .join("\n");
        let st = std::process::Command::new("python3")
            .args(["-B", "-c", &py])
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(129));
        assert!(!dir.join("never.marker").exists());
        let raw = std::fs::read_to_string(dir.join("receipt.json")).unwrap();
        assert!(raw.len() <= receipt::PIPE_BUF_LIMIT);
        assert!(raw.ends_with('\n'));
        let v: serde_json::Value = serde_json::from_str(raw.trim()).unwrap();
        assert_eq!(v["schema_version"], 1);
        assert_eq!(v["outcome"], "caller_died");
        assert_eq!(v["exit_code"], 129);
        assert_eq!(v["cleanup_status"], "confirmed");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn format_outcome_alert_caps_huge_forensic_path_within_512_bytes() {
        let huge = format!("/tmp/{}/diag-文件.txt", "a".repeat(1500));
        let alert = format_outcome_alert("idle_timeout", 124, 2500, Some(Path::new(&huge)));
        assert!(alert.len() <= MAX_ALERT_LINE_BYTES);
        assert_eq!(alert.last(), Some(&b'\n'));
        assert_eq!(alert.iter().filter(|&&b| b == b'\n').count(), 1);
        let text = std::str::from_utf8(&alert).unwrap();
        assert!(text.starts_with(
            "[headless-exec] outcome=idle_timeout exit_code=124 elapsed_ms=2500 forensics=..."
        ));
        assert!(text.contains("diag-文件.txt"));
    }

    #[test]
    fn direct_return_checkpoint_preempts_fast_completion() {
        if std::env::var("HX_TEST_DIRECT_RET_CHK").as_deref() == Ok("1") {
            os::block_wrapper_signals();
            let token = SingleThreadedToken::acquire_once();
            let cfg = ExecConfig {
                idle_timeout: 5.0,
                wall_timeout: 5.0,
                idle_timeout_explicit: true,
                wall_timeout_explicit: true,
                kill_grace: 0.1,
                env_mode: EnvMode::Baseline,
                allow_env: vec![],
                set_env: vec![],
                clean_path: None,
                cwd: None,
                tail_lines: 40,
                forensics: ForensicsMode::Off,
                forensic_dir: None,
                forensic_budget: 0.0,
                lease_dir: None,
                receipt_fd: None,
                no_parent_watch: true,
                expected_ppid: None,
                command: vec![OsString::from("/usr/bin/true")],
            };
            let mut prep = prepare_phase1(&cfg, os::getppid(), &token).unwrap();
            // Wait until `/usr/bin/true` has already exited 0, while injecting a direct-return
            // CallerDied outcome (as observed immediately after direct spawn return).
            std::thread::sleep(Duration::from_millis(30));
            prep.direct_initial_outcome = Some(Outcome::CallerDied);
            let rc = enter_tokio_and_supervise(token, cfg, prep);
            os::exit_immediate(rc);
        }

        let exe = std::env::current_exe().unwrap();
        let st = std::process::Command::new(&exe)
            .args([
                "--exact",
                "supervisor::tests::direct_return_checkpoint_preempts_fast_completion",
                "--nocapture",
            ])
            .env("HX_TEST_DIRECT_RET_CHK", "1")
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(EXIT_CALLER_DIED));
    }

    #[test]
    fn leased_delayed_setup_within_prep_budget_succeeds() {
        let dir = std::env::temp_dir().join(format!("hx-leased-ok-{}", os::random_hex(6)));
        let ldir = dir.join("leases");
        std::fs::create_dir_all(&dir).unwrap();
        os::mkdir_p_mode_700(&ldir).unwrap();
        let marker = dir.join("ran.marker");

        // Child delays setsid() by 150 ms (past the old 100 ms cap) before reading gate byte 'G'.
        let py_code = format!(
            "import os, sys, time\ntime.sleep(0.15)\nos.setsid()\nif sys.stdin.buffer.read(1) == b'G':\n    open({:?}, 'w').write('ok')\n",
            marker.to_str().unwrap()
        );
        let mut child = std::process::Command::new("python3")
            .args(["-B", "-c", &py_code])
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let gate_w = OwnedFd::from(child.stdin.take().unwrap());

        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        let t0 = std::time::Instant::now();
        let res = rt.block_on(async {
            let mut sigs = SignalSet::install();
            let mut anchor = ChildAnchor::new(cpid, false);
            let mut grant = GateGrant::new(Some(gate_w));
            let cmd = vec![OsString::from("python3")];
            let r = stage_lease_pre_admit(
                &ldir,
                os::getpid(),
                cpid,
                &cmd,
                Instant::now() + Duration::from_secs(2),
                &mut anchor,
                &mut grant,
                None,
                &mut sigs,
            )
            .await;
            let Ok((_t_go, lh)) = r else {
                panic!("delayed leased setup within prep budget must succeed");
            };
            let wait_dl = std::time::Instant::now() + Duration::from_secs(2);
            while std::time::Instant::now() < wait_dl && !marker.exists() {
                tokio::time::sleep(Duration::from_millis(5)).await;
            }
            assert!(
                anchor
                    .terminate_and_reap_sync(Duration::ZERO, Duration::from_millis(500))
                    .1
            );
            let (cleaned, _) = sigs
                .await_cleanup(
                    lh.dispatch_off_reactor_unlink(),
                    Instant::now() + Duration::from_secs(1),
                )
                .await;
            assert!(cleaned);
            Ok::<(), ()>(())
        });
        assert!(res.is_ok());
        assert!(
            t0.elapsed() >= Duration::from_millis(120),
            "must have waited for >100 ms delayed setsid"
        );
        assert!(marker.exists(), "workload must execute after gate grant");
        assert_eq!(std::fs::read_dir(&ldir).unwrap().count(), 0);
        let _ = child.try_wait();
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn leased_delayed_setup_past_prep_budget_expires_126_without_exec() {
        if let Ok(dir_str) = std::env::var("HX_TEST_LEASED_PREP_EXP_DIR") {
            let dir = PathBuf::from(dir_str);
            let ldir = dir.join("leases");
            let marker = dir.join("never.marker");
            os::block_wrapper_signals();
            os::mkdir_p_mode_700(&ldir).unwrap();

            // Live child stays in parent's PGID (!= cpid) past prep_deadline, holding gate open.
            let mut child = std::process::Command::new("/bin/sh")
                .args([
                    "-c",
                    "IFS= read -r line; [ \"$line\" = G ] && touch \"$1\" && sleep 30",
                    "sh",
                    marker.to_str().unwrap(),
                ])
                .stdin(std::process::Stdio::piped())
                .spawn()
                .unwrap();
            let cpid = child.id() as i32;
            let gate_w = OwnedFd::from(child.stdin.take().unwrap());

            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_io()
                .enable_time()
                .build()
                .unwrap();
            let rc = rt.block_on(async {
                let mut sigs = SignalSet::install();
                let mut anchor = ChildAnchor::new(cpid, false);
                let mut grant = GateGrant::new(Some(gate_w));
                let cmd = vec![OsString::from("/bin/sh")];
                let spec = stage_lease_pre_admit(
                    &ldir,
                    os::getpid(),
                    cpid,
                    &cmd,
                    Instant::now() + Duration::from_millis(120),
                    &mut anchor,
                    &mut grant,
                    None,
                    &mut sigs,
                )
                .await
                .err()
                .expect("stalled pre-setsid leased child must fail with prep_timeout");
                assert_eq!(spec.rc, EXIT_PREP_FAILED);
                assert_eq!(spec.out, "prep_timeout");
                let mut clean_home = CleanHomeGuard::default();
                let mut sink = SinkController::new(40);
                abort_and_settle(
                    &mut anchor,
                    &mut grant,
                    &mut clean_home,
                    spec,
                    None,
                    &mut sink,
                    &mut sigs,
                )
                .await
            });
            let _ = child.try_wait();
            os::exit_immediate(rc);
        }

        let exe = std::env::current_exe().unwrap();
        let dir = std::env::temp_dir().join(format!("hx-leased-exp-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let st = std::process::Command::new(&exe)
            .args([
                "--exact",
                "supervisor::tests::leased_delayed_setup_past_prep_budget_expires_126_without_exec",
                "--test-threads=1",
                "--nocapture",
            ])
            .env("HX_TEST_LEASED_PREP_EXP_DIR", &dir)
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(126));
        assert!(!dir.join("never.marker").exists());
        assert_eq!(std::fs::read_dir(dir.join("leases")).unwrap().count(), 0);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn settlement_arms_bulk_deadline_before_pipe_drain() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        rt.block_on(async {
            let mut sigs = SignalSet::install();
            let (out_r, out_w) = os::pipe_cloexec().unwrap();
            let (err_r, err_w) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(out_r.as_raw_fd(), true).unwrap();

            let mut sink = SinkController::with_fds(40, out_w.as_raw_fd(), err_w.as_raw_fd());
            let gate = Arc::new((std::sync::Mutex::new(false), std::sync::Condvar::new()));
            let entered = Arc::new((std::sync::Mutex::new(false), std::sync::Condvar::new()));
            let writes_seen = Arc::new(AtomicUsize::new(0));
            let (gate_c, entered_c, writes_c) = (
                Arc::clone(&gate),
                Arc::clone(&entered),
                Arc::clone(&writes_seen),
            );
            sink.set_test_before_write(Arc::new(move |_| {
                if writes_c.fetch_add(1, Ordering::SeqCst) == 0 {
                    *entered_c.0.lock().unwrap() = true;
                    entered_c.1.notify_all();
                    let mut go = gate_c.0.lock().unwrap();
                    while !*go {
                        go = gate_c.1.wait(go).unwrap();
                    }
                }
            }));

            // Push chunk 1 (worker picks it up and stalls in before_write) then queue chunk 2.
            sink.push_stdout(b"CHUNK_ONE_");
            {
                let mut ent = entered.0.lock().unwrap();
                while !*ent {
                    ent = entered.1.wait(ent).unwrap();
                }
            }
            sink.push_stdout(b"CHUNK_TWO_LATE");

            // Keep child stdout pipe open so drain_post_reap_pipes_async stays pending past S+20 ms!
            let (child_out_r, _child_out_w) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(child_out_r.as_raw_fd(), true).unwrap();
            let out_afd = Some(os::register_async_fd(child_out_r).unwrap());
            let mut wd = make_test_wd(
                sink,
                out_afd,
                None,
                Instant::now() + Duration::from_secs(5),
                Instant::now() + Duration::from_secs(5),
            );

            // Release chunk 1 AFTER S+20 ms while drain_post_reap_pipes_async is running.
            let gate_rel = Arc::clone(&gate);
            let rel_thread = std::thread::spawn(move || {
                std::thread::sleep(Duration::from_millis(30));
                *gate_rel.0.lock().unwrap() = true;
                gate_rel.1.notify_all();
            });

            let mut budget = SettlementBudget::from_origin(Instant::now());
            let stats = drain_and_freeze_bulk(&mut wd, false, &mut budget, &mut sigs).await;
            rel_thread.join().unwrap();

            // Give any stray worker tick a moment; worker MUST NOT have picked up chunk 2!
            tokio::time::sleep(Duration::from_millis(15)).await;
            let mut got = Vec::new();
            let mut buf = [0u8; 256];
            while let Ok(n) = os::read_raw(out_r.as_raw_fd(), &mut buf) {
                if n == 0 {
                    break;
                }
                got.extend_from_slice(&buf[..n]);
            }
            assert_eq!(
                got, b"CHUNK_ONE_",
                "worker must not select chunk 2 after S+20 ms cutoff"
            );
            assert_eq!(writes_seen.load(Ordering::SeqCst), 1);
            assert!(stats.stdout_dropped_bytes >= b"CHUNK_TWO_LATE".len() as u64);
            drop((wd, out_r, out_w, err_r, err_w));
        });
    }

    #[test]
    fn stalled_regular_file_timeout_terms_before_release_and_freezes_truthfully() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hx-v19-regfile-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let out_file = std::fs::OpenOptions::new()
            .create(true)
            .truncate(true)
            .read(true)
            .write(true)
            .open(dir.join("stdout.reg"))
            .unwrap();
        let err_file = std::fs::OpenOptions::new()
            .create(true)
            .truncate(true)
            .read(true)
            .write(true)
            .open(dir.join("stderr.reg"))
            .unwrap();
        assert!(os::fstat(out_file.as_raw_fd()).unwrap().is_reg());
        let term_marker = dir.join("got_term.marker");

        let py_child = [
            "import os, signal, time",
            "def on_term(_s, _f):",
            &format!(
                "    open({:?}, 'w').write('TERM')",
                term_marker.to_str().unwrap()
            ),
            "    os._exit(0)",
            "signal.signal(signal.SIGTERM, on_term)",
            "chunk = b'X' * 16384",
            "for _ in range(256):",
            "    try:",
            "        os.write(1, chunk)",
            "    except BrokenPipeError:",
            "        break",
            "time.sleep(10)",
        ]
        .join("\n");
        let mut child = std::process::Command::new("python3")
            .args(["-B", "-c", &py_child])
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::piped())
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let child_out = OwnedFd::from(child.stdout.take().unwrap());
        let child_err = OwnedFd::from(child.stderr.take().unwrap());
        os::set_nonblocking_private(child_out.as_raw_fd(), true).unwrap();
        os::set_nonblocking_private(child_err.as_raw_fd(), true).unwrap();

        let stall_gate = Arc::new((std::sync::Mutex::new(false), std::sync::Condvar::new()));
        let stalled_entered = Arc::new(AtomicBool::new(false));
        let (sg_c, se_c) = (Arc::clone(&stall_gate), Arc::clone(&stalled_entered));

        let mut sink = SinkController::with_fds(40, out_file.as_raw_fd(), err_file.as_raw_fd());
        let out_raw = out_file.as_raw_fd();
        sink.set_test_before_write(Arc::new(move |fd| {
            if os::same_file_identity(fd, out_raw) == Some(true)
                && !se_c.swap(true, Ordering::SeqCst)
            {
                let mut released = sg_c.0.lock().unwrap();
                while !*released {
                    released = sg_c.1.wait(released).unwrap();
                }
            }
        }));

        rt.block_on(async {
            let mut sigs = SignalSet::install();
            let mut anchor = ChildAnchor::new(cpid, true);
            let out_afd = Some(os::register_async_fd(child_out).unwrap());
            let err_afd = Some(os::register_async_fd(child_err).unwrap());
            let mut wd = make_test_wd(
                sink,
                out_afd,
                err_afd,
                Instant::now() + Duration::from_secs(5),
                Instant::now() + Duration::from_secs(5),
            );
            wd.timers = Some(wd.build_timers());

            // Pump data plane until the child is flooding and the S_ISREG writer is stalled,
            // then arm a short wall deadline (60 ms) while the stall remains held.
            let mut armed_short_wall = false;
            let mut got_wall = false;
            while !got_wall {
                if !armed_short_wall && stalled_entered.load(Ordering::SeqCst) {
                    armed_short_wall = true;
                    wd.wall_deadline = Instant::now() + Duration::from_millis(60);
                    wd.timers = Some(wd.build_timers());
                }
                let step = tokio::time::timeout(
                    Duration::from_millis(10),
                    poll_fn(|cx| wd.poll_step(cx, &mut sigs, 2, 4)),
                )
                .await;
                if let Ok(ev) = step {
                    match ev {
                        LoopEvent::WallTimeout => got_wall = true,
                        LoopEvent::SigChld => wd.check_initial_exit = false,
                        _ => {}
                    }
                }
            }
            assert!(
                stalled_entered.load(Ordering::SeqCst),
                "S_ISREG writer must have entered stalled write"
            );
            assert!(
                !*stall_gate.0.lock().unwrap(),
                "timeout must fire BEFORE stalled S_ISREG write releases"
            );

            // Teardown sends SIGTERM and reaps child BEFORE stall releases!
            let t_reaped = teardown_anchored_child(
                &mut anchor,
                Outcome::WallTimeout,
                Duration::from_millis(200),
                &mut wd,
                &mut sigs,
            )
            .await;
            assert!(
                term_marker.exists(),
                "child must receive SIGTERM BEFORE stalled S_ISREG write is released"
            );
            assert!(
                !*stall_gate.0.lock().unwrap(),
                "stall must still be active when child is TERMed and reaped"
            );

            // Freeze truthfully under S+20 ms settlement while S_ISREG write is STILL stalled.
            let mut budget = SettlementBudget::from_origin(t_reaped);
            let frozen = drain_and_freeze_bulk(&mut wd, false, &mut budget, &mut sigs).await;
            assert!(frozen.stdout_bytes > 0);
            let acct = frozen.accounting.stdout;
            assert_eq!(
                acct.evicted_bytes, 0,
                "S_ISREG backpressure must pause reads rather than ring-evicting"
            );
            assert!(
                acct.in_flight_bytes > 0 && frozen.stdout_dropped_bytes > 0,
                "stalled S_ISREG freeze must account for in-flight and unsent-dropped bytes truthfully: {frozen:?}"
            );
            assert_eq!(
                acct.forwarded_bytes + frozen.stdout_dropped_bytes,
                frozen.stdout_bytes,
                "loss conservation (forwarded + dropped_total == stdout_bytes) must hold at freeze"
            );
            assert_eq!(
                acct.forwarded_bytes
                    + acct.evicted_bytes
                    + acct.undrained_ring_bytes
                    + acct.in_flight_bytes,
                frozen.stdout_bytes,
                "5-field lane accounting must reconstruct stdout_bytes losslessly"
            );

            // Release the stall AFTER freeze and verify frozen snapshot is never revised!
            *stall_gate.0.lock().unwrap() = true;
            stall_gate.1.notify_all();
            tokio::time::sleep(Duration::from_millis(20)).await;
            let second = wd.sink.freeze_bulk_and_snapshot(false);
            assert_eq!(second.stdout_bytes, frozen.stdout_bytes);
            assert_eq!(second.stdout_dropped_bytes, frozen.stdout_dropped_bytes);
            assert_eq!(
                second.accounting.stdout.in_flight_bytes,
                frozen.accounting.stdout.in_flight_bytes
            );
            drop(wd);
        });
        let _ = child.try_wait();
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn child_anchor_echild_prevents_signal_delivery_after_external_reap() {
        let dir = std::env::temp_dir().join(format!("hx-echild-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let gpid_file = dir.join("grandchild.pid");

        // Leader spawns a live grandchild in the SAME process group, writes its PID, and exits 0.
        let py_leader = format!(
            "import os, subprocess\n\
             p = subprocess.Popen(['/bin/sleep', '30'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n\
             open({:?}, 'w').write(str(p.pid))\n",
            gpid_file.to_str().unwrap()
        );
        let mut child = std::process::Command::new("python3")
            .args(["-B", "-c", &py_leader])
            .process_group(0)
            .spawn()
            .unwrap();
        let cpid = child.id() as i32;
        let mut anchor = ChildAnchor::new(cpid, true);

        // Externally reap leader (simulating external wait/reap -> ECHILD) while grandchild stays alive!
        let status = child.wait().unwrap();
        assert!(status.success());
        let gpid: i32 = std::fs::read_to_string(&gpid_file)
            .unwrap()
            .trim()
            .parse()
            .unwrap();
        assert!(os::kill_child(gpid, 0).is_ok(), "grandchild must be alive");
        assert!(os::pgid_alive(cpid), "process group must still be alive");

        // `observe()` encounters ECHILD and latches `consumed = true`.
        let obs_err = anchor.observe().unwrap_err();
        assert_eq!(obs_err.raw_os_error(), Some(libc::ECHILD));
        assert!(anchor.is_consumed());

        // Subsequent `signal(SIGKILL)` MUST refuse delivery (ESRCH) WITHOUT calling kill(-cpid, SIGKILL):
        // causally proven because the live grandchild in `-cpid` survives!
        let sig_err = anchor.signal(libc::SIGKILL).unwrap_err();
        assert_eq!(sig_err.raw_os_error(), Some(libc::ESRCH));
        std::thread::sleep(Duration::from_millis(30));
        assert!(
            os::kill_child(gpid, 0).is_ok() && os::pgid_alive(cpid),
            "ECHILD must prevent kill(-pgid, SIGKILL); live grandchild proves zero delivery attempt"
        );

        // Clean up live grandchild directly in test teardown.
        let _ = os::kill_pgid(cpid, libc::SIGKILL);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn settlement_budget_enforces_s_relative_cutoff_and_exit_bound() {
        struct ResetExitHook;
        impl Drop for ResetExitHook {
            fn drop(&mut self) {
                TEST_EXIT_REQUEST_HOOK.with(|h| *h.borrow_mut() = None);
            }
        }
        fn verify_s_relative_exit_request(
            s_reaped: Instant,
            expected_code: i32,
            observed: Option<(i32, bool, Instant)>,
        ) -> Result<(bool, Duration), String> {
            let (code, immediate, t_exit) = observed
                .ok_or_else(|| "finish_bounded_async exit request not observed".to_owned())?;
            if code != expected_code {
                return Err(format!(
                    "exit code mismatch: got {code}, expected {expected_code}"
                ));
            }
            if t_exit < s_reaped {
                return Err("exit request timestamp preceded reap origin S".to_owned());
            }
            let elapsed = t_exit.duration_since(s_reaped);
            if elapsed > HARD_EXIT_BUDGET {
                return Err(format!(
                    "exit request exceeded S+100ms bound: {elapsed:?} > {HARD_EXIT_BUDGET:?}"
                ));
            }
            Ok((immediate, elapsed))
        }

        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        rt.block_on(async {
            let _reset_guard = ResetExitHook;
            let mut sigs = SignalSet::install();
            // Spawn a SIGTERM-ignoring child and synchronize on READY before calling teardown
            // so SIGTERM is guaranteed to be ignored across the full 80 ms kill_grace.
            let mut child = std::process::Command::new("/bin/sh")
                .args(["-c", "trap '' TERM; printf R; exec /bin/sleep 30"])
                .stdout(std::process::Stdio::piped())
                .process_group(0)
                .spawn()
                .unwrap();
            let cpid = child.id() as i32;
            let mut ready_out = child.stdout.take().unwrap();
            let mut ready_b = [0u8; 1];
            std::io::Read::read_exact(&mut ready_out, &mut ready_b).unwrap();
            drop(ready_out);
            let mut anchor = ChildAnchor::new(cpid, true);
            let mut wd = make_test_wd(
                SinkController::new(40),
                None,
                None,
                Instant::now() + Duration::from_secs(5),
                Instant::now() + Duration::from_secs(5),
            );

            let t_term = Instant::now();
            let s_reaped = teardown_anchored_child(
                &mut anchor,
                Outcome::WallTimeout,
                Duration::from_millis(80),
                &mut wd,
                &mut sigs,
            )
            .await;
            assert!(
                s_reaped.saturating_duration_since(t_term) >= Duration::from_millis(65),
                "S = t_reaped must be anchored AFTER grace+reap, not at TERM"
            );

            // Verify exact S-relative envelope offsets (+20/+50/+90/+100 ms).
            let mut budget = SettlementBudget::from_origin(s_reaped);
            assert_eq!(
                budget.drain_deadline(false).duration_since(s_reaped),
                Duration::from_millis(20)
            );
            assert_eq!(
                budget.drain_deadline(true).duration_since(s_reaped),
                Duration::from_millis(50)
            );
            assert_eq!(
                budget.receipt_cutoff.duration_since(s_reaped),
                Duration::from_millis(90)
            );
            assert_eq!(
                budget.hard_exit.duration_since(s_reaped),
                Duration::from_millis(100)
            );

            // Run actual Stage 3 drain + freeze + receipt admission from the SAME reap origin S.
            let stats = drain_and_freeze_bulk(&mut wd, false, &mut budget, &mut sigs).await;
            let (r1, w1) = os::pipe_cloexec().unwrap();
            let target1 = receipt::prepare_receipt_fd(w1.as_raw_fd()).unwrap();
            drop(w1);
            let payload = ReceiptPayload::from_stats(
                lease::SCHEMA_VERSION,
                "wall_timeout",
                EXIT_WALL_TIMEOUT,
                None,
                None,
                Some(cpid),
                80,
                &stats,
                true,
            );
            let frame = payload.to_frame_bytes().unwrap();
            let rcpt_force = emit_receipt_fd(
                Some(&target1),
                &payload,
                &mut budget,
                &mut sigs,
                &mut wd.sink,
            )
            .await;
            assert!(!rcpt_force);
            drop(target1);
            let mut buf = [0u8; 512];
            assert!(os::read_raw(r1.as_raw_fd(), &mut buf).unwrap() > 0);

            // Expired S+90 cutoff -> Dropped with 0 bytes written.
            let (r2, w2) = os::pipe_cloexec().unwrap();
            os::set_nonblocking_private(r2.as_raw_fd(), true).unwrap();
            let target2 = receipt::prepare_receipt_fd(w2.as_raw_fd()).unwrap();
            drop(w2);
            let expired_budget =
                SettlementBudget::from_origin(Instant::now() - Duration::from_millis(95));
            let drop_res = receipt::commit_receipt_fd(
                &target2,
                &frame,
                false,
                expired_budget.receipt_cutoff,
                &mut sigs.term,
                &mut sigs.int,
                &mut sigs.hup,
                &mut sigs.quit,
                &mut wd.sink,
            )
            .await;
            assert_eq!(
                drop_res,
                ReceiptCommitOutcome::Done(receipt::ReceiptFdOutcome::Dropped)
            );
            drop(target2);
            assert_eq!(os::read_raw(r2.as_raw_fd(), &mut buf).unwrap(), 0);

            // (a) Positive production-path control: call finish_bounded_async from the SAME reap
            // origin S (forcing the immediate `_exit` request path via mid-settle shorten) and
            // observe the actual exit-request invocation strictly within S + 100 ms.
            let observed: Arc<std::sync::Mutex<Option<(i32, bool, Instant)>>> =
                Arc::new(std::sync::Mutex::new(None));
            let obs_c = Arc::clone(&observed);
            TEST_EXIT_REQUEST_HOOK.with(|h| {
                *h.borrow_mut() = Some(Arc::new(move |code, imm, ts| {
                    *obs_c.lock().unwrap() = Some((code, imm, ts));
                    true
                }));
            });
            budget.shorten();
            assert!(budget.shortened);
            assert!(budget.receipt_cutoff <= Instant::now());
            assert!(budget.hard_exit <= s_reaped + HARD_EXIT_BUDGET);

            let rc = finish_bounded_async(
                &mut wd.sink,
                &mut budget,
                None,
                None,
                EXIT_WALL_TIMEOUT,
                true,
                &mut sigs,
            )
            .await;
            assert_eq!(rc, EXIT_WALL_TIMEOUT);
            let pos_obs = observed.lock().unwrap().take();
            let (was_immediate, pos_elapsed) =
                verify_s_relative_exit_request(s_reaped, EXIT_WALL_TIMEOUT, pos_obs)
                    .expect("positive production finish_bounded_async must stay within S+100ms");
            assert!(
                was_immediate,
                "shortened/forced exit must take immediate _exit path"
            );
            assert!(pos_elapsed <= HARD_EXIT_BUDGET);

            // (b) Deterministic late-request negative control: injecting a pre-exit delay past
            // S + 100 ms is caught and rejected by the exact same finish_bounded_async observation
            // and S-relative predicate (while finish_bounded_async itself escalates to immediate).
            let s_late = Instant::now();
            let mut late_budget = SettlementBudget::from_origin(s_late);
            let mut late_sink = SinkController::new(40);
            tokio::time::sleep(Duration::from_millis(115)).await;
            let late_rc = finish_bounded_async(
                &mut late_sink,
                &mut late_budget,
                None,
                None,
                EXIT_WALL_TIMEOUT,
                false,
                &mut sigs,
            )
            .await;
            assert_eq!(late_rc, EXIT_WALL_TIMEOUT);
            let late_obs = observed.lock().unwrap().take();
            assert!(
                late_obs.is_some_and(|(_, imm, _)| imm),
                "past-hard_exit request must escalate to immediate _exit"
            );
            let late_err = verify_s_relative_exit_request(s_late, EXIT_WALL_TIMEOUT, late_obs)
                .expect_err("delay past S+100ms must be rejected by S-relative exit predicate");
            assert!(
                late_err.contains("exceeded S+100ms bound"),
                "unexpected late rejection reason: {late_err}"
            );

            drop((r1, r2, wd, late_sink));
            let _ = child.try_wait();
        });
    }
}
