//! FD-only (`--receipt-fd N`, `N >= 3`) bounded receipt framing and single-attempt delivery:
//! - Admits ONLY dedicated writable `S_IFIFO` or connected `S_ISSOCK` (non-stdio, non-ambiguous).
//!   Rejects `S_ISREG`, devices, directories, wrong mode, unconnected sockets, and stdio aliases
//!   (including `dup(0/1/2)`) with 0 bytes written, 0 data/path VFS ops, and 0 offset/flag changes.
//! - One compact JSON object + LF (`<= 512 B` including LF) identical on both transports, with
//!   bounded frozen accounting and zero variable-length argv/path data.
//! - Off-reactor `64 KiB`-stack `hx-rcpt-fd` single attempt (`write` on FIFO, `send(MSG_DONTWAIT)`
//!   on socket), zero `shutdown(SHUT_WR)` affecting other holders, unclaimed cancellation at `S+90 ms`,
//!   known-zero vs uncertain short/late warnings, never retries and never overrides workload status.

use std::future::{Future, poll_fn};
use std::os::fd::{AsRawFd, OwnedFd, RawFd};
use std::pin::pin;
use std::sync::Arc;
use std::sync::atomic::{AtomicU8, Ordering};
use std::task::Poll;
use std::time::Duration;

use serde::Serialize;
use tokio::signal::unix::Signal;
use tokio::sync::oneshot;
use tokio::time::Instant;

use crate::os::{self, PollWrite};
use crate::sink::{SinkController, SinkStats, poll_signals};

pub const PIPE_BUF_LIMIT: usize = 512;
const RECEIPT_FD_WAIT_MAX: Duration = Duration::from_millis(20);
const RECEIPT_WORKER_STACK: usize = 65_536;

const CLAIM_PENDING: u8 = 0;
const CLAIM_CLAIMED: u8 = 1;
const CLAIM_CANCELLED: u8 = 2;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FdClass {
    Fifo,
    Socket,
    Unsupported,
}

/// Validated `--receipt-fd` target prepared before workload launch.
/// Unsupported FDs are closed immediately after classification (zero held FD / VFS ops).
#[derive(Debug)]
pub enum ReceiptTarget {
    Ready(OwnedFd, FdClass),
    Unsupported,
}

/// Classify a duplicated descriptor via `fstat`, stdio-alias check, `F_GETFL` writability,
/// and connected-socket verification (`getpeername`) without mutating flags or offsets.
pub fn classify_receipt_fd(fd: RawFd) -> FdClass {
    let Ok(st) = os::fstat(fd) else {
        return FdClass::Unsupported;
    };
    if (st.dev == 0 && st.ino == 0)
        || os::is_stdio_alias(fd)
        || !os::fd_is_writable(fd).unwrap_or(false)
    {
        return FdClass::Unsupported;
    }
    if st.is_fifo() {
        FdClass::Fifo
    } else if st.is_sock() && os::socket_is_connected(fd) {
        FdClass::Socket
    } else {
        FdClass::Unsupported
    }
}

/// Validate inherited `--receipt-fd N` (`N >= 3`), dup with `CLOEXEC`, and classify before reuse.
pub fn prepare_receipt_fd(raw_fd: RawFd) -> Result<ReceiptTarget, String> {
    if !os::fd_is_valid(raw_fd) {
        return Err(format!("unopened --receipt-fd {raw_fd}"));
    }
    let dup =
        os::dup_cloexec(raw_fd, 3).map_err(|e| format!("cannot dup --receipt-fd {raw_fd}: {e}"))?;
    match classify_receipt_fd(dup.as_raw_fd()) {
        cls @ (FdClass::Fifo | FdClass::Socket) => Ok(ReceiptTarget::Ready(dup, cls)),
        FdClass::Unsupported => Ok(ReceiptTarget::Unsupported),
    }
}

/// Bounded compact JSON + LF receipt frame (`<= 512 B` even with max-width `u64::MAX`/`i32::MIN`).
/// `oa` holds `[[out_evicted, out_in_flight], [err_evicted, err_in_flight]]`; paired with
/// `stdout_bytes`/`stdout_dropped_bytes`, all 5 per-lane accounting fields reconstruct losslessly.
#[derive(Debug, Serialize)]
pub struct ReceiptPayload {
    pub schema_version: u64,
    pub outcome: &'static str,
    pub exit_code: i32,
    pub child_status: Option<i32>,
    pub signal: Option<i32>,
    pub pgid: Option<i32>,
    pub elapsed_ms: u64,
    pub stdout_bytes: u64,
    pub stderr_bytes: u64,
    pub stdout_dropped_bytes: u64,
    pub stderr_dropped_bytes: u64,
    pub eof: [bool; 2],
    pub cleanup_status: &'static str,
    pub oa: [[u64; 2]; 2],
}

impl ReceiptPayload {
    #[allow(clippy::too_many_arguments)]
    pub fn from_stats(
        schema_version: u64,
        outcome: &'static str,
        exit_code: i32,
        child_status: Option<i32>,
        signal: Option<i32>,
        pgid: Option<i32>,
        elapsed_ms: u64,
        s: &SinkStats,
        cleanup_confirmed: bool,
    ) -> Self {
        let (oa_out, oa_err) = (&s.accounting.stdout, &s.accounting.stderr);
        Self {
            schema_version,
            outcome,
            exit_code,
            child_status,
            signal,
            pgid,
            elapsed_ms,
            stdout_bytes: s.stdout_bytes,
            stderr_bytes: s.stderr_bytes,
            stdout_dropped_bytes: s.stdout_dropped_bytes,
            stderr_dropped_bytes: s.stderr_dropped_bytes,
            eof: [s.stdout_eof, s.stderr_eof],
            cleanup_status: if cleanup_confirmed {
                "confirmed"
            } else {
                "unconfirmed"
            },
            oa: [
                [oa_out.evicted_bytes, oa_out.in_flight_bytes],
                [oa_err.evicted_bytes, oa_err.in_flight_bytes],
            ],
        }
    }

    pub fn to_frame_bytes(&self) -> Result<Vec<u8>, usize> {
        let mut s = serde_json::to_string(self).unwrap_or_else(|_| "{}".to_owned());
        s.push('\n');
        let bytes = s.into_bytes();
        let len = bytes.len();
        if len <= PIPE_BUF_LIMIT {
            Ok(bytes)
        } else {
            Err(len)
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReceiptFdOutcome {
    Committed,
    Dropped,
    Indeterminate,
    WorkerAbandoned,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReceiptCommitOutcome {
    Done(ReceiptFdOutcome),
    AbortedImmediateExit {
        signal: Option<i32>,
        fd_outcome: ReceiptFdOutcome,
    },
}

enum FdWorkerRes {
    Committed,
    Dropped(String),
    Indeterminate(String),
}

#[cfg(test)]
#[derive(Default)]
struct ReceiptTestHooks {
    before_fd_claim: Option<Arc<dyn Fn() + Send + Sync>>,
    before_fd_write: Option<Arc<dyn Fn(RawFd) + Send + Sync>>,
    fd_done: Option<Arc<(std::sync::Mutex<bool>, std::sync::Condvar)>>,
}

#[cfg(test)]
std::thread_local! {
    static TEST_HOOKS: std::cell::RefCell<ReceiptTestHooks> = std::cell::RefCell::new(ReceiptTestHooks::default());
}

fn finish_done(
    sink: &mut SinkController,
    outcome: ReceiptFdOutcome,
    warn: Option<&str>,
) -> ReceiptCommitOutcome {
    if let Some(msg) = warn {
        sink.warn(msg);
    }
    ReceiptCommitOutcome::Done(outcome)
}

fn drop_warn(sink: &mut SinkController, msg: &str) -> ReceiptCommitOutcome {
    finish_done(sink, ReceiptFdOutcome::Dropped, Some(msg))
}

/// Attempt single bounded receipt delivery (`<= 512 B` JSON + LF) before `receipt_cutoff` (`S+90 ms`).
/// Never retries, never mutates FD flags, never calls `shutdown(SHUT_WR)`, and never overrides status.
#[allow(clippy::too_many_arguments)]
pub async fn commit_receipt_fd(
    target: &ReceiptTarget,
    frame: &[u8],
    shortened: bool,
    receipt_cutoff: Instant,
    sigterm: &mut Signal,
    sigint: &mut Signal,
    sighup: &mut Signal,
    sigquit: &mut Signal,
    sink: &mut SinkController,
) -> ReceiptCommitOutcome {
    let (fd, fd_class) = match target {
        ReceiptTarget::Unsupported => {
            return drop_warn(
                sink,
                "unsupported --receipt-fd descriptor; skipped without write",
            );
        }
        ReceiptTarget::Ready(fd, cls) => (fd, *cls),
    };
    if shortened || Instant::now() >= receipt_cutoff {
        return drop_warn(
            sink,
            "receipt-fd skipped: settle cutoff expired (known zero bytes written)",
        );
    }
    if frame.len() > PIPE_BUF_LIMIT || !frame.ends_with(b"\n") {
        return drop_warn(
            sink,
            &format!("receipt-fd frame ({} B) invalid or > 512 B", frame.len()),
        );
    }

    let raw = fd.as_raw_fd();
    match os::poll_writable(raw, 0) {
        Ok(PollWrite::Hangup) => {
            return drop_warn(
                sink,
                "receipt-fd closed by reader (POLLHUP/EPIPE; known zero bytes written)",
            );
        }
        Err(e) => {
            return drop_warn(
                sink,
                &format!("receipt-fd poll failed (known zero bytes written): {e}"),
            );
        }
        Ok(PollWrite::Ready | PollWrite::Timeout) => {}
    }

    let Ok(dup) = os::dup_cloexec(raw, 3) else {
        return drop_warn(sink, "receipt-fd dup failed (known zero bytes written)");
    };
    if Instant::now() >= receipt_cutoff {
        return drop_warn(
            sink,
            "receipt-fd skipped: cutoff expired before spawn (known zero bytes written)",
        );
    }

    let claim = Arc::new(AtomicU8::new(CLAIM_PENDING));
    let claim_w = Arc::clone(&claim);
    let owned_frame = frame.to_vec();
    let std_cutoff = receipt_cutoff.into_std();
    let (tx, mut rx) = oneshot::channel();
    #[cfg(test)]
    let (before_claim, before_write, fd_done) = TEST_HOOKS.with(|c| {
        let mut h = c.borrow_mut();
        (
            h.before_fd_claim.take(),
            h.before_fd_write.take(),
            h.fd_done.take(),
        )
    });

    let spawned = std::thread::Builder::new()
        .name("hx-rcpt-fd".to_owned())
        .stack_size(RECEIPT_WORKER_STACK)
        .spawn(move || {
            let res = run_fd_attempt(
                dup.as_raw_fd(),
                fd_class,
                &owned_frame,
                &claim_w,
                std_cutoff,
                #[cfg(test)]
                before_claim.as_deref(),
                #[cfg(test)]
                before_write.as_deref(),
            );
            #[cfg(test)]
            os::set_test_write_witness(None);
            drop(dup);
            let _ = tx.send(res);
            #[cfg(test)]
            if let Some(d) = fd_done {
                *d.0.lock().expect("done lock") = true;
                d.1.notify_all();
            }
        });
    if let Err(e) = spawned {
        return drop_warn(
            sink,
            &format!("receipt-fd worker spawn failed (known zero bytes written): {e}"),
        );
    }

    let mut cutoff_sleep = pin!(tokio::time::sleep_until(receipt_cutoff));
    enum Step {
        Signal(i32),
        Cutoff,
        Done(Result<FdWorkerRes, oneshot::error::RecvError>),
    }

    let step = poll_fn(|cx| {
        if let Some(sig) = poll_signals(cx, sigterm, sigint, sighup, sigquit) {
            Poll::Ready(Step::Signal(sig))
        } else if Instant::now() >= receipt_cutoff || cutoff_sleep.as_mut().poll(cx).is_ready() {
            Poll::Ready(Step::Cutoff)
        } else if let Poll::Ready(res) = std::pin::Pin::new(&mut rx).poll(cx) {
            Poll::Ready(Step::Done(res))
        } else {
            Poll::Pending
        }
    })
    .await;

    match step {
        Step::Done(Ok(FdWorkerRes::Committed)) => {
            finish_done(sink, ReceiptFdOutcome::Committed, None)
        }
        Step::Done(Ok(FdWorkerRes::Dropped(msg))) => drop_warn(sink, &msg),
        Step::Done(Ok(FdWorkerRes::Indeterminate(msg))) => {
            finish_done(sink, ReceiptFdOutcome::Indeterminate, Some(&msg))
        }
        Step::Done(Err(_)) => finish_done(
            sink,
            ReceiptFdOutcome::Indeterminate,
            Some("receipt-fd worker channel closed (uncertain transfer)"),
        ),
        Step::Signal(sig) => cancel_or_abandon(&claim, Some(sig), sink),
        Step::Cutoff => cancel_or_abandon(&claim, None, sink),
    }
}

fn cancel_or_abandon(
    claim: &AtomicU8,
    signal: Option<i32>,
    sink: &mut SinkController,
) -> ReceiptCommitOutcome {
    let why = signal.map_or_else(|| "settle cutoff".to_owned(), |s| format!("signal {s}"));
    let unclaimed = claim
        .compare_exchange(
            CLAIM_PENDING,
            CLAIM_CANCELLED,
            Ordering::SeqCst,
            Ordering::SeqCst,
        )
        .is_ok();
    let (msg, fd_outcome) = if unclaimed {
        (
            format!("receipt-fd cancelled unclaimed on {why} (known zero bytes written)"),
            ReceiptFdOutcome::Dropped,
        )
    } else {
        (
            format!("receipt-fd transfer uncertain on {why}; abandoning worker without retry"),
            ReceiptFdOutcome::WorkerAbandoned,
        )
    };
    sink.warn(&msg);
    ReceiptCommitOutcome::AbortedImmediateExit { signal, fd_outcome }
}

fn run_fd_attempt(
    w_raw: RawFd,
    fd_class: FdClass,
    frame: &[u8],
    claim: &AtomicU8,
    std_cutoff: std::time::Instant,
    #[cfg(test)] before_claim: Option<&(dyn Fn() + Send + Sync)>,
    #[cfg(test)] before_write: Option<&(dyn Fn(RawFd) + Send + Sync)>,
) -> FdWorkerRes {
    let wait_ms = std_cutoff
        .saturating_duration_since(std::time::Instant::now())
        .min(RECEIPT_FD_WAIT_MAX)
        .as_millis() as i32;
    let poll_err = match os::poll_writable(w_raw, wait_ms) {
        Ok(PollWrite::Ready) => None,
        Ok(PollWrite::Timeout) => Some("receipt-fd full (known zero bytes written)".to_owned()),
        Ok(PollWrite::Hangup) => {
            Some("receipt-fd closed by reader (POLLHUP/EPIPE; known zero bytes written)".to_owned())
        }
        Err(e) => Some(format!(
            "receipt-fd poll failed (known zero bytes written): {e}"
        )),
    };
    if let Some(msg) = poll_err {
        return FdWorkerRes::Dropped(msg);
    }

    #[cfg(test)]
    if let Some(h) = before_claim {
        h();
    }

    if std::time::Instant::now() >= std_cutoff
        || claim
            .compare_exchange(
                CLAIM_PENDING,
                CLAIM_CLAIMED,
                Ordering::SeqCst,
                Ordering::SeqCst,
            )
            .is_err()
    {
        return FdWorkerRes::Dropped(
            "receipt-fd cancelled before transfer (known zero bytes written)".to_owned(),
        );
    }

    #[cfg(test)]
    if let Some(h) = before_write {
        h(w_raw);
    }

    let transfer = match fd_class {
        FdClass::Fifo => os::write_raw(w_raw, frame),
        FdClass::Socket => os::send_dontwait(w_raw, frame),
        FdClass::Unsupported => {
            return FdWorkerRes::Dropped("unsupported --receipt-fd descriptor".to_owned());
        }
    };
    match transfer {
        Ok(n) if n == frame.len() => FdWorkerRes::Committed,
        Ok(n) if n > 0 => FdWorkerRes::Indeterminate(format!(
            "receipt-fd partial transfer ({n}/{} bytes) without newline frame; not retried",
            frame.len()
        )),
        Ok(_) => FdWorkerRes::Dropped(
            "receipt-fd zero-byte transfer (known zero bytes written)".to_owned(),
        ),
        Err(e) => FdWorkerRes::Dropped(format!(
            "receipt-fd transfer failed (known zero bytes written): {e}"
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sink::{LaneAccounting, OutputAccounting};
    use std::io::{Read, Seek, SeekFrom, Write};
    use std::os::unix::net::{UnixDatagram, UnixStream};
    use std::sync::atomic::AtomicBool;
    use std::sync::{Barrier, Condvar, Mutex};

    fn make_signals() -> (Signal, Signal, Signal, Signal) {
        (
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).unwrap(),
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::interrupt()).unwrap(),
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::hangup()).unwrap(),
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::quit()).unwrap(),
        )
    }

    fn spawn_pipe_reader(fd: OwnedFd) -> std::thread::JoinHandle<Vec<u8>> {
        std::thread::spawn(move || {
            let mut got = Vec::new();
            let mut buf = [0u8; 4096];
            loop {
                match os::read_raw(fd.as_raw_fd(), &mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => got.extend_from_slice(&buf[..n]),
                }
            }
            got
        })
    }

    /// Fill a private test pipe using temporary `O_NONBLOCK` so host 512 B pipes or capped
    /// buffers never block the setup hook, then restore blocking mode before returning.
    fn fill_pipe_nonblocking_then_restore(fd: RawFd) -> usize {
        assert_eq!(os::get_fd_status_flags(fd).unwrap() & libc::O_NONBLOCK, 0);
        os::set_nonblocking_private(fd, true).unwrap();
        let buf = [b'F'; 512];
        let mut total = 0usize;
        for step in [512usize, 64, 1] {
            loop {
                match os::write_raw(fd, &buf[..step]) {
                    Ok(0) => break,
                    Ok(n) => total += n,
                    Err(e)
                        if e.kind() == std::io::ErrorKind::WouldBlock
                            || e.raw_os_error() == Some(libc::EAGAIN) =>
                    {
                        break;
                    }
                    Err(e) => panic!("unexpected pipe fill error: {e}"),
                }
            }
        }
        os::set_nonblocking_private(fd, false).unwrap();
        assert_eq!(os::get_fd_status_flags(fd).unwrap() & libc::O_NONBLOCK, 0);
        total
    }

    #[test]
    fn v15b_classification_and_rejection_matrix() {
        let dir = std::env::temp_dir().join(format!("hx-v15b-cls-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();

        let (r_p, w_p) = os::pipe_cloexec().unwrap();
        assert_eq!(classify_receipt_fd(w_p.as_raw_fd()), FdClass::Fifo);
        assert_eq!(classify_receipt_fd(r_p.as_raw_fd()), FdClass::Unsupported);

        let (s_r, s_w) = UnixStream::pair().unwrap();
        assert_eq!(classify_receipt_fd(s_w.as_raw_fd()), FdClass::Socket);
        drop((s_r, s_w));
        let (d_r, d_w) = UnixDatagram::pair().unwrap();
        assert_eq!(classify_receipt_fd(d_w.as_raw_fd()), FdClass::Socket);
        drop((d_r, d_w));

        let unconn_dg = UnixDatagram::unbound().unwrap();
        assert_eq!(
            classify_receipt_fd(unconn_dg.as_raw_fd()),
            FdClass::Unsupported
        );
        drop(unconn_dg);

        let reg_p = dir.join("reg.dat");
        let mut reg_f = std::fs::OpenOptions::new()
            .create(true)
            .truncate(true)
            .read(true)
            .write(true)
            .open(&reg_p)
            .unwrap();
        reg_f.write_all(b"EXISTING-DATA").unwrap();
        reg_f.seek(SeekFrom::Start(5)).unwrap();
        let flags_before = os::get_fd_status_flags(reg_f.as_raw_fd()).unwrap();
        let target = prepare_receipt_fd(reg_f.as_raw_fd()).unwrap();
        assert!(matches!(target, ReceiptTarget::Unsupported));
        assert_eq!(reg_f.stream_position().unwrap(), 5);
        assert_eq!(
            os::get_fd_status_flags(reg_f.as_raw_fd()).unwrap(),
            flags_before
        );
        assert_eq!(std::fs::read(&reg_p).unwrap(), b"EXISTING-DATA");
        drop(reg_f);

        let devnull_rw =
            os::open_raw_nofollow(std::path::Path::new("/dev/null"), libc::O_RDWR, 0).unwrap();
        assert_eq!(
            classify_receipt_fd(devnull_rw.as_raw_fd()),
            FdClass::Unsupported
        );
        drop(devnull_rw);
        let dir_fd = os::open_dir(&dir).unwrap();
        assert_eq!(
            classify_receipt_fd(dir_fd.as_raw_fd()),
            FdClass::Unsupported
        );
        drop(dir_fd);

        for std_fd in [libc::STDIN_FILENO, libc::STDOUT_FILENO, libc::STDERR_FILENO] {
            if os::fd_is_valid(std_fd) {
                let dup_std = os::dup_cloexec(std_fd, 3).unwrap();
                assert_eq!(
                    classify_receipt_fd(dup_std.as_raw_fd()),
                    FdClass::Unsupported,
                    "dup({std_fd}) must be rejected as stdio alias"
                );
                drop(dup_std);
            }
        }

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn v15b_max_width_counters_fit_512b_and_identical_on_both_transports() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let max_lane = LaneAccounting {
            total_bytes: u64::MAX,
            forwarded_bytes: u64::MAX - 3_000_000_000_000,
            evicted_bytes: 1_000_000_000_000,
            undrained_ring_bytes: 1_000_000_000_000,
            in_flight_bytes: 1_000_000_000_000,
        };
        let stats = SinkStats {
            stdout_bytes: u64::MAX,
            stderr_bytes: u64::MAX,
            stdout_dropped_bytes: 3_000_000_000_000,
            stderr_dropped_bytes: 3_000_000_000_000,
            stdout_eof: false,
            stderr_eof: false,
            accounting: OutputAccounting {
                stdout: max_lane,
                stderr: max_lane,
            },
        };
        let mut worst = ReceiptPayload::from_stats(
            1,
            "wall_timeout",
            i32::MIN,
            Some(i32::MIN),
            Some(i32::MIN),
            Some(i32::MAX),
            u64::MAX,
            &stats,
            false,
        );
        worst.oa = [[u64::MAX, u64::MAX], [u64::MAX, u64::MAX]];
        worst.stdout_dropped_bytes = u64::MAX;
        worst.stderr_dropped_bytes = u64::MAX;
        let worst_bytes = worst.to_frame_bytes().expect("max-width must fit <= 512 B");
        assert!(worst_bytes.len() <= PIPE_BUF_LIMIT && worst_bytes.ends_with(b"\n"));

        let payload = ReceiptPayload::from_stats(
            1,
            "completed",
            0,
            Some(0),
            None,
            Some(42424),
            123,
            &stats,
            true,
        );
        let expected_bytes = payload.to_frame_bytes().unwrap();

        let (r_fifo, w_fifo) = os::pipe_cloexec().unwrap();
        let (mut s_r, s_w) = UnixStream::pair().unwrap();
        let s_w_owned = OwnedFd::from(s_w);
        let (ro, wo) = os::pipe_cloexec().unwrap();
        let (re, we) = os::pipe_cloexec().unwrap();
        let mut sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());

        let fifo_reader = spawn_pipe_reader(r_fifo);
        let (o_fifo, o_sock) = rt.block_on(async {
            let (mut s1, mut s2, mut s3, mut s4) = make_signals();
            let a = commit_receipt_fd(
                &ReceiptTarget::Ready(w_fifo, FdClass::Fifo),
                &expected_bytes,
                false,
                Instant::now() + Duration::from_millis(90),
                &mut s1,
                &mut s2,
                &mut s3,
                &mut s4,
                &mut sink,
            )
            .await;
            let b = commit_receipt_fd(
                &ReceiptTarget::Ready(s_w_owned, FdClass::Socket),
                &expected_bytes,
                false,
                Instant::now() + Duration::from_millis(90),
                &mut s1,
                &mut s2,
                &mut s3,
                &mut s4,
                &mut sink,
            )
            .await;
            (a, b)
        });
        assert_eq!(
            o_fifo,
            ReceiptCommitOutcome::Done(ReceiptFdOutcome::Committed)
        );
        assert_eq!(
            o_sock,
            ReceiptCommitOutcome::Done(ReceiptFdOutcome::Committed)
        );

        let fifo_got = fifo_reader.join().unwrap();
        let mut sock_got = Vec::new();
        s_r.read_to_end(&mut sock_got).unwrap();
        assert_eq!(fifo_got, expected_bytes);
        assert_eq!(sock_got, expected_bytes);
        drop(sink);
        drop((ro, wo, re, we));
    }

    #[test]
    fn v15b_unclaimed_cutoff_cancel_and_full_pipe_zero_bytes() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        {
            let (r_p, w_p) = os::pipe_cloexec().unwrap();
            let (ro, wo) = os::pipe_cloexec().unwrap();
            let (re, we) = os::pipe_cloexec().unwrap();
            let err_reader = spawn_pipe_reader(re);
            let mut sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());

            let entered = Arc::new(Barrier::new(2));
            let release = Arc::new(Barrier::new(2));
            let (e_c, r_c) = (Arc::clone(&entered), Arc::clone(&release));
            let done = Arc::new((Mutex::new(false), Condvar::new()));
            let hooks = ReceiptTestHooks {
                before_fd_claim: Some(Arc::new(move || {
                    e_c.wait();
                    r_c.wait();
                })),
                fd_done: Some(Arc::clone(&done)),
                ..Default::default()
            };

            TEST_HOOKS.with(|c| *c.borrow_mut() = hooks);
            let target = ReceiptTarget::Ready(w_p, FdClass::Fifo);
            let out = rt.block_on(async {
                let (mut s1, mut s2, mut s3, mut s4) = make_signals();
                let cutoff = Instant::now() + Duration::from_millis(25);
                let fut = commit_receipt_fd(
                    &target,
                    b"{\"schema_version\":1,\"outcome\":\"completed\",\"exit_code\":0}\n",
                    false,
                    cutoff,
                    &mut s1,
                    &mut s2,
                    &mut s3,
                    &mut s4,
                    &mut sink,
                );
                let rel_t = std::thread::spawn(move || {
                    entered.wait();
                    std::thread::sleep(Duration::from_millis(40));
                    release.wait();
                });
                let res = fut.await;
                rel_t.join().unwrap();
                res
            });
            assert_eq!(
                out,
                ReceiptCommitOutcome::AbortedImmediateExit {
                    signal: None,
                    fd_outcome: ReceiptFdOutcome::Dropped,
                }
            );
            {
                let (lock, cvar) = &*done;
                let mut g = lock.lock().unwrap();
                while !*g {
                    g = cvar.wait(g).unwrap();
                }
            }
            drop(target);
            let mut buf = [0u8; 64];
            assert_eq!(os::read_raw(r_p.as_raw_fd(), &mut buf).unwrap(), 0);
            assert!(sink.drain_to_completion_for_test(Duration::from_secs(1)));
            drop(sink);
            drop((wo, we));
            let ebuf = err_reader.join().unwrap();
            assert!(String::from_utf8_lossy(&ebuf).contains("cancelled unclaimed"));
            drop((r_p, ro));
        }

        {
            let (mut s_r, s_w) = UnixStream::pair().unwrap();
            let s_w_dup_holder = s_w.try_clone().unwrap();
            assert_eq!(
                os::get_fd_status_flags(s_w.as_raw_fd()).unwrap() & libc::O_NONBLOCK,
                0
            );
            s_w.set_nonblocking(true).unwrap();
            let fill = [b'P'; 512];
            let mut prefix_len = 0usize;
            for step in [512usize, 64, 1] {
                loop {
                    match os::send_dontwait(s_w.as_raw_fd(), &fill[..step]) {
                        Ok(0) => break,
                        Ok(n) => prefix_len += n,
                        Err(e)
                            if e.kind() == std::io::ErrorKind::WouldBlock
                                || e.raw_os_error() == Some(libc::EAGAIN) =>
                        {
                            break;
                        }
                        Err(e) => panic!("unexpected socket fill error: {e}"),
                    }
                }
            }
            s_w.set_nonblocking(false).unwrap();
            assert!(prefix_len > 0);
            assert_eq!(
                os::get_fd_status_flags(s_w.as_raw_fd()).unwrap() & libc::O_NONBLOCK,
                0
            );

            let mut frame = vec![b'J'; 199];
            frame.push(b'\n');
            let (ro, wo) = os::pipe_cloexec().unwrap();
            let (re, we) = os::pipe_cloexec().unwrap();
            let err_reader = spawn_pipe_reader(re);
            let mut sink = SinkController::with_fds(40, wo.as_raw_fd(), we.as_raw_fd());
            let target = ReceiptTarget::Ready(OwnedFd::from(s_w), FdClass::Socket);

            let out = rt.block_on(async {
                let (mut s1, mut s2, mut s3, mut s4) = make_signals();
                commit_receipt_fd(
                    &target,
                    &frame,
                    false,
                    Instant::now() + Duration::from_millis(85),
                    &mut s1,
                    &mut s2,
                    &mut s3,
                    &mut s4,
                    &mut sink,
                )
                .await
            });
            assert!(matches!(
                out,
                ReceiptCommitOutcome::Done(
                    ReceiptFdOutcome::Dropped | ReceiptFdOutcome::Indeterminate
                ) | ReceiptCommitOutcome::AbortedImmediateExit {
                    fd_outcome: ReceiptFdOutcome::WorkerAbandoned | ReceiptFdOutcome::Dropped,
                    ..
                }
            ));
            drop(target);
            s_r.set_nonblocking(true).unwrap();
            let mut got = Vec::new();
            let mut rbuf = [0u8; 4096];
            loop {
                match s_r.read(&mut rbuf) {
                    Ok(0) => break,
                    Ok(n) => got.extend_from_slice(&rbuf[..n]),
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
                    Err(e) => panic!("unexpected read err: {e}"),
                }
            }
            assert!(!got[prefix_len..].ends_with(b"\n"));
            assert_eq!(
                os::send_dontwait(s_w_dup_holder.as_raw_fd(), b"ALIVE").unwrap(),
                5
            );
            drop(sink);
            drop((s_w_dup_holder, s_r, ro, wo, we));
            let _ = err_reader.join().unwrap();
        }
    }

    /// Pre-fill a private test pipe to capacity and drain `leave_free` bytes so the pipe has
    /// bounded remaining headroom (simulating a pressured 512 B or non-expanding pipe) in blocking mode.
    fn prefill_pipe_leaving_free(r_fd: RawFd, w_fd: RawFd, leave_free: usize) -> usize {
        let cap = fill_pipe_nonblocking_then_restore(w_fd);
        let to_drain = leave_free.min(cap);
        let mut drained = 0usize;
        let mut scratch = [0u8; 4096];
        while drained < to_drain {
            let want = (to_drain - drained).min(scratch.len());
            let n = os::read_raw(r_fd, &mut scratch[..want]).unwrap();
            assert!(n > 0);
            drained += n;
        }
        cap - drained
    }

    #[test]
    fn test_receipt_fd_concurrent_pipe_fill_after_pollout() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        os::install_nonrestarting_sigusr1().unwrap();

        // Exercise both roomy and pressured (512 B remaining headroom, non-expanding 16 KiB
        // headroom, and <PIPE_BUF headroom) pipe conditions cleanly without blocking setup.
        for headroom in [None, Some(512usize), Some(123), Some(16_384)] {
            let (r_p, w_p) = os::pipe_cloexec().unwrap();
            if let Some(free) = headroom {
                let _ = prefill_pipe_leaving_free(r_p.as_raw_fd(), w_p.as_raw_fd(), free);
            }
            let filled = fill_pipe_nonblocking_then_restore(w_p.as_raw_fd());
            assert!(filled > 0, "headroom={headroom:?}: expected non-zero fill");
            assert_eq!(os::poll_out_strict_eintr_retry(w_p.as_raw_fd()).unwrap(), 0);
            assert_eq!(
                os::get_fd_status_flags(w_p.as_raw_fd()).unwrap() & libc::O_NONBLOCK,
                0
            );
        }

        for pressured_headroom in [None, Some(512usize)] {
            let (r_rcpt, w_rcpt) = os::pipe_cloexec().unwrap();
            if let Some(free_bytes) = pressured_headroom {
                let _ =
                    prefill_pipe_leaving_free(r_rcpt.as_raw_fd(), w_rcpt.as_raw_fd(), free_bytes);
            }
            let (r_out, w_out) = os::pipe_cloexec().unwrap();
            let (r_err, w_err) = os::pipe_cloexec().unwrap();
            let err_reader = spawn_pipe_reader(r_err);
            let mut sink = SinkController::with_fds(40, w_out.as_raw_fd(), w_err.as_raw_fd());

            let mut payload = vec![b'R'; 511];
            payload.push(b'\n');
            let base_clock = std::time::Instant::now();
            let done = Arc::new((Mutex::new(false), Condvar::new()));
            let witness_slot: Arc<Mutex<Option<Arc<os::WriteWitness>>>> =
                Arc::new(Mutex::new(None));
            let active_tid: Arc<Mutex<Option<os::PthreadHandle>>> = Arc::new(Mutex::new(None));
            let stop_sender = Arc::new(AtomicBool::new(false));

            let (tid_s, wit_s, stop_s) = (
                Arc::clone(&active_tid),
                Arc::clone(&witness_slot),
                Arc::clone(&stop_sender),
            );
            let sig_sender = std::thread::spawn(move || {
                while !stop_s.load(Ordering::SeqCst) {
                    if wit_s
                        .lock()
                        .unwrap()
                        .as_ref()
                        .is_some_and(|w| w.eintr_ns.load(Ordering::SeqCst) > 0)
                    {
                        break;
                    }
                    if let Some(tid) = *tid_s.lock().unwrap() {
                        let _ = os::pthread_kill_sigusr1(tid);
                    }
                    std::thread::sleep(Duration::from_millis(1));
                }
            });

            let (wit_h, tid_h) = (Arc::clone(&witness_slot), Arc::clone(&active_tid));
            let hooks = ReceiptTestHooks {
                before_fd_write: Some(Arc::new(move |dup_raw| {
                    let total = fill_pipe_nonblocking_then_restore(dup_raw);
                    assert!(total > 0);
                    assert_eq!(os::poll_out_strict_eintr_retry(dup_raw).unwrap(), 0);
                    os::unblock_sigusr1();
                    let w = Arc::new(os::WriteWitness::new(dup_raw, base_clock));
                    os::set_test_write_witness(Some(Arc::clone(&w)));
                    *wit_h.lock().unwrap() = Some(w);
                    *tid_h.lock().unwrap() = Some(os::pthread_self_handle());
                })),
                fd_done: Some(Arc::clone(&done)),
                ..Default::default()
            };

            TEST_HOOKS.with(|c| *c.borrow_mut() = hooks);
            let target = ReceiptTarget::Ready(w_rcpt, FdClass::Fifo);
            let t0 = std::time::Instant::now();
            let cutoff = Instant::now() + Duration::from_millis(60);
            let cutoff_ns = cutoff
                .into_std()
                .saturating_duration_since(base_clock)
                .as_nanos() as u64;
            let outcome = rt.block_on(async {
                let (mut s1, mut s2, mut s3, mut s4) = make_signals();
                commit_receipt_fd(
                    &target, &payload, false, cutoff, &mut s1, &mut s2, &mut s3, &mut s4, &mut sink,
                )
                .await
            });
            let elapsed = t0.elapsed();

            *active_tid.lock().unwrap() = None;
            stop_sender.store(true, Ordering::SeqCst);
            sig_sender.join().unwrap();

            let wit = witness_slot.lock().unwrap().clone().unwrap();
            let attempt_ns = wit.first_attempt_ns.load(Ordering::SeqCst);
            let eintr_ns = wit.eintr_ns.load(Ordering::SeqCst);
            let retry_ns = wit.retry_ns.load(Ordering::SeqCst);
            assert!(
                attempt_ns > 0
                    && eintr_ns >= attempt_ns
                    && retry_ns >= eintr_ns
                    && retry_ns < cutoff_ns
            );
            assert!(!*done.0.lock().unwrap());
            assert_eq!(
                outcome,
                ReceiptCommitOutcome::AbortedImmediateExit {
                    signal: None,
                    fd_outcome: ReceiptFdOutcome::WorkerAbandoned,
                }
            );
            assert!(elapsed <= Duration::from_millis(100));

            drop(r_rcpt);
            {
                let (lock, cvar) = &*done;
                let dl = std::time::Instant::now() + Duration::from_secs(2);
                let mut finished = lock.lock().unwrap();
                while !*finished {
                    finished = cvar
                        .wait_timeout(finished, dl - std::time::Instant::now())
                        .unwrap()
                        .0;
                }
            }
            if let ReceiptTarget::Ready(w_rcpt, _) = target {
                assert_eq!(
                    os::get_fd_status_flags(w_rcpt.as_raw_fd()).unwrap() & libc::O_NONBLOCK,
                    0
                );
                drop(w_rcpt);
            }
            assert!(sink.drain_to_completion_for_test(Duration::from_secs(1)));
            assert!(sink.wait_worker_finished_for_test(Duration::from_secs(1)));
            drop(sink);
            drop((r_out, w_out, w_err));
            let _ = err_reader.join().unwrap();
        }
    }
}
