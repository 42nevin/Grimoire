//! Topology-aware lazy output sinks (`64 KiB` stacks, zero caller `O_NONBLOCK` mutation):
//! - Classifies inherited stdout/stderr via `os::same_file_identity(fd1, fd2)` before reuse:
//!   proven distinct -> two decoupled lazy writers (`hx-sink-out`, `hx-sink-err`);
//!   shared or ambiguous -> one ordered arbiter (`hx-sink-shared`) preserving lane FD and FIFO
//!   admission order (`<= 512 B` chunks on shared pipes).
//! - Regular-file (`S_ISREG`) lanes backpressure in-process via `ReadCredit::{Ready, Paused}` and
//!   `backpressure_waker` (`<= 512 KiB` per lane including in-flight, zero eviction while healthy;
//!   `ENOSPC`/`EIO` wakes and drains to counted discard).
//! - Reserved priority alert slot: inhibits diagnostic-lane bulk at timeout, delivers timeout alert
//!   at the next chunk boundary (`<= 1` chunk ahead), and reuses the slot for incomplete-delivery
//!   warnings without overwriting a pending timeout.
//! - Exact per-lane byte conservation frozen once (`EOF` tracked separately, diagnostics excluded,
//!   never revised on late completion); warns even at rc 0 on loss, uncertainty, or missing EOF.

use std::collections::VecDeque;
use std::future::{Future, poll_fn};
use std::os::fd::RawFd;
use std::pin::pin;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::task::{Context, Poll, Waker};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use serde::Serialize;
use tokio::signal::unix::Signal;
use tokio::sync::Notify;

use crate::os::{self, PollWrite};

pub const MAX_LANE_BYTES: usize = 512 * 1024;
pub const PIPE_BUF_FRAME: usize = 512;
const PIPE_SINGLE_LANE_CHUNK: usize = 4 * 1024;
const WORKER_STACK_BUF_BYTES: usize = 16 * 1024;
const SINK_WORKER_STACK: usize = 65_536;
const MAX_OTHER_WARNINGS: usize = 16;

/// Credit-aware read seam for backpressured sinks (`S_ISREG` pause/resume).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReadCredit {
    /// Lane may read up to `usize` bytes on this poll turn.
    Ready(usize),
    /// Lane is paused until sink write credit wakes the registered task waker.
    Paused,
}

/// Exact per-lane output accounting (`total == forwarded + evicted + undrained_ring + in_flight`).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct LaneAccounting {
    pub total_bytes: u64,
    pub forwarded_bytes: u64,
    pub evicted_bytes: u64,
    pub undrained_ring_bytes: u64,
    pub in_flight_bytes: u64,
}

impl LaneAccounting {
    pub fn dropped_total(&self) -> u64 {
        self.evicted_bytes
            .saturating_add(self.undrained_ring_bytes)
            .saturating_add(self.in_flight_bytes)
    }
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct OutputAccounting {
    pub stdout: LaneAccounting,
    pub stderr: LaneAccounting,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SinkStats {
    pub stdout_bytes: u64,
    pub stderr_bytes: u64,
    pub stdout_dropped_bytes: u64,
    pub stderr_dropped_bytes: u64,
    pub stdout_eof: bool,
    pub stderr_eof: bool,
    pub accounting: OutputAccounting,
}

/// Fixed in-place `512 KiB` circular byte ring lazily allocated once on the heap,
/// with oldest-span FIFO sequence tracking and exact `LaneAccounting` across unlocked writes.
#[derive(Default)]
struct FixedRing {
    buf: Option<Box<[u8; MAX_LANE_BYTES]>>,
    head: usize,
    len: usize,
    base_seq: u64,
    total_bytes: u64,
    forwarded_bytes: u64,
    evicted_bytes: u64,
    undrained_frozen: u64,
    in_flight_seq: u64,
    in_flight_len: usize,
    /// Evicted prefix of the current in-flight slice captured BEFORE the first `clear_as_undrained()`.
    in_flight_evicted_prefix: Option<u64>,
    /// FIFO admission spans `(admit_seq, byte_len)` summing to `self.len`.
    spans: VecDeque<(u64, usize)>,
}

impl FixedRing {
    fn ensure_buf(&mut self) -> &mut [u8; MAX_LANE_BYTES] {
        self.buf.get_or_insert_with(|| {
            vec![0u8; MAX_LANE_BYTES]
                .into_boxed_slice()
                .try_into()
                .expect("exact MAX_LANE_BYTES allocation")
        })
    }

    fn trim_spans_front(&mut self, mut drop_n: usize) {
        while drop_n > 0 {
            let Some(front) = self.spans.front_mut() else {
                break;
            };
            if front.1 <= drop_n {
                drop_n -= front.1;
                self.spans.pop_front();
            } else {
                front.1 -= drop_n;
                break;
            }
        }
    }

    fn push_span_back(&mut self, admit_seq: u64, n: usize) {
        if n == 0 {
            return;
        }
        if let Some(back) = self.spans.back_mut()
            && back.0 == admit_seq
        {
            back.1 += n;
        } else {
            self.spans.push_back((admit_seq, n));
        }
    }

    fn oldest_admit_seq(&self) -> u64 {
        self.spans.front().map_or(u64::MAX, |&(seq, _)| seq)
    }

    fn front_span_len(&self) -> usize {
        self.spans.front().map_or(self.len, |&(_, n)| n)
    }

    fn in_flight_overlap(&self) -> usize {
        if self.in_flight_len > 0 {
            self.base_seq
                .saturating_sub(self.in_flight_seq)
                .min(self.in_flight_len as u64) as usize
        } else {
            0
        }
    }

    fn used_bytes(&self) -> usize {
        self.len.saturating_add(self.in_flight_overlap())
    }

    fn push_bytes(&mut self, data: &[u8], admit_seq: u64) {
        if data.is_empty() {
            return;
        }
        self.total_bytes = self.total_bytes.saturating_add(data.len() as u64);
        let overlap = self.in_flight_overlap();
        if self.len.saturating_add(overlap).saturating_add(data.len()) > MAX_LANE_BYTES {
            // Keep undrained_ring + in_flight <= MAX_LANE_BYTES unconditionally during refill.
            let cap = MAX_LANE_BYTES.saturating_sub(self.in_flight_len);
            if data.len() >= cap {
                let overflow = self.len.saturating_add(data.len() - cap);
                self.evicted_bytes = self.evicted_bytes.saturating_add(overflow as u64);
                self.base_seq = self.base_seq.saturating_add(overflow as u64);
                let buf = self.ensure_buf();
                buf[..cap].copy_from_slice(&data[data.len() - cap..]);
                self.head = 0;
                self.len = cap;
                self.spans.clear();
                self.push_span_back(admit_seq, cap);
                return;
            }
            let evict = self.len + data.len() - cap;
            self.head = (self.head + evict) % MAX_LANE_BYTES;
            self.len -= evict;
            self.evicted_bytes = self.evicted_bytes.saturating_add(evict as u64);
            self.base_seq = self.base_seq.saturating_add(evict as u64);
            self.trim_spans_front(evict);
        }

        let write_pos = (self.head + self.len) % MAX_LANE_BYTES;
        let first = data.len().min(MAX_LANE_BYTES - write_pos);
        let buf = self.ensure_buf();
        buf[write_pos..write_pos + first].copy_from_slice(&data[..first]);
        if first < data.len() {
            buf[..data.len() - first].copy_from_slice(&data[first..]);
        }
        self.len += data.len();
        self.push_span_back(admit_seq, data.len());
    }

    fn record_dropped_direct(&mut self, n: usize) {
        let nu = n as u64;
        self.total_bytes = self.total_bytes.saturating_add(nu);
        self.undrained_frozen = self.undrained_frozen.saturating_add(nu);
        self.base_seq = self.base_seq.saturating_add(nu);
    }

    fn is_empty(&self) -> bool {
        self.len == 0
    }

    fn peek_into(
        &mut self,
        dst: &mut [u8],
        max_len: usize,
        respect_span: bool,
        line_aware: bool,
    ) -> (u64, usize) {
        let Some(ref buf) = self.buf else {
            return (self.base_seq, 0);
        };
        let span_cap = if respect_span {
            self.front_span_len()
        } else {
            self.len
        };
        let limit = self.len.min(max_len).min(dst.len()).min(span_cap);
        if limit == 0 {
            return (self.base_seq, 0);
        }
        let first = limit.min(MAX_LANE_BYTES - self.head);
        dst[..first].copy_from_slice(&buf[self.head..self.head + first]);
        if first < limit {
            dst[first..limit].copy_from_slice(&buf[..limit - first]);
        }
        let chosen = if line_aware && let Some(nl) = memchr::memrchr(b'\n', &dst[..limit]) {
            nl + 1
        } else {
            limit
        };
        self.in_flight_seq = self.base_seq;
        self.in_flight_len = chosen;
        self.in_flight_evicted_prefix = None;
        (self.base_seq, chosen)
    }

    fn clear_in_flight(&mut self) {
        self.in_flight_len = 0;
        self.in_flight_evicted_prefix = None;
    }

    fn consume_from(&mut self, peeked_seq: u64, written: usize) {
        let saved_evicted = self.in_flight_evicted_prefix.take();
        let flight = self.in_flight_len as u64;
        self.in_flight_len = 0;
        let written_u64 = written as u64;
        self.forwarded_bytes = self.forwarded_bytes.saturating_add(written_u64);

        let peeked_end = peeked_seq.saturating_add(written_u64);
        let shifted = self.base_seq.saturating_sub(peeked_seq).min(written_u64);
        let e =
            saved_evicted.unwrap_or_else(|| flight.min(self.base_seq.saturating_sub(peeked_seq)));
        let from_evicted = shifted.min(e).min(self.evicted_bytes);
        self.evicted_bytes -= from_evicted;
        self.undrained_frozen -= (shifted - from_evicted).min(self.undrained_frozen);

        let drop_n = (peeked_end.saturating_sub(self.base_seq) as usize).min(self.len);
        self.head = (self.head + drop_n) % MAX_LANE_BYTES;
        self.len -= drop_n;
        self.base_seq = self.base_seq.saturating_add(drop_n as u64);
        self.trim_spans_front(drop_n);
    }

    fn clear_as_undrained(&mut self) {
        if self.in_flight_len > 0 && self.in_flight_evicted_prefix.is_none() {
            let e =
                (self.in_flight_len as u64).min(self.base_seq.saturating_sub(self.in_flight_seq));
            self.in_flight_evicted_prefix = Some(e);
        }
        if self.len > 0 {
            self.undrained_frozen = self.undrained_frozen.saturating_add(self.len as u64);
            self.base_seq = self.base_seq.saturating_add(self.len as u64);
            self.head = 0;
            self.len = 0;
            self.spans.clear();
        }
    }

    fn accounting(&self) -> LaneAccounting {
        let flight = self.in_flight_len as u64;
        let overlap = self.in_flight_overlap() as u64;
        let e = self.in_flight_evicted_prefix.unwrap_or(overlap);
        let from_evicted = overlap.min(e).min(self.evicted_bytes);
        let eff_evicted = self.evicted_bytes - from_evicted;
        let eff_frozen =
            self.undrained_frozen - (overlap - from_evicted).min(self.undrained_frozen);
        let live_flight = flight.saturating_sub(overlap).min(self.len as u64);
        let acct = LaneAccounting {
            total_bytes: self.total_bytes,
            forwarded_bytes: self.forwarded_bytes,
            evicted_bytes: eff_evicted,
            undrained_ring_bytes: eff_frozen.saturating_add((self.len as u64) - live_flight),
            in_flight_bytes: flight,
        };
        debug_assert_eq!(
            acct.total_bytes,
            acct.forwarded_bytes + acct.dropped_total()
        );
        acct
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum AlertSlot {
    Priority(usize),
    Other,
}

/// Reserved priority alert channel: slot 0 = timeout alert (never overwritten),
/// slot 1 = incomplete-delivery warning (reuses priority path when slot 0 empty),
/// followed by bounded general warnings.
#[derive(Default)]
struct AlertChannel {
    priority: [Option<Vec<u8>>; 2],
    other: VecDeque<Vec<u8>>,
}

impl AlertChannel {
    fn is_empty(&self) -> bool {
        self.priority[0].is_none() && self.priority[1].is_none() && self.other.is_empty()
    }

    fn set_slot(&mut self, idx: usize, msg: Vec<u8>) {
        if !msg.is_empty() && self.priority[idx].is_none() {
            self.priority[idx] = Some(msg);
        }
    }

    fn push_other(&mut self, msg: Vec<u8>) {
        if !msg.is_empty() && self.other.len() < MAX_OTHER_WARNINGS {
            self.other.push_back(msg);
        }
    }

    fn peek_front(&self) -> Option<(AlertSlot, &[u8])> {
        for (i, slot) in self.priority.iter().enumerate() {
            if let Some(buf) = slot.as_deref() {
                return Some((AlertSlot::Priority(i), buf));
            }
        }
        self.other.front().map(|b| (AlertSlot::Other, b.as_slice()))
    }

    fn advance(&mut self, slot: AlertSlot, n: usize) {
        let buf = match slot {
            AlertSlot::Priority(i) => self.priority[i].as_mut(),
            AlertSlot::Other => self.other.front_mut(),
        };
        if let Some(b) = buf {
            if n < b.len() {
                b.drain(..n);
            } else if let AlertSlot::Priority(i) = slot {
                self.priority[i] = None;
            } else {
                self.other.pop_front();
            }
        }
    }

    fn clear(&mut self) {
        self.priority = [None, None];
        self.other.clear();
    }
}

/// One output lane (index 0 = stdout, index 1 = stderr).
struct LaneCore {
    fd: RawFd,
    pipe_like: bool,
    is_reg: bool,
    ring: FixedRing,
    broken: bool,
    backpressure_waker: Option<Waker>,
}

impl LaneCore {
    fn new(fd: RawFd, stat: Option<os::FileStat>) -> Self {
        Self {
            fd,
            pipe_like: stat.is_none_or(|s| s.is_fifo() || s.is_sock()),
            is_reg: stat.is_some_and(|s| s.is_reg()),
            ring: FixedRing::default(),
            broken: false,
            backpressure_waker: None,
        }
    }

    fn available_credit(&self, max_bytes: usize, drop_bulk: bool) -> usize {
        if !self.is_reg || self.broken || drop_bulk {
            max_bytes
        } else {
            MAX_LANE_BYTES
                .saturating_sub(self.ring.used_bytes())
                .min(max_bytes)
        }
    }

    fn mark_broken(&mut self) -> Option<Waker> {
        self.ring.clear_in_flight();
        self.ring.clear_as_undrained();
        self.broken = true;
        self.backpressure_waker.take()
    }
}

/// Parameterized worker state shared by decoupled (1 lane) and shared-arbiter (2 lanes) topologies.
#[derive(Default)]
struct WorkerState {
    lanes: [Option<LaneCore>; 2],
    alerts: AlertChannel,
    alert_dest: Option<(RawFd, bool)>,
    alert_broken: bool,
    is_shared: bool,
    bytes_forwarded: u64,
    prefer_err_tiebreak: bool,
    drop_bulk_output: bool,
    bulk_deadline: Option<Instant>,
    draining: bool,
    abort: bool,
    finished: bool,
}

impl WorkerState {
    fn new(
        lanes: [Option<LaneCore>; 2],
        alert_dest: Option<(RawFd, bool)>,
        is_shared: bool,
    ) -> Self {
        Self {
            lanes,
            alert_dest,
            alert_broken: alert_dest.is_none(),
            is_shared,
            ..Self::default()
        }
    }

    fn clamp_bulk_deadline(&mut self, dl: Instant) {
        self.bulk_deadline = Some(self.bulk_deadline.map_or(dl, |prev| prev.min(dl)));
    }

    fn bulk_expired(&self) -> bool {
        self.bulk_deadline.is_some_and(|dl| Instant::now() >= dl)
    }

    fn lane(&self, idx: usize) -> &LaneCore {
        self.lanes[idx].as_ref().expect("configured lane")
    }

    fn lane_mut(&mut self, idx: usize) -> &mut LaneCore {
        self.lanes[idx].as_mut().expect("configured lane")
    }

    fn freeze_all_lanes(&mut self) -> [Option<Waker>; 2] {
        self.drop_bulk_output = true;
        let mut wakers = [None, None];
        for (i, slot) in self.lanes.iter_mut().enumerate() {
            if let Some(lane) = slot.as_mut() {
                lane.ring.clear_as_undrained();
                wakers[i] = lane.backpressure_waker.take();
            }
        }
        wakers
    }

    fn lane_bulk_done(&self, l: &LaneCore, inhibited: bool) -> bool {
        l.broken
            || self.drop_bulk_output
            || ((inhibited || self.bulk_expired()) && l.ring.in_flight_len == 0)
            || (l.ring.is_empty() && l.ring.in_flight_len == 0)
    }

    fn bulk_done(&self, inhibited: bool) -> bool {
        self.finished
            || self
                .lanes
                .iter()
                .flatten()
                .all(|l| self.lane_bulk_done(l, inhibited))
    }

    fn any_active_pipe_blocked(&self, inhibited: bool) -> bool {
        self.lanes.iter().flatten().any(|l| {
            !self.lane_bulk_done(l, inhibited)
                && l.pipe_like
                && !matches!(os::poll_writable(l.fd, 0), Ok(PollWrite::Ready))
        })
    }
}

struct WorkerNode {
    name: &'static str,
    pair: Arc<(Mutex<WorkerState>, Condvar)>,
    done_notify: Arc<Notify>,
    bulk_inhibited: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
}

impl WorkerNode {
    fn new(name: &'static str, state: WorkerState) -> Self {
        Self {
            name,
            pair: Arc::new((Mutex::new(state), Condvar::new())),
            done_notify: Arc::new(Notify::new()),
            bulk_inhibited: Arc::new(AtomicBool::new(false)),
            handle: None,
        }
    }

    fn ensure_started(
        &mut self,
        #[cfg(test)] before_write: Option<Arc<dyn Fn(RawFd) + Send + Sync>>,
    ) {
        if self.handle.is_some() {
            return;
        }
        let (pair_c, notify_c, inhib_c) = (
            Arc::clone(&self.pair),
            Arc::clone(&self.done_notify),
            Arc::clone(&self.bulk_inhibited),
        );
        if let Ok(h) = std::thread::Builder::new()
            .name(self.name.to_owned())
            .stack_size(SINK_WORKER_STACK)
            .spawn(move || {
                worker_loop(
                    pair_c,
                    notify_c,
                    inhib_c,
                    #[cfg(test)]
                    before_write,
                );
            })
        {
            self.handle = Some(h);
        }
    }

    fn abort_now(&mut self) -> bool {
        self.bulk_inhibited.store(true, Ordering::Release);
        let (fin, wakers) = {
            let mut st = self.pair.0.lock().expect("sink mutex");
            let wakers = st.freeze_all_lanes();
            st.draining = true;
            st.abort = true;
            self.pair.1.notify_all();
            (st.finished, wakers)
        };
        wake_all(wakers);
        let _ = self.handle.take();
        fin
    }

    /// Freeze bulk and enter alert-drain mode. Returns `Some(clean)` if already done or aborted
    /// immediately (no writable pending alerts), or `None` when caller should wait briefly for alerts.
    fn begin_alert_drain(&mut self) -> Option<bool> {
        if self.handle.is_none() {
            return Some(true);
        }
        self.bulk_inhibited.store(true, Ordering::Release);
        let (done, alert_dest, empty, wakers) = {
            let mut st = self.pair.0.lock().expect("sink mutex");
            let wakers = st.freeze_all_lanes();
            st.draining = true;
            self.pair.1.notify_all();
            (st.finished, st.alert_dest, st.alerts.is_empty(), wakers)
        };
        wake_all(wakers);
        if done {
            let _ = self.handle.take();
            Some(true)
        } else if empty
            || !alert_dest.is_some_and(|(fd, pl)| {
                !pl || matches!(os::poll_writable(fd, 0), Ok(PollWrite::Ready))
            })
        {
            Some(self.abort_now())
        } else {
            None
        }
    }
}

fn wake_all(wakers: [Option<Waker>; 2]) {
    for w in wakers.into_iter().flatten() {
        w.wake();
    }
}

pub struct SinkController {
    out_worker: WorkerNode,
    err_worker: Option<WorkerNode>,
    shared_dest: bool,
    admit_seq: AtomicU64,
    stdout_eof: bool,
    stderr_eof: bool,
    frozen: Option<SinkStats>,
    #[cfg(test)]
    test_before_write: Option<Arc<dyn Fn(RawFd) + Send + Sync>>,
    #[cfg(test)]
    test_on_finish_first_pending: Option<Arc<dyn Fn() + Send + Sync>>,
    #[cfg(test)]
    test_pause_stdout_credit: bool,
}

impl SinkController {
    pub fn new(tail_lines: usize) -> Self {
        Self::with_fds(tail_lines, libc::STDOUT_FILENO, libc::STDERR_FILENO)
    }

    pub fn with_fds(_tail_lines: usize, stdout_fd: RawFd, stderr_fd: RawFd) -> Self {
        let st1 = os::fstat(stdout_fd).ok();
        let st2 = os::fstat(stderr_fd).ok();
        let shared_dest = !matches!(os::same_file_identity(stdout_fd, stderr_fd), Some(false));
        let out_lane = LaneCore::new(stdout_fd, st1);
        let err_lane = LaneCore::new(stderr_fd, st2);
        let alert_dest = Some((stderr_fd, err_lane.pipe_like));

        let (out_worker, err_worker) = if shared_dest {
            (
                WorkerNode::new(
                    "hx-sink-shared",
                    WorkerState::new([Some(out_lane), Some(err_lane)], alert_dest, true),
                ),
                None,
            )
        } else {
            (
                WorkerNode::new(
                    "hx-sink-out",
                    WorkerState::new([Some(out_lane), None], None, false),
                ),
                Some(WorkerNode::new(
                    "hx-sink-err",
                    WorkerState::new([None, Some(err_lane)], alert_dest, false),
                )),
            )
        };

        Self {
            out_worker,
            err_worker,
            shared_dest,
            admit_seq: AtomicU64::new(1),
            stdout_eof: false,
            stderr_eof: false,
            frozen: None,
            #[cfg(test)]
            test_before_write: None,
            #[cfg(test)]
            test_on_finish_first_pending: None,
            #[cfg(test)]
            test_pause_stdout_credit: false,
        }
    }

    #[cfg(test)]
    pub fn set_test_pause_stdout_credit(&mut self, paused: bool) {
        self.test_pause_stdout_credit = paused;
    }

    #[cfg(test)]
    pub fn set_test_before_write(&mut self, hook: Arc<dyn Fn(RawFd) + Send + Sync>) {
        self.test_before_write = Some(hook);
    }

    #[cfg(test)]
    pub fn set_test_on_finish_first_pending(&mut self, hook: Arc<dyn Fn() + Send + Sync>) {
        self.test_on_finish_first_pending = Some(hook);
    }

    #[allow(dead_code)]
    pub fn is_shared_dest(&self) -> bool {
        self.shared_dest
    }

    fn workers(&self) -> impl Iterator<Item = &WorkerNode> {
        std::iter::once(&self.out_worker).chain(self.err_worker.iter())
    }

    fn workers_mut(&mut self) -> impl Iterator<Item = &mut WorkerNode> {
        std::iter::once(&mut self.out_worker).chain(self.err_worker.iter_mut())
    }

    fn worker_for(&self, is_stdout: bool) -> (&WorkerNode, usize) {
        if is_stdout || self.err_worker.is_none() {
            (&self.out_worker, usize::from(!is_stdout))
        } else {
            (self.err_worker.as_ref().expect("err worker"), 1)
        }
    }

    /// Lock-free inhibition of diagnostic-lane bulk at timeout (zero wait before TERM).
    pub fn inhibit_diagnostic_bulk(&self) {
        self.err_worker
            .as_ref()
            .unwrap_or(&self.out_worker)
            .bulk_inhibited
            .store(true, Ordering::Release);
    }

    pub fn poll_read_credit(
        &self,
        is_stdout: bool,
        max_bytes: usize,
        cx: &mut Context<'_>,
    ) -> ReadCredit {
        self.query_read_credit(is_stdout, max_bytes, Some(cx))
    }

    pub fn available_read_credit(&self, is_stdout: bool, max_bytes: usize) -> ReadCredit {
        self.query_read_credit(is_stdout, max_bytes, None)
    }

    fn query_read_credit(
        &self,
        is_stdout: bool,
        max_bytes: usize,
        cx: Option<&mut Context<'_>>,
    ) -> ReadCredit {
        #[cfg(test)]
        if is_stdout && self.test_pause_stdout_credit {
            return ReadCredit::Paused;
        }
        let (worker, idx) = self.worker_for(is_stdout);
        let mut st = worker.pair.0.lock().expect("sink mutex");
        let drop_bulk = st.drop_bulk_output;
        let lane = st.lane_mut(idx);
        let mut avail = lane.available_credit(max_bytes, drop_bulk);
        if avail == 0 {
            if let Some(cx) = cx {
                lane.backpressure_waker = Some(cx.waker().clone());
            }
            avail = lane.available_credit(max_bytes, drop_bulk);
        }
        if avail > 0 {
            lane.backpressure_waker = None;
            ReadCredit::Ready(avail)
        } else {
            ReadCredit::Paused
        }
    }

    pub fn note_lane_eof(&mut self, is_stdout: bool) {
        if is_stdout {
            self.stdout_eof = true;
        } else {
            self.stderr_eof = true;
        }
    }

    fn build_stats(&self, accounting: OutputAccounting) -> SinkStats {
        SinkStats {
            stdout_bytes: accounting.stdout.total_bytes,
            stderr_bytes: accounting.stderr.total_bytes,
            stdout_dropped_bytes: accounting.stdout.dropped_total(),
            stderr_dropped_bytes: accounting.stderr.dropped_total(),
            stdout_eof: self.stdout_eof,
            stderr_eof: self.stderr_eof,
            accounting,
        }
    }

    /// Returns frozen accounting once frozen (never revised on late completion), or live stats beforehand.
    pub fn stats(&self) -> SinkStats {
        if let Some(frozen) = self.frozen {
            return frozen;
        }
        let lane_acct = |is_stdout| {
            let (w, idx) = self.worker_for(is_stdout);
            w.pair
                .0
                .lock()
                .expect("sink mutex")
                .lane(idx)
                .ring
                .accounting()
        };
        self.build_stats(OutputAccounting {
            stdout: lane_acct(true),
            stderr: lane_acct(false),
        })
    }

    fn push_lane(&mut self, is_stdout: bool, data: &[u8]) {
        if data.is_empty() {
            return;
        }
        let seq = if self.shared_dest {
            self.admit_seq.fetch_add(1, Ordering::Relaxed)
        } else {
            0
        };
        let idx = usize::from(!is_stdout);
        #[cfg(test)]
        let hook = self.test_before_write.clone();
        let worker = if is_stdout || self.err_worker.is_none() {
            &mut self.out_worker
        } else {
            self.err_worker.as_mut().expect("err worker")
        };
        let notify = {
            let mut st = worker.pair.0.lock().expect("sink mutex");
            let drop_bulk = st.drop_bulk_output;
            let lane = st.lane_mut(idx);
            if lane.broken || drop_bulk {
                lane.ring.record_dropped_direct(data.len());
                false
            } else {
                lane.ring.push_bytes(data, seq);
                true
            }
        };
        if notify {
            worker.ensure_started(
                #[cfg(test)]
                hook,
            );
            worker.pair.1.notify_one();
        }
    }

    pub fn push_stdout(&mut self, data: &[u8]) {
        self.push_lane(true, data);
    }

    pub fn push_stderr(&mut self, data: &[u8]) {
        self.push_lane(false, data);
    }

    fn enqueue_diag_alert(&mut self, f: impl FnOnce(&mut AlertChannel)) {
        #[cfg(test)]
        let hook = self.test_before_write.clone();
        let worker = self.err_worker.as_mut().unwrap_or(&mut self.out_worker);
        f(&mut worker.pair.0.lock().expect("sink mutex").alerts);
        worker.ensure_started(
            #[cfg(test)]
            hook,
        );
        worker.pair.1.notify_one();
    }

    pub fn push_timeout_alert(&mut self, msg: Vec<u8>) {
        if !msg.is_empty() {
            self.enqueue_diag_alert(|a| a.set_slot(0, msg));
        }
    }

    pub fn push_alert(&mut self, msg: Vec<u8>) {
        if !msg.is_empty() {
            self.enqueue_diag_alert(|a| a.push_other(msg));
        }
    }

    pub fn warn(&mut self, msg: &str) {
        self.push_alert(format!("[headless-exec] warning: {msg}\n").into_bytes());
    }

    /// Emit incomplete-delivery warning (reusing priority slot 1 without overwriting pending timeout)
    /// whenever frozen accounting shows loss, uncertain in-flight bytes, or missing EOF—even at rc 0.
    pub fn warn_if_incomplete(&mut self) {
        let s = self.stats();
        if s.stdout_dropped_bytes > 0
            || s.stderr_dropped_bytes > 0
            || !s.stdout_eof
            || !s.stderr_eof
        {
            let msg = format!(
                "[headless-exec] warning: incomplete output delivery (stdout_dropped={}, stderr_dropped={}, stdout_in_flight={}, stderr_in_flight={}, stdout_eof={}, stderr_eof={})\n",
                s.stdout_dropped_bytes,
                s.stderr_dropped_bytes,
                s.accounting.stdout.in_flight_bytes,
                s.accounting.stderr.in_flight_bytes,
                s.stdout_eof,
                s.stderr_eof,
            )
            .into_bytes();
            self.enqueue_diag_alert(|a| a.set_slot(1, msg));
        }
    }

    /// Freeze bulk forwarding ONCE before encoding receipts; never revised on late completion.
    pub fn freeze_bulk_and_snapshot(&mut self, emit_incomplete_warn: bool) -> SinkStats {
        if let Some(frozen) = self.frozen {
            if emit_incomplete_warn {
                self.warn_if_incomplete();
            }
            return frozen;
        }
        let mut accts = [LaneAccounting::default(); 2];
        for w in self.workers() {
            w.bulk_inhibited.store(true, Ordering::Release);
            let wakers = {
                let mut st = w.pair.0.lock().expect("sink mutex");
                for (i, slot) in st.lanes.iter().enumerate() {
                    if let Some(lane) = slot {
                        accts[i] = lane.ring.accounting();
                    }
                }
                let wakers = st.freeze_all_lanes();
                w.pair.1.notify_all();
                wakers
            };
            wake_all(wakers);
        }
        let stats = self.build_stats(OutputAccounting {
            stdout: accts[0],
            stderr: accts[1],
        });
        self.frozen = Some(stats);
        if emit_incomplete_warn {
            self.warn_if_incomplete();
        }
        stats
    }

    fn bulk_progress_snapshot(&self) -> (bool, u64, bool) {
        let (mut all_done, mut total_fwd, mut any_blocked) = (true, 0u64, false);
        for w in self.workers() {
            if w.handle.is_none() {
                continue;
            }
            let inhibited = w.bulk_inhibited.load(Ordering::Acquire);
            let st = w.pair.0.lock().expect("sink mutex");
            let done = st.bulk_done(inhibited);
            total_fwd = total_fwd.saturating_add(st.bytes_forwarded);
            any_blocked |= !done && st.any_active_pipe_blocked(inhibited);
            all_done &= done;
        }
        (all_done, total_fwd, any_blocked)
    }

    /// Arm an absolute bulk drain cutoff on all workers before post-reap pipe/sink drains begin.
    pub fn arm_bulk_deadline(&self, deadline: tokio::time::Instant) {
        let dl = deadline.into_std();
        let expired = Instant::now() >= dl;
        for w in self.workers() {
            if expired {
                w.bulk_inhibited.store(true, Ordering::Release);
            }
            w.pair.0.lock().expect("sink mutex").clamp_bulk_deadline(dl);
            w.pair.1.notify_all();
        }
    }

    pub async fn drain_bulk_progress_gated_async(
        &mut self,
        cap_deadline: tokio::time::Instant,
        sigterm: &mut Signal,
        sigint: &mut Signal,
        sighup: &mut Signal,
        sigquit: &mut Signal,
    ) -> Option<i32> {
        self.arm_bulk_deadline(cap_deadline);
        let (done0, mut last_fwd, _) = self.bulk_progress_snapshot();
        if done0 {
            return None;
        }
        let mut last_progress = Instant::now();
        let ret = loop {
            let now = tokio::time::Instant::now();
            if now >= cap_deadline {
                break None;
            }
            let mut sl = pin!(tokio::time::sleep_until(
                cap_deadline.min(now + Duration::from_millis(1))
            ));
            let sig = poll_fn(|cx| {
                if let Some(s) = poll_signals(cx, sigterm, sigint, sighup, sigquit) {
                    Poll::Ready(Some(s))
                } else if sl.as_mut().poll(cx).is_ready() {
                    Poll::Ready(None)
                } else {
                    Poll::Pending
                }
            })
            .await;
            if sig.is_some() {
                break sig;
            }
            let (done, cur_fwd, blocked) = self.bulk_progress_snapshot();
            if done {
                return None;
            }
            if cur_fwd > last_fwd {
                last_fwd = cur_fwd;
                last_progress = Instant::now();
            } else if blocked && last_progress.elapsed() >= Duration::from_millis(2) {
                break None;
            }
        };
        self.arm_bulk_deadline(tokio::time::Instant::now());
        ret
    }

    pub async fn finish_alerts_async(
        &mut self,
        settle_deadline: tokio::time::Instant,
        sigterm: &mut Signal,
        sigint: &mut Signal,
        sighup: &mut Signal,
        sigquit: &mut Signal,
    ) -> (bool, Option<i32>) {
        if let Some(sig) =
            poll_fn(|cx| Poll::Ready(poll_signals(cx, sigterm, sigint, sighup, sigquit))).await
        {
            self.abort_all_workers_now();
            return (false, Some(sig));
        }

        #[cfg(test)]
        let mut on_first_pending = self.test_on_finish_first_pending.take();

        let mut out_clean = true;
        if self.err_worker.is_some() && self.out_worker.handle.is_some() {
            out_clean = self.out_worker.abort_now();
        }

        let diag = self.err_worker.as_mut().unwrap_or(&mut self.out_worker);
        if let Some(clean) = diag.begin_alert_drain() {
            return (out_clean && clean, None);
        }
        let (pair, notify_arc) = (Arc::clone(&diag.pair), Arc::clone(&diag.done_notify));

        let alert_dl = settle_deadline.min(tokio::time::Instant::now() + Duration::from_millis(5));
        let mut alert_sleep = pin!(tokio::time::sleep_until(alert_dl));
        let mut notified = pin!(notify_arc.notified());

        enum Step {
            Signal(i32),
            Finished,
            Deadline,
        }

        let step = poll_fn(|cx| {
            if let Some(s) = poll_signals(cx, sigterm, sigint, sighup, sigquit) {
                return Poll::Ready(Step::Signal(s));
            }
            loop {
                let rdy = notified.as_mut().poll(cx).is_ready();
                if pair.0.lock().expect("sink mutex").finished {
                    return Poll::Ready(Step::Finished);
                }
                if rdy {
                    notified.set(notify_arc.notified());
                    continue;
                }
                break;
            }
            if tokio::time::Instant::now() >= alert_dl || alert_sleep.as_mut().poll(cx).is_ready() {
                return Poll::Ready(Step::Deadline);
            }
            #[cfg(test)]
            if let Some(h) = on_first_pending.take() {
                h();
            }
            Poll::Pending
        })
        .await;

        match step {
            Step::Finished => {
                for w in self.workers_mut() {
                    let _ = w.handle.take();
                }
                (out_clean, None)
            }
            Step::Signal(sig) => {
                self.abort_all_workers_now();
                (false, Some(sig))
            }
            Step::Deadline => (out_clean && self.abort_all_workers_now(), None),
        }
    }

    fn abort_all_workers_now(&mut self) -> bool {
        self.workers_mut()
            .filter(|w| w.handle.is_some())
            .fold(true, |ok, w| ok & w.abort_now())
    }

    /// Synchronous bounded abort teardown (used ONLY when Tokio runtime creation fails).
    pub fn finish_bounded(&mut self, _aborted: bool, settle_deadline: Instant) -> bool {
        let mut all_clean = true;
        for w in self
            .err_worker
            .iter_mut()
            .chain(std::iter::once(&mut self.out_worker))
        {
            all_clean &= match w.begin_alert_drain() {
                Some(clean) => clean,
                None => {
                    let ok = wait_worker_until(
                        &w.pair.0,
                        &w.pair.1,
                        settle_deadline.min(Instant::now() + Duration::from_millis(5)),
                    );
                    let _ = w.handle.take();
                    ok
                }
            };
        }
        all_clean
    }

    #[cfg(test)]
    pub fn drain_to_completion_for_test(&mut self, timeout: Duration) -> bool {
        let dl = Instant::now() + timeout;
        let mut ok = true;
        for w in std::iter::once(&mut self.out_worker).chain(self.err_worker.iter_mut()) {
            if w.handle.is_none() {
                continue;
            }
            w.pair.0.lock().expect("sink mutex").draining = true;
            w.pair.1.notify_all();
            ok &= wait_worker_until(&w.pair.0, &w.pair.1, dl);
            let _ = w.handle.take();
        }
        ok
    }

    #[cfg(test)]
    pub fn wait_worker_finished_for_test(&self, timeout: Duration) -> bool {
        let dl = Instant::now() + timeout;
        for w in std::iter::once(&self.out_worker).chain(self.err_worker.iter()) {
            let (lock, cvar) = &*w.pair;
            let mut st = lock.lock().expect("sink mutex");
            if !st.draining
                && !st.abort
                && st.bytes_forwarded == 0
                && st.alerts.is_empty()
                && st.lanes.iter().flatten().all(|l| l.ring.is_empty())
            {
                continue;
            }
            while !st.finished {
                let now = Instant::now();
                if now >= dl {
                    return false;
                }
                st = cvar.wait_timeout(st, dl - now).expect("cvar").0;
            }
        }
        true
    }
}

pub(crate) fn poll_signals(
    cx: &mut Context<'_>,
    sigterm: &mut Signal,
    sigint: &mut Signal,
    sighup: &mut Signal,
    sigquit: &mut Signal,
) -> Option<i32> {
    for (sig, s) in [
        (libc::SIGTERM, sigterm),
        (libc::SIGINT, sigint),
        (libc::SIGHUP, sighup),
        (libc::SIGQUIT, sigquit),
    ] {
        if s.poll_recv(cx).is_ready() {
            return Some(sig);
        }
    }
    None
}

fn wait_worker_until(lock: &Mutex<WorkerState>, cvar: &Condvar, deadline: Instant) -> bool {
    let mut st = lock.lock().expect("sink mutex");
    while !st.finished {
        let now = Instant::now();
        if now >= deadline {
            st.abort = true;
            cvar.notify_all();
            break;
        }
        st = cvar.wait_timeout(st, deadline - now).expect("cvar").0;
    }
    st.finished
}

enum WriteAttempt {
    Wrote(usize),
    Blocked,
    Broken,
}

#[allow(clippy::too_many_arguments)]
fn try_write_bounded(
    fd: RawFd,
    data: &[u8],
    pipe_like: bool,
    max_frame: usize,
    poll_ms: i32,
    bulk_deadline: Option<Instant>,
    bulk_stopped: Option<&AtomicBool>,
    #[cfg(test)] before_write: Option<&(dyn Fn(RawFd) + Send + Sync)>,
) -> WriteAttempt {
    if data.is_empty() {
        return WriteAttempt::Wrote(0);
    }
    if pipe_like {
        let clamped = bulk_deadline.map_or(poll_ms, |dl| {
            dl.saturating_duration_since(Instant::now())
                .as_millis()
                .min(poll_ms as u128) as i32
        });
        match os::poll_writable(fd, clamped) {
            Ok(PollWrite::Ready) => {}
            Ok(PollWrite::Timeout) => return WriteAttempt::Blocked,
            Ok(PollWrite::Hangup) | Err(_) => return WriteAttempt::Broken,
        }
    }
    if bulk_deadline.is_some_and(|dl| Instant::now() >= dl)
        || bulk_stopped.is_some_and(|s| s.load(Ordering::Acquire))
    {
        return WriteAttempt::Blocked;
    }
    #[cfg(test)]
    if let Some(hook) = before_write {
        hook(fd);
    }
    match os::write_raw(fd, &data[..data.len().min(max_frame)]) {
        Ok(0) => WriteAttempt::Broken,
        Ok(n) => WriteAttempt::Wrote(n),
        Err(e) if e.raw_os_error() == Some(libc::EAGAIN) => WriteAttempt::Blocked,
        Err(_) => WriteAttempt::Broken,
    }
}

#[derive(Clone, Copy)]
enum WorkKind {
    Alert(AlertSlot),
    Bulk(usize),
}

fn select_bulk_lane(st: &mut WorkerState) -> Option<usize> {
    let r0 = st.lanes[0]
        .as_ref()
        .is_some_and(|l| !l.broken && !l.ring.is_empty());
    let r1 = st.lanes[1]
        .as_ref()
        .is_some_and(|l| !l.broken && !l.ring.is_empty());
    match (r0, r1) {
        (true, true) => {
            let s0 = st.lane(0).ring.oldest_admit_seq();
            let s1 = st.lane(1).ring.oldest_admit_seq();
            if s1 != s0 {
                Some(usize::from(s1 < s0))
            } else {
                st.prefer_err_tiebreak = !st.prefer_err_tiebreak;
                Some(usize::from(st.prefer_err_tiebreak))
            }
        }
        (true, false) => Some(0),
        (false, true) => Some(1),
        (false, false) => None,
    }
}

fn worker_loop(
    shared: Arc<(Mutex<WorkerState>, Condvar)>,
    done_notify: Arc<Notify>,
    bulk_inhibited: Arc<AtomicBool>,
    #[cfg(test)] before_write: Option<Arc<dyn Fn(RawFd) + Send + Sync>>,
) {
    let (lock, cvar) = &*shared;
    let mut stack_buf = [0u8; WORKER_STACK_BUF_BYTES];

    loop {
        let (kind, fd, pipe_like, max_frame, poll_ms, bulk_dl, peeked_seq, copy_len) = {
            let mut st = lock.lock().expect("sink mutex");
            loop {
                if st.abort {
                    st.finished = true;
                    cvar.notify_all();
                    done_notify.notify_waiters();
                    return;
                }
                if let Some((afd, apl)) = st.alert_dest
                    && !st.alert_broken
                    && let Some((slot, front)) = st.alerts.peek_front()
                {
                    let cap = if apl {
                        PIPE_BUF_FRAME
                    } else {
                        WORKER_STACK_BUF_BYTES
                    };
                    let n = front.len().min(cap);
                    stack_buf[..n].copy_from_slice(&front[..n]);
                    break (WorkKind::Alert(slot), afd, apl, cap, 5, None, 0, n);
                }
                if !st.drop_bulk_output
                    && !bulk_inhibited.load(Ordering::Acquire)
                    && !st.bulk_expired()
                    && let Some(idx) = select_bulk_lane(&mut st)
                {
                    let (is_shared, dl) = (st.is_shared, st.bulk_deadline);
                    let lane = st.lane_mut(idx);
                    let chunk_cap = if is_shared && lane.pipe_like {
                        PIPE_BUF_FRAME
                    } else if lane.pipe_like {
                        PIPE_SINGLE_LANE_CHUNK
                    } else {
                        WORKER_STACK_BUF_BYTES
                    };
                    let (seq, n) = lane.ring.peek_into(
                        &mut stack_buf,
                        chunk_cap,
                        is_shared,
                        is_shared && lane.pipe_like,
                    );
                    break (
                        WorkKind::Bulk(idx),
                        lane.fd,
                        lane.pipe_like,
                        chunk_cap,
                        2,
                        dl,
                        seq,
                        n,
                    );
                }
                if st.draining {
                    st.finished = true;
                    cvar.notify_all();
                    done_notify.notify_waiters();
                    return;
                }
                st = cvar.wait(st).expect("sink cvar");
            }
        };

        let attempt = try_write_bounded(
            fd,
            &stack_buf[..copy_len],
            pipe_like,
            max_frame,
            poll_ms,
            bulk_dl,
            matches!(kind, WorkKind::Bulk(_)).then_some(bulk_inhibited.as_ref()),
            #[cfg(test)]
            before_write.as_deref(),
        );

        let waker = {
            let mut st = lock.lock().expect("sink mutex");
            match attempt {
                WriteAttempt::Wrote(n) => match kind {
                    WorkKind::Alert(slot) => {
                        st.alerts.advance(slot, n);
                        None
                    }
                    WorkKind::Bulk(idx) => {
                        st.bytes_forwarded = st.bytes_forwarded.saturating_add(n as u64);
                        let lane = st.lane_mut(idx);
                        lane.ring.consume_from(peeked_seq, n);
                        lane.backpressure_waker.take()
                    }
                },
                WriteAttempt::Broken => match kind {
                    WorkKind::Alert(_) => {
                        st.alerts.clear();
                        st.alert_broken = true;
                        st.lanes[1].as_mut().and_then(LaneCore::mark_broken)
                    }
                    WorkKind::Bulk(idx) => {
                        if idx == 1 && st.alert_dest.is_some() {
                            st.alerts.clear();
                            st.alert_broken = true;
                        }
                        st.lane_mut(idx).mark_broken()
                    }
                },
                WriteAttempt::Blocked => {
                    if let WorkKind::Bulk(idx) = kind {
                        st.lane_mut(idx).ring.clear_in_flight();
                    }
                    None
                }
            }
        };
        if let Some(w) = waker {
            w.wake();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::fd::AsRawFd;
    use std::sync::Barrier;
    use std::sync::atomic::{AtomicBool, AtomicUsize};
    use std::task::{Wake, Waker};

    struct CountingWaker(AtomicUsize);
    impl Wake for CountingWaker {
        fn wake(self: Arc<Self>) {
            self.0.fetch_add(1, Ordering::SeqCst);
        }
        fn wake_by_ref(self: &Arc<Self>) {
            self.0.fetch_add(1, Ordering::SeqCst);
        }
    }

    fn spawn_pipe_reader(fd: std::os::fd::OwnedFd) -> JoinHandle<Vec<u8>> {
        std::thread::spawn(move || {
            let mut got = Vec::new();
            let mut buf = [0u8; 8192];
            loop {
                match os::read_raw(fd.as_raw_fd(), &mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => got.extend_from_slice(&buf[..n]),
                }
            }
            got
        })
    }

    /// Fill a private test pipe via temporary `O_NONBLOCK`, restore blocking mode, then drain
    /// `leave_free` bytes so the pipe starts with bounded remaining headroom (e.g. 512 B).
    fn prefill_pipe_leaving_free(r_fd: RawFd, w_fd: RawFd, leave_free: usize) -> usize {
        assert_eq!(os::get_fd_status_flags(w_fd).unwrap() & libc::O_NONBLOCK, 0);
        os::set_nonblocking_private(w_fd, true).unwrap();
        let fill = [b'P'; 512];
        let mut cap = 0usize;
        for step in [512usize, 64, 1] {
            loop {
                match os::write_raw(w_fd, &fill[..step]) {
                    Ok(0) => break,
                    Ok(n) => cap += n,
                    Err(e)
                        if e.kind() == std::io::ErrorKind::WouldBlock
                            || e.raw_os_error() == Some(libc::EAGAIN) =>
                    {
                        break;
                    }
                    Err(e) => panic!("unexpected pipe prefill error: {e}"),
                }
            }
        }
        os::set_nonblocking_private(w_fd, false).unwrap();
        assert_eq!(os::get_fd_status_flags(w_fd).unwrap() & libc::O_NONBLOCK, 0);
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
    fn framed_slice_splits_at_newline_within_pipe_buf() {
        let mut ring = FixedRing::default();
        ring.push_bytes(b"line1\nline2\n", 1);
        ring.push_bytes(&vec![b'x'; 600], 2);
        let mut dst = [0u8; 1024];
        let (seq, n) = ring.peek_into(&mut dst, PIPE_BUF_FRAME, true, true);
        assert_eq!(seq, 0);
        assert_eq!(&dst[..n], b"line1\nline2\n");
        assert!(n <= PIPE_BUF_FRAME);
    }

    #[test]
    fn ambiguous_identity_falls_back_to_shared_arbiter() {
        let (_r, w) = os::pipe_cloexec().unwrap();
        let sink = SinkController::with_fds(40, w.as_raw_fd(), -1);
        assert!(sink.is_shared_dest());
    }

    #[test]
    fn qa_w2_04_sink_concurrent_eviction_preserves_unsent_bytes_and_conservation() {
        let (r_out, w_out) = os::pipe_cloexec().unwrap();
        let (r_err, w_err) = os::pipe_cloexec().unwrap();
        let out_raw = w_out.as_raw_fd();

        let entered = Arc::new(Barrier::new(2));
        let release = Arc::new(Barrier::new(2));
        let paused_once = Arc::new(AtomicBool::new(false));
        let (b_in, b_rel, once) = (
            Arc::clone(&entered),
            Arc::clone(&release),
            Arc::clone(&paused_once),
        );

        let mut sink = SinkController::with_fds(40, out_raw, w_err.as_raw_fd());
        assert!(!sink.is_shared_dest());
        sink.set_test_before_write(Arc::new(move |fd| {
            if fd == out_raw && !once.swap(true, Ordering::SeqCst) {
                b_in.wait();
                b_rel.wait();
            }
        }));

        sink.push_stdout(&[b'A'; 512]);
        entered.wait();
        sink.push_stdout(&vec![b'B'; MAX_LANE_BYTES]);

        let reader = spawn_pipe_reader(r_out);

        release.wait();
        assert!(sink.drain_to_completion_for_test(Duration::from_secs(2)));
        assert!(sink.wait_worker_finished_for_test(Duration::from_secs(2)));
        let stats = sink.stats();
        drop(sink);
        drop((w_out, w_err));

        let received = reader.join().unwrap();
        drop(r_err);

        assert_eq!(received.iter().filter(|&&c| c == b'A').count(), 512);
        assert_eq!(
            received.iter().filter(|&&c| c == b'B').count(),
            MAX_LANE_BYTES - 512
        );
        assert_eq!(
            received.len() as u64 + stats.stdout_dropped_bytes,
            stats.stdout_bytes
        );
        assert_eq!(
            stats.accounting.stdout.forwarded_bytes,
            received.len() as u64
        );
        assert_eq!(stats.accounting.stdout.evicted_bytes, 512);
        assert_eq!(stats.accounting.stdout.undrained_ring_bytes, 0);
        assert_eq!(stats.accounting.stdout.in_flight_bytes, 0);
    }

    #[test]
    fn qa_w3_10_shared_fifo_oldest_span_order_and_independent_in_flight() {
        let mut ring = FixedRing::default();
        ring.push_bytes(&[b'A'; 512], 1);
        let mut tmp = [0u8; 512];
        let (seq, n) = ring.peek_into(&mut tmp, 512, false, false);
        assert_eq!((seq, n), (0, 512));
        ring.push_bytes(&vec![b'B'; MAX_LANE_BYTES], 2);
        let acct = ring.accounting();
        assert_eq!(acct.in_flight_bytes, 512);
        assert_eq!(
            acct.undrained_ring_bytes + acct.in_flight_bytes,
            MAX_LANE_BYTES as u64
        );
        assert_eq!(acct.evicted_bytes, 512);
        assert_eq!(
            acct.total_bytes,
            acct.forwarded_bytes + acct.dropped_total()
        );
        ring.consume_from(seq, n);
        let acct2 = ring.accounting();
        assert_eq!(acct2.in_flight_bytes, 0);
        assert_eq!(acct2.forwarded_bytes, 512);
        assert_eq!(acct2.undrained_ring_bytes, (MAX_LANE_BYTES - 512) as u64);
        assert_eq!(acct2.evicted_bytes, 512);

        let (r_sh, w_sh) = os::pipe_cloexec().unwrap();
        let mut sink = SinkController::with_fds(40, w_sh.as_raw_fd(), w_sh.as_raw_fd());
        assert!(sink.is_shared_dest());
        let entered = Arc::new(Barrier::new(2));
        let release = Arc::new(Barrier::new(2));
        let once = Arc::new(AtomicBool::new(false));
        let (e_c, r_c, o_c) = (
            Arc::clone(&entered),
            Arc::clone(&release),
            Arc::clone(&once),
        );
        sink.set_test_before_write(Arc::new(move |_| {
            if !o_c.swap(true, Ordering::SeqCst) {
                e_c.wait();
                r_c.wait();
            }
        }));
        sink.push_stdout(b"SEED\n");
        entered.wait();
        sink.push_stdout(b"OUT-A\n");
        sink.push_stderr(b"ERR-B\n");
        sink.push_stdout(b"OUT-C\n");
        let reader = spawn_pipe_reader(r_sh);
        release.wait();

        assert!(sink.drain_to_completion_for_test(Duration::from_secs(2)));
        assert!(sink.wait_worker_finished_for_test(Duration::from_secs(2)));
        drop(sink);
        drop(w_sh);
        let out = reader.join().unwrap();
        assert_eq!(String::from_utf8_lossy(&out), "SEED\nOUT-A\nERR-B\nOUT-C\n");
    }

    #[test]
    fn pass3_oracle_10_freeze_once_never_revised_on_late_completion() {
        {
            let mut ring = FixedRing::default();
            ring.push_bytes(&[b'A'; 512], 1);
            let mut tmp = [0u8; 512];
            let (seq, n) = ring.peek_into(&mut tmp, 512, false, false);
            assert_eq!((seq, n), (0, 512));
            ring.push_bytes(&vec![b'B'; MAX_LANE_BYTES], 2);

            let snap_before = ring.accounting();
            ring.clear_as_undrained();
            assert_eq!(ring.accounting(), snap_before);
            assert_eq!(
                (
                    snap_before.forwarded_bytes,
                    snap_before.evicted_bytes,
                    snap_before.undrained_ring_bytes,
                    snap_before.in_flight_bytes
                ),
                (0, 512, (MAX_LANE_BYTES - 512) as u64, 512)
            );
            ring.consume_from(seq, 128);
            let after_late = ring.accounting();
            assert_eq!(
                (
                    after_late.forwarded_bytes,
                    after_late.evicted_bytes,
                    after_late.undrained_ring_bytes,
                    after_late.in_flight_bytes
                ),
                (128, 896, (MAX_LANE_BYTES - 512) as u64, 0)
            );
        }

        for is_shared in [false, true] {
            for extra in [0usize, 17usize] {
                let (r_out, w_out) = os::pipe_cloexec().unwrap();
                let (r_err, w_err) = os::pipe_cloexec().unwrap();
                let err_fd = if is_shared {
                    w_out.as_raw_fd()
                } else {
                    w_err.as_raw_fd()
                };
                let out_raw = w_out.as_raw_fd();

                let entered = Arc::new(Barrier::new(2));
                let release = Arc::new(Barrier::new(2));
                let once = Arc::new(AtomicBool::new(false));
                let (e_c, r_c, o_c) = (
                    Arc::clone(&entered),
                    Arc::clone(&release),
                    Arc::clone(&once),
                );

                let mut sink = SinkController::with_fds(40, out_raw, err_fd);
                assert_eq!(sink.is_shared_dest(), is_shared);
                sink.set_test_before_write(Arc::new(move |fd| {
                    if fd == out_raw && !o_c.swap(true, Ordering::SeqCst) {
                        e_c.wait();
                        r_c.wait();
                    }
                }));

                sink.push_stdout(&[b'A'; 512]);
                entered.wait();
                sink.push_stdout(&vec![b'B'; MAX_LANE_BYTES + extra]);
                let snap = sink.freeze_bulk_and_snapshot(false);
                let oa = snap.accounting.stdout;
                assert_eq!(
                    (
                        oa.forwarded_bytes,
                        oa.evicted_bytes,
                        oa.undrained_ring_bytes,
                        oa.in_flight_bytes
                    ),
                    (0, (512 + extra) as u64, (MAX_LANE_BYTES - 512) as u64, 512)
                );
                assert_eq!(
                    oa.undrained_ring_bytes + oa.in_flight_bytes,
                    MAX_LANE_BYTES as u64
                );

                let out_reader = spawn_pipe_reader(r_out);
                release.wait();
                assert!(sink.drain_to_completion_for_test(Duration::from_secs(2)));
                assert!(sink.wait_worker_finished_for_test(Duration::from_secs(2)));
                assert_eq!(
                    sink.stats(),
                    snap,
                    "frozen stats must never revise on late write"
                );
                assert_eq!(sink.freeze_bulk_and_snapshot(false), snap);
                drop(sink);
                drop((w_out, w_err, r_err));
                assert_eq!(out_reader.join().unwrap().len(), 512);
            }
        }
    }

    #[test]
    fn regular_file_backpressure_waker_and_error_wake_to_discard() {
        let dir = std::env::temp_dir().join(format!("hx-sink-bp-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();

        {
            let out_p = dir.join("out.log");
            let err_p = dir.join("err.log");
            let out_fd = os::open_raw_nofollow(
                &out_p,
                libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
                0o600,
            )
            .unwrap();
            let err_fd = os::open_raw_nofollow(
                &err_p,
                libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
                0o600,
            )
            .unwrap();
            let out_raw = out_fd.as_raw_fd();

            let entered = Arc::new(Barrier::new(2));
            let release = Arc::new(Barrier::new(2));
            let once = Arc::new(AtomicBool::new(false));
            let (e_c, r_c, o_c) = (
                Arc::clone(&entered),
                Arc::clone(&release),
                Arc::clone(&once),
            );

            let mut sink = SinkController::with_fds(40, out_raw, err_fd.as_raw_fd());
            assert!(!sink.is_shared_dest());
            sink.set_test_before_write(Arc::new(move |fd| {
                if fd == out_raw && !o_c.swap(true, Ordering::SeqCst) {
                    e_c.wait();
                    r_c.wait();
                }
            }));

            sink.push_stdout(&[b'A'; 16_384]);
            entered.wait();
            sink.push_stdout(&vec![b'B'; MAX_LANE_BYTES - 16_384]);

            let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
            let waker = Waker::from(Arc::clone(&cw));
            let mut cx = Context::from_waker(&waker);
            assert_eq!(
                sink.poll_read_credit(true, 16_384, &mut cx),
                ReadCredit::Paused
            );
            assert_eq!(
                sink.poll_read_credit(false, 16_384, &mut cx),
                ReadCredit::Ready(16_384)
            );

            release.wait();
            let dl = Instant::now() + Duration::from_secs(2);
            while cw.0.load(Ordering::SeqCst) == 0 && Instant::now() < dl {
                std::thread::sleep(Duration::from_millis(1));
            }
            assert!(cw.0.load(Ordering::SeqCst) >= 1);
            assert!(matches!(
                sink.poll_read_credit(true, 16_384, &mut cx),
                ReadCredit::Ready(n) if n > 0
            ));
            sink.note_lane_eof(true);
            sink.note_lane_eof(false);
            assert!(sink.drain_to_completion_for_test(Duration::from_secs(2)));
            assert!(sink.wait_worker_finished_for_test(Duration::from_secs(2)));
            let snap = sink.freeze_bulk_and_snapshot(true);
            assert_eq!(snap.stdout_bytes, MAX_LANE_BYTES as u64);
            assert_eq!(snap.stdout_dropped_bytes, 0);
            assert!(snap.stdout_eof && snap.stderr_eof);
            drop(sink);
            drop((out_fd, err_fd));
            assert_eq!(
                std::fs::metadata(&out_p).unwrap().len(),
                MAX_LANE_BYTES as u64
            );
        }

        {
            let ro_p = dir.join("readonly.log");
            std::fs::write(&ro_p, b"").unwrap();
            let ro_fd = os::open_raw_nofollow(&ro_p, libc::O_RDONLY, 0).unwrap();
            let (r_err, w_err) = os::pipe_cloexec().unwrap();
            let ro_raw = ro_fd.as_raw_fd();

            let entered = Arc::new(Barrier::new(2));
            let release = Arc::new(Barrier::new(2));
            let once = Arc::new(AtomicBool::new(false));
            let (e_c, r_c, o_c) = (
                Arc::clone(&entered),
                Arc::clone(&release),
                Arc::clone(&once),
            );

            let mut sink = SinkController::with_fds(40, ro_raw, w_err.as_raw_fd());
            sink.set_test_before_write(Arc::new(move |fd| {
                if fd == ro_raw && !o_c.swap(true, Ordering::SeqCst) {
                    e_c.wait();
                    r_c.wait();
                }
            }));

            sink.push_stdout(&[b'X'; 16_384]);
            entered.wait();
            sink.push_stdout(&vec![b'Y'; MAX_LANE_BYTES - 16_384]);

            let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
            let waker = Waker::from(Arc::clone(&cw));
            let mut cx = Context::from_waker(&waker);
            assert_eq!(
                sink.poll_read_credit(true, 16_384, &mut cx),
                ReadCredit::Paused
            );

            release.wait();
            let dl = Instant::now() + Duration::from_secs(2);
            while cw.0.load(Ordering::SeqCst) == 0 && Instant::now() < dl {
                std::thread::sleep(Duration::from_millis(1));
            }
            assert!(cw.0.load(Ordering::SeqCst) >= 1);
            assert_eq!(
                sink.poll_read_credit(true, 16_384, &mut cx),
                ReadCredit::Ready(16_384)
            );
            sink.push_stdout(&[b'Z'; 4096]);
            sink.note_lane_eof(true);
            sink.note_lane_eof(false);
            let err_reader = spawn_pipe_reader(r_err);
            let snap = sink.freeze_bulk_and_snapshot(true);
            assert_eq!(snap.stdout_bytes, (MAX_LANE_BYTES + 4096) as u64);
            assert_eq!(snap.stdout_dropped_bytes, (MAX_LANE_BYTES + 4096) as u64);
            assert_eq!(snap.accounting.stdout.forwarded_bytes, 0);
            assert!(sink.drain_to_completion_for_test(Duration::from_secs(1)));
            drop(sink);
            drop((ro_fd, w_err));
            let ebuf = err_reader.join().unwrap();
            assert!(String::from_utf8_lossy(&ebuf).contains("incomplete output delivery"));
        }

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn priority_alert_slot_and_inhibit_diagnostic_bulk() {
        for pressured_headroom in [None, Some(512usize)] {
            let (r_sh, w_sh) = os::pipe_cloexec().unwrap();
            let prefix_len = pressured_headroom.map_or(0, |free| {
                prefill_pipe_leaving_free(r_sh.as_raw_fd(), w_sh.as_raw_fd(), free)
            });
            let mut sink = SinkController::with_fds(40, w_sh.as_raw_fd(), w_sh.as_raw_fd());
            assert!(sink.is_shared_dest());

            let entered = Arc::new(Barrier::new(2));
            let release = Arc::new(Barrier::new(2));
            let once = Arc::new(AtomicBool::new(false));
            let (e_c, r_c, o_c) = (
                Arc::clone(&entered),
                Arc::clone(&release),
                Arc::clone(&once),
            );
            sink.set_test_before_write(Arc::new(move |_| {
                if !o_c.swap(true, Ordering::SeqCst) {
                    e_c.wait();
                    r_c.wait();
                }
            }));

            sink.push_stdout(&vec![b'B'; 4096]);
            entered.wait();
            sink.inhibit_diagnostic_bulk();
            let snap = sink.freeze_bulk_and_snapshot(false);
            assert!(snap.stdout_dropped_bytes > 0);
            sink.push_timeout_alert(
                b"[headless-exec] outcome=wall_timeout exit_code=125\n".to_vec(),
            );
            sink.warn_if_incomplete();
            let reader = spawn_pipe_reader(r_sh);
            release.wait();

            assert!(sink.drain_to_completion_for_test(Duration::from_secs(2)));
            assert!(sink.wait_worker_finished_for_test(Duration::from_secs(2)));
            drop(sink);
            drop(w_sh);

            let got = reader.join().unwrap();
            assert!(got[..prefix_len].iter().all(|&b| b == b'P'));
            let text = String::from_utf8_lossy(&got[prefix_len..]);
            let timeout_pos = text
                .find("[headless-exec] outcome=wall_timeout")
                .expect("timeout alert missing");
            let warn_pos = text
                .find("incomplete output delivery")
                .expect("incomplete warning missing");
            assert!(timeout_pos <= PIPE_BUF_FRAME);
            assert!(timeout_pos < warn_pos);
        }
    }

    /// Q #8b: undrained + in_flight MUST stay <= 512 KiB across incremental & bulk refills while in flight.
    #[test]
    fn inclusive_512kib_bound_enforced_during_in_flight_refill() {
        let mut ring = FixedRing::default();
        ring.push_bytes(&[b'A'; 4096], 1);
        let mut tmp = [0u8; 4096];
        let (seq, n) = ring.peek_into(&mut tmp, 4096, false, false);
        assert_eq!((seq, n), (0, 4096));

        // Incremental 16 KiB refills totaling 1 MiB while 4 KiB stays in flight.
        for step in 0..64u64 {
            ring.push_bytes(&[b'B'; 16_384], step + 2);
            let a = ring.accounting();
            assert!(
                a.undrained_ring_bytes + a.in_flight_bytes <= MAX_LANE_BYTES as u64,
                "step={step}: undrained({}) + in_flight({}) exceeded 512 KiB",
                a.undrained_ring_bytes,
                a.in_flight_bytes
            );
            assert_eq!(a.in_flight_bytes, 4096);
            assert_eq!(a.total_bytes, a.forwarded_bytes + a.dropped_total());
            assert!(ring.used_bytes() <= MAX_LANE_BYTES);
        }

        // Single huge refill (>= 512 KiB) while 4 KiB stays in flight.
        ring.push_bytes(&vec![b'C'; MAX_LANE_BYTES + 1234], 100);
        let a = ring.accounting();
        assert_eq!(
            a.undrained_ring_bytes + a.in_flight_bytes,
            MAX_LANE_BYTES as u64
        );
        assert_eq!(a.total_bytes, a.forwarded_bytes + a.dropped_total());

        // Consume in-flight slice and verify exact conservation.
        ring.consume_from(seq, n);
        let a2 = ring.accounting();
        assert_eq!(a2.in_flight_bytes, 0);
        assert_eq!(a2.forwarded_bytes, 4096);
        assert_eq!(a2.undrained_ring_bytes, (MAX_LANE_BYTES - 4096) as u64);
        assert_eq!(a2.total_bytes, a2.forwarded_bytes + a2.dropped_total());
    }

    /// Q #8a: pinning alert identity across unlocked writes guarantees an intervening priority
    /// timeout alert is never truncated or consumed by completion of a prior general warning.
    #[test]
    fn intervening_priority_alert_preserves_both_alerts_intact() {
        // 1. Direct AlertChannel unit proof including partial-write advancement under intervening priority enqueue.
        let mut ch = AlertChannel::default();
        ch.push_other(b"GENERAL-WARNING-LINE\n".to_vec());
        let (slot, slice) = ch.peek_front().unwrap();
        assert!(matches!(slot, AlertSlot::Other));
        assert_eq!(slice, b"GENERAL-WARNING-LINE\n");
        // Intervening priority timeout + incomplete alerts arrive while Other is mid-write!
        ch.set_slot(0, b"TIMEOUT-ALERT-COMPLETE\n".to_vec());
        ch.set_slot(1, b"INCOMPLETE-WARN\n".to_vec());
        ch.advance(slot, 8);
        assert_eq!(
            ch.peek_front(),
            Some((
                AlertSlot::Priority(0),
                b"TIMEOUT-ALERT-COMPLETE\n".as_slice()
            ))
        );
        ch.advance(AlertSlot::Priority(0), 23);
        assert_eq!(
            ch.peek_front(),
            Some((AlertSlot::Priority(1), b"INCOMPLETE-WARN\n".as_slice()))
        );
        ch.advance(AlertSlot::Priority(1), 16);
        assert_eq!(
            ch.peek_front(),
            Some((AlertSlot::Other, b"WARNING-LINE\n".as_slice()))
        );

        // 2. Real worker-thread concurrency proof: pause during unlocked write of general warning,
        //    enqueue timeout + incomplete alerts, verify ALL complete alerts arrive intact!
        let (r_out, w_out) = os::pipe_cloexec().unwrap();
        let (r_err, w_err) = os::pipe_cloexec().unwrap();
        let err_raw = w_err.as_raw_fd();
        let entered = Arc::new(Barrier::new(2));
        let release = Arc::new(Barrier::new(2));
        let once = Arc::new(AtomicBool::new(false));
        let (e_c, r_c, o_c) = (
            Arc::clone(&entered),
            Arc::clone(&release),
            Arc::clone(&once),
        );

        let mut sink = SinkController::with_fds(40, w_out.as_raw_fd(), err_raw);
        sink.set_test_before_write(Arc::new(move |fd| {
            if fd == err_raw && !o_c.swap(true, Ordering::SeqCst) {
                e_c.wait();
                r_c.wait();
            }
        }));

        sink.warn("pre-existing warning");
        entered.wait();
        let timeout_line = "[headless-exec] outcome=wall_timeout exit_code=125\n";
        sink.push_timeout_alert(timeout_line.as_bytes().to_vec());
        sink.warn_if_incomplete();
        let err_reader = spawn_pipe_reader(r_err);
        release.wait();

        assert!(sink.drain_to_completion_for_test(Duration::from_secs(2)));
        assert!(sink.wait_worker_finished_for_test(Duration::from_secs(2)));
        drop(sink);
        drop((w_out, w_err));

        let got = err_reader.join().unwrap();
        drop(r_out);
        let text = String::from_utf8_lossy(&got);
        assert!(
            text.contains("[headless-exec] warning: pre-existing warning\n"),
            "general warning lost/corrupted: {text:?}"
        );
        assert!(
            text.contains(timeout_line),
            "intervening timeout alert truncated/lost: {text:?}"
        );
        assert!(
            text.contains("incomplete output delivery"),
            "incomplete warning missing: {text:?}"
        );
    }

    /// Q #4: hard drain deadline & freeze prevent starting any new bulk write after cutoff,
    /// while healthy buffered output drains completely before the deadline.
    #[test]
    fn drain_deadline_and_freeze_stop_new_bulk_while_healthy_drains() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();

        let make_sigs = || {
            (
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).unwrap(),
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::interrupt()).unwrap(),
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::hangup()).unwrap(),
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::quit()).unwrap(),
            )
        };

        // Part A: Healthy buffered output drains cleanly before deadline (0 dropped).
        {
            let (r_out, w_out) = os::pipe_cloexec().unwrap();
            let (r_err, w_err) = os::pipe_cloexec().unwrap();
            let mut sink = SinkController::with_fds(40, w_out.as_raw_fd(), w_err.as_raw_fd());
            let reader = spawn_pipe_reader(r_out);
            sink.push_stdout(&vec![b'H'; 128 * 1024]);
            sink.note_lane_eof(true);
            sink.note_lane_eof(false);
            rt.block_on(async {
                let (mut s1, mut s2, mut s3, mut s4) = make_sigs();
                let sig = sink
                    .drain_bulk_progress_gated_async(
                        tokio::time::Instant::now() + Duration::from_millis(200),
                        &mut s1,
                        &mut s2,
                        &mut s3,
                        &mut s4,
                    )
                    .await;
                assert!(sig.is_none());
            });
            let snap = sink.freeze_bulk_and_snapshot(false);
            assert_eq!(snap.stdout_bytes, 128 * 1024);
            assert_eq!(snap.stdout_dropped_bytes, 0);
            drop(sink);
            drop((w_out, w_err));
            assert_eq!(reader.join().unwrap().len(), 128 * 1024);
            drop(r_err);
        }

        // Part B: Hard deadline cutoff stops any new bulk write after deadline, even BEFORE freeze
        // (verified under both roomy and pressured 512 B pipe headroom).
        for pressured_headroom in [None, Some(512usize)] {
            let (r_out, w_out) = os::pipe_cloexec().unwrap();
            let (r_err, w_err) = os::pipe_cloexec().unwrap();
            let out_prefix = pressured_headroom.map_or(0, |free| {
                prefill_pipe_leaving_free(r_out.as_raw_fd(), w_out.as_raw_fd(), free)
            });
            let err_prefix = pressured_headroom.map_or(0, |free| {
                prefill_pipe_leaving_free(r_err.as_raw_fd(), w_err.as_raw_fd(), free)
            });
            let out_raw = w_out.as_raw_fd();
            let entered = Arc::new(Barrier::new(2));
            let release = Arc::new(Barrier::new(2));
            let write_calls = Arc::new(AtomicUsize::new(0));
            let (e_c, r_c, w_c) = (
                Arc::clone(&entered),
                Arc::clone(&release),
                Arc::clone(&write_calls),
            );

            let mut sink = SinkController::with_fds(40, out_raw, w_err.as_raw_fd());
            sink.set_test_before_write(Arc::new(move |fd| {
                if fd == out_raw && w_c.fetch_add(1, Ordering::SeqCst) == 0 {
                    e_c.wait();
                    r_c.wait();
                }
            }));

            // Queue 16 KiB (4x 4 KiB single-lane chunks); worker stalls on chunk 1.
            sink.push_stdout(&vec![b'D'; 16_384]);
            entered.wait();

            rt.block_on(async {
                let (mut s1, mut s2, mut s3, mut s4) = make_sigs();
                let sig = sink
                    .drain_bulk_progress_gated_async(
                        tokio::time::Instant::now() + Duration::from_millis(20),
                        &mut s1,
                        &mut s2,
                        &mut s3,
                        &mut s4,
                    )
                    .await;
                assert!(sig.is_none());
            });

            // Release chunk 1 AFTER deadline expired (without calling freeze yet): worker MUST NOT start chunk 2!
            let out_reader = spawn_pipe_reader(r_out);
            let err_reader = spawn_pipe_reader(r_err);
            release.wait();
            let ack_dl = Instant::now() + Duration::from_secs(2);
            while sink.stats().accounting.stdout.in_flight_bytes > 0 && Instant::now() < ack_dl {
                std::thread::sleep(Duration::from_millis(1));
            }
            std::thread::sleep(Duration::from_millis(15));
            assert_eq!(
                write_calls.load(Ordering::SeqCst),
                1,
                "worker must not start any new bulk write after drain deadline"
            );
            let snap = sink.freeze_bulk_and_snapshot(false);
            assert_eq!(snap.accounting.stdout.in_flight_bytes, 0);
            assert_eq!(snap.accounting.stdout.forwarded_bytes, 4096);
            assert_eq!(snap.accounting.stdout.undrained_ring_bytes, 12_288);

            // Priority alert on stderr still delivers cleanly after bulk deadline!
            sink.push_timeout_alert(
                b"[headless-exec] outcome=wall_timeout exit_code=125\n".to_vec(),
            );
            assert!(sink.drain_to_completion_for_test(Duration::from_secs(1)));
            assert!(sink.wait_worker_finished_for_test(Duration::from_secs(1)));
            drop(sink);
            drop((w_out, w_err));
            let out_buf = out_reader.join().unwrap();
            assert!(out_buf[..out_prefix].iter().all(|&b| b == b'P'));
            assert_eq!(out_buf.len() - out_prefix, 4096);
            assert!(out_buf[out_prefix..].iter().all(|&b| b == b'D'));
            let err_buf = err_reader.join().unwrap();
            assert!(err_buf[..err_prefix].iter().all(|&b| b == b'P'));
            assert!(
                String::from_utf8_lossy(&err_buf[err_prefix..]).contains("outcome=wall_timeout")
            );
        }
    }

    /// Q Pass 2 #4: arming `arm_bulk_deadline` BEFORE the first (pipe) drain prevents a writer
    /// unblocking at/after cutoff from selecting a second chunk while the first drain is still pending.
    #[test]
    fn arm_bulk_deadline_before_pipe_drain_blocks_late_unblock_second_chunk() {
        let dir = std::env::temp_dir().join(format!("hx-sink-armdl-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let out_p = dir.join("out.log");
        let out_fd = os::open_raw_nofollow(
            &out_p,
            libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
            0o600,
        )
        .unwrap();
        let (r_err, w_err) = os::pipe_cloexec().unwrap();
        let out_raw = out_fd.as_raw_fd();

        let entered = Arc::new(Barrier::new(2));
        let release = Arc::new(Barrier::new(2));
        let write_calls = Arc::new(AtomicUsize::new(0));
        let (e_c, r_c, w_c) = (
            Arc::clone(&entered),
            Arc::clone(&release),
            Arc::clone(&write_calls),
        );

        let mut sink = SinkController::with_fds(40, out_raw, w_err.as_raw_fd());
        sink.set_test_before_write(Arc::new(move |fd| {
            if fd == out_raw && w_c.fetch_add(1, Ordering::SeqCst) == 0 {
                e_c.wait();
                r_c.wait();
            }
        }));

        // Fill S_ISREG lane to 512 KiB (16 KiB stalled in flight + 496 KiB queued) so pipe drain pauses.
        sink.push_stdout(&[b'A'; 16_384]);
        entered.wait();
        sink.push_stdout(&vec![b'B'; MAX_LANE_BYTES - 16_384]);

        let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
        let waker = Waker::from(Arc::clone(&cw));
        let mut cx = Context::from_waker(&waker);
        assert_eq!(
            sink.poll_read_credit(true, 16_384, &mut cx),
            ReadCredit::Paused
        );

        // Arm deadline BEFORE pipe drain starts (no drain_bulk_progress_gated_async or freeze yet).
        sink.arm_bulk_deadline(tokio::time::Instant::now() + Duration::from_millis(20));
        std::thread::sleep(Duration::from_millis(25));

        // Writer unblocks at/after cutoff while first drain is still pending: MUST NOT pick chunk 2!
        release.wait();
        let wake_dl = Instant::now() + Duration::from_secs(2);
        while cw.0.load(Ordering::SeqCst) == 0 && Instant::now() < wake_dl {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert!(cw.0.load(Ordering::SeqCst) >= 1);
        std::thread::sleep(Duration::from_millis(15));
        assert_eq!(
            write_calls.load(Ordering::SeqCst),
            1,
            "unblocked writer must reject selecting a second chunk after armed deadline"
        );

        let snap = sink.freeze_bulk_and_snapshot(false);
        assert_eq!(snap.accounting.stdout.forwarded_bytes, 16_384);
        assert_eq!(
            snap.accounting.stdout.undrained_ring_bytes,
            (MAX_LANE_BYTES - 16_384) as u64
        );
        assert_eq!(snap.accounting.stdout.in_flight_bytes, 0);
        assert_eq!(snap.accounting.stdout.evicted_bytes, 0);
        assert_eq!(std::fs::metadata(&out_p).unwrap().len(), 16_384);

        drop(sink);
        drop((out_fd, r_err, w_err));
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// Q Pass 2 #13 (V19): stalled regular-file write under armed timeout cutoff freezes truthfully
    /// BEFORE barrier release, delivers timeout + loss alerts on live independent stderr, and never
    /// revises frozen stats or starts a second chunk on late completion.
    #[test]
    fn stalled_regular_file_backpressure_timeout_cutoff_and_truthful_freeze() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_io()
            .enable_time()
            .build()
            .unwrap();
        let dir = std::env::temp_dir().join(format!("hx-sink-v19stall-{}", os::random_hex(6)));
        std::fs::create_dir_all(&dir).unwrap();
        let out_p = dir.join("stalled.log");
        let out_fd = os::open_raw_nofollow(
            &out_p,
            libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
            0o600,
        )
        .unwrap();
        let (r_err, w_err) = os::pipe_cloexec().unwrap();
        let out_raw = out_fd.as_raw_fd();

        let entered = Arc::new(Barrier::new(2));
        let release = Arc::new(Barrier::new(2));
        let write_calls = Arc::new(AtomicUsize::new(0));
        let (e_c, r_c, w_c) = (
            Arc::clone(&entered),
            Arc::clone(&release),
            Arc::clone(&write_calls),
        );

        let mut sink = SinkController::with_fds(40, out_raw, w_err.as_raw_fd());
        assert!(!sink.is_shared_dest());
        sink.set_test_before_write(Arc::new(move |fd| {
            if fd == out_raw && w_c.fetch_add(1, Ordering::SeqCst) == 0 {
                e_c.wait();
                r_c.wait();
            }
        }));

        sink.push_stdout(&[b'S'; 16_384]);
        entered.wait();
        sink.push_stdout(&vec![b'T'; MAX_LANE_BYTES - 16_384]);

        let cw = Arc::new(CountingWaker(AtomicUsize::new(0)));
        let waker = Waker::from(Arc::clone(&cw));
        let mut cx = Context::from_waker(&waker);
        assert_eq!(
            sink.poll_read_credit(true, 16_384, &mut cx),
            ReadCredit::Paused
        );
        assert_eq!(
            sink.poll_read_credit(false, 16_384, &mut cx),
            ReadCredit::Ready(16_384)
        );

        // Timeout fires while regular-file write is STILL stalled (barrier NOT released!).
        sink.inhibit_diagnostic_bulk();
        let dl = tokio::time::Instant::now() + Duration::from_millis(20);
        sink.arm_bulk_deadline(dl);
        let t0 = Instant::now();
        rt.block_on(async {
            let mut s1 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).unwrap();
            let mut s2 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::interrupt()).unwrap();
            let mut s3 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::hangup()).unwrap();
            let mut s4 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::quit()).unwrap();
            let sig = sink
                .drain_bulk_progress_gated_async(dl, &mut s1, &mut s2, &mut s3, &mut s4)
                .await;
            assert!(sig.is_none());
        });
        assert!(t0.elapsed() < Duration::from_millis(120));

        // Freeze truthfully BEFORE releasing stalled S_ISREG write.
        let snap = sink.freeze_bulk_and_snapshot(false);
        assert_eq!(snap.stdout_bytes, MAX_LANE_BYTES as u64);
        assert_eq!(snap.accounting.stdout.forwarded_bytes, 0);
        assert_eq!(snap.accounting.stdout.evicted_bytes, 0);
        assert_eq!(snap.accounting.stdout.in_flight_bytes, 16_384);
        assert_eq!(
            snap.accounting.stdout.undrained_ring_bytes,
            (MAX_LANE_BYTES - 16_384) as u64
        );
        assert!(!snap.stdout_eof);
        assert!(
            cw.0.load(Ordering::SeqCst) >= 1,
            "freeze must wake paused lane"
        );

        // Live independent stderr receives BOTH timeout alert and loss warning while stdout is STILL stalled!
        let err_reader = spawn_pipe_reader(r_err);
        sink.push_timeout_alert(b"[headless-exec] outcome=wall_timeout exit_code=125\n".to_vec());
        sink.warn_if_incomplete();
        rt.block_on(async {
            let mut s1 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).unwrap();
            let mut s2 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::interrupt()).unwrap();
            let mut s3 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::hangup()).unwrap();
            let mut s4 =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::quit()).unwrap();
            let (_, sig) = sink
                .finish_alerts_async(
                    tokio::time::Instant::now() + Duration::from_millis(50),
                    &mut s1,
                    &mut s2,
                    &mut s3,
                    &mut s4,
                )
                .await;
            assert!(sig.is_none());
        });
        drop(w_err);
        let ebuf = err_reader.join().unwrap();
        let etxt = String::from_utf8_lossy(&ebuf);
        assert!(
            etxt.contains("outcome=wall_timeout exit_code=125"),
            "{etxt:?}"
        );
        assert!(etxt.contains("incomplete output delivery"), "{etxt:?}");

        // Release stalled write: zero second chunk started, frozen stats NEVER revised!
        release.wait();
        std::thread::sleep(Duration::from_millis(15));
        assert_eq!(write_calls.load(Ordering::SeqCst), 1);
        assert_eq!(sink.stats(), snap);
        drop(sink);
        drop(out_fd);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
