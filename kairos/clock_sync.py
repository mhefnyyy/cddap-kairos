"""
KAIROS/1 clock synchronization  (Phase 2, Member 2: feature/clock-sync)
=====================================================================

Everything a client needs to estimate   offset = server_clock - client_clock.

    T1  client sends SYNC_REQ        (client clock, header Send_Time)
    T2  server receives it           (server clock, SYNC_RESP body)
    T3  server sends SYNC_RESP       (server clock, header Send_Time)
    T4  client receives SYNC_RESP    (client clock)

    RTT    = (T4 - T1) - (T3 - T2)
    offset = ((T2 - T1) + (T3 - T4)) / 2
    corrected_time = local_time + offset

What this module adds on top of Phase 1 (which kept all of this inside client.py):

  * Probe table   - a SYNC_REQ is recorded *before* it is sent (no race with a
                    fast reply), probes are matched by their echoed T1, and
                    unanswered probes expire by AGE, not by sequence number
                    (Phase 1 deleted min(seq), which is the newest probe right
                    after the 16-bit sequence number wraps around).
  * Validation    - replies with an unknown/expired/duplicate T1, a negative RTT,
                    T3 < T2 or an absurd RTT are rejected with a reason.
  * RWO filter    - unchanged maths (original mechanism #1), now resettable.
  * Readiness     - NO_SAMPLES -> WARMING_UP -> READY, and STALE when no valid
                    sample arrived recently.  Replaces the server's blind 2 s wait.
  * Session reset - set_session() clears all timing state when the session id
                    (epoch) changes, so samples from an old session never mix in.
  * Snapshot      - one thread-safe, consistent view (offset, RTT statistics,
                    freshness, readiness) for the scheduler and the logs.

The module does no I/O.  The caller passes timestamps in and injects the local
clock, so every behaviour can be unit-tested with a fake clock.
Standard library only.
"""
from __future__ import annotations

import statistics
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

# Readiness states (strings so they can go straight into CSV files)
NO_SAMPLES = "NO_SAMPLES"   # nothing valid yet in this session
WARMING_UP = "WARMING_UP"   # some samples, fewer than min_samples
READY = "READY"             # enough samples, and the newest one is fresh
STALE = "STALE"             # had samples, but none valid for max_sample_age_us

# Rejection reasons for a SYNC_RESP
R_UNMATCHED = "unmatched"         # T1 echo is not an outstanding probe (unknown, duplicate, old session)
R_EXPIRED = "expired"             # reply came back after probe_timeout_us
R_NEGATIVE_RTT = "negative_rtt"   # (T4-T1) < (T3-T2): impossible, timestamps are wrong
R_SERVER_ORDER = "server_order"   # T3 < T2: server replied before it received
R_RTT_TOO_LARGE = "rtt_too_large"  # RTT above max_rtt_us: useless for timing


def four_timestamp(t1: int, t2: int, t3: int, t4: int) -> Tuple[int, int]:
    """Return (rtt_us, offset_us) from the four timestamps (all microseconds).

    offset = server - client.  Exact when the trip to the server takes as long
    as the trip back; otherwise biased by (forward_delay - return_delay) / 2.
    Integer arithmetic; the offset is floored to whole microseconds.
    """
    rtt = (t4 - t1) - (t3 - t2)
    offset = ((t2 - t1) + (t3 - t4)) // 2
    return rtt, offset


# ---------------------------------------------------------------------------
# Original mechanism #1: RTT-Weighted rolling Offset (RWO) filter
# ---------------------------------------------------------------------------
class RWOFilter:
    """
    Keeps the last `window` (rtt, offset) samples.  Samples whose RTT is an
    outlier (> median + k * MAD) are ignored; the rest are averaged with weight
    1 / max(RTT, floor_us), so fast round trips (little queueing, more likely
    symmetric) dominate the estimate.

        MAD             = median(|RTT_i - median(RTT)|)
        weight_i        = 1 / max(RTT_i, floor_us)
        filtered_offset = sum(weight_i * offset_i) / sum(weight_i)

    Same maths and defaults as Phase 1 (window 8, k 3, floor 50 us).
    """

    def __init__(self, window: int = 8, k: float = 3.0, floor_us: int = 50):
        if window < 1:
            raise ValueError("window must be >= 1")
        self.window, self.k, self.floor = window, k, floor_us
        self.samples: List[Tuple[int, int]] = []     # (rtt_us, offset_us), oldest first

    def add(self, rtt_us: int, offset_us: int) -> int:
        self.samples.append((rtt_us, offset_us))
        if len(self.samples) > self.window:
            self.samples.pop(0)
        return self.estimate()

    def estimate(self) -> int:
        if not self.samples:
            return 0
        rtts = [r for r, _ in self.samples]
        med = statistics.median(rtts)
        mad = statistics.median([abs(r - med) for r in rtts]) or 1
        keep = [(r, o) for r, o in self.samples if r <= med + self.k * mad]
        if not keep:
            keep = self.samples
        wsum = sum(1.0 / max(r, self.floor) for r, _ in keep)
        return int(round(sum(o / max(r, self.floor) for r, o in keep) / wsum))

    def rtt_jitter_us(self) -> int:
        """Population standard deviation of the RTTs in the window (us)."""
        rtts = [r for r, _ in self.samples]
        return int(statistics.pstdev(rtts)) if len(rtts) >= 2 else 0

    def rtts(self) -> List[int]:
        return [r for r, _ in self.samples]

    def n(self) -> int:
        return len(self.samples)

    def reset(self):
        self.samples.clear()


# ---------------------------------------------------------------------------
# Configuration, results and snapshot
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SyncConfig:
    window: int = 8                      # RWO window (samples)
    k: float = 3.0                       # RWO outlier threshold (MADs)
    floor_us: int = 50                   # RWO weight floor
    min_samples: int = 4                 # samples needed before READY
    max_sample_age_us: int = 1_000_000   # newest valid sample must be younger than this (else STALE)
    probe_timeout_us: int = 2_000_000    # unanswered probe is forgotten after this
    max_rtt_us: int = 2_000_000          # replies with a larger RTT are rejected
    max_pending: int = 64                # hard cap on outstanding probes

    def __post_init__(self):
        if self.min_samples < 1 or self.min_samples > self.window:
            raise ValueError("need 1 <= min_samples <= window")


@dataclass(frozen=True)
class SampleResult:
    """Outcome of one SYNC_RESP.  Rejected replies carry reason != ''."""
    accepted: bool
    reason: str = ""
    seq: int = -1                        # sequence number of the matching SYNC_REQ
    rtt_us: int = 0
    raw_offset_us: int = 0
    filtered_offset_us: int = 0
    n_samples: int = 0
    rtt_jitter_us: int = 0
    state: str = NO_SAMPLES
    session: Optional[int] = None


@dataclass(frozen=True)
class SyncSnapshot:
    """A consistent, read-only view of the synchronization state."""
    session: Optional[int]
    state: str                    # NO_SAMPLES / WARMING_UP / READY / STALE
    ready: bool                   # state == READY
    offset_us: int                # filtered offset (server - client); 0 if no samples
    raw_offset_us: int            # offset of the newest accepted sample
    rtt_us: int                   # RTT of the newest accepted sample
    n_samples: int                # samples in the RWO window
    rtt_mean_us: float            # over the window
    rtt_std_us: float             # population std dev over the window (us)
    rtt_var_us2: float            # population variance over the window (us^2)
    last_sample_age_us: Optional[int]   # local now - T4 of newest sample; None if none
    pending_probes: int
    probes_sent: int
    accepted: int
    rejected: Dict[str, int]
    expired_probes: int

    # convenience units for reports
    @property
    def rtt_std_ms(self) -> float:
        return self.rtt_std_us / 1000.0

    @property
    def rtt_var_ms2(self) -> float:
        return self.rtt_var_us2 / 1_000_000.0


# ---------------------------------------------------------------------------
# The synchronizer
# ---------------------------------------------------------------------------
class ClockSync:
    """
    Thread-safe clock synchronizer.  Typical use inside the client:

        sync = ClockSync(SyncConfig(), clock=client.local_now)
        # sync thread, under the client's send lock, BEFORE sendto():
        sync.register_probe(seq, t1)
        # receive thread, on SYNC_RESP:
        result = sync.on_response(t1_echo, t2, t3, t4)
        # scheduler / executor:
        snap = sync.snapshot();  if snap.ready: target_local = target_server - snap.offset_us
    """

    def __init__(self, config: Optional[SyncConfig] = None,
                 clock: Optional[Callable[[], int]] = None):
        self.cfg = config or SyncConfig()
        self._clock = clock               # local clock in us (same clock as T1/T4)
        self._lock = threading.RLock()
        self._filter = RWOFilter(self.cfg.window, self.cfg.k, self.cfg.floor_us)
        self._pending: Dict[int, Tuple[int, int]] = {}   # t1_us -> (seq, t1_us)
        self._session: Optional[int] = None
        self._offset_us = 0
        self._last_raw_offset_us = 0
        self._last_rtt_us = 0
        self._last_sample_local_us: Optional[int] = None
        self.probes_sent = 0
        self.accepted = 0
        self.expired_probes = 0
        self.rejected: Dict[str, int] = {}
        self.resets = 0

    # ---- session ---------------------------------------------------------
    def set_session(self, session_id: Optional[int]) -> bool:
        """Adopt a session id.  A *different* id clears all timing state.
        Returns True if a reset happened."""
        with self._lock:
            if session_id == self._session:
                return False
            changed = self._session is not None
            self._session = session_id
            if changed:
                self._reset_locked()
            return changed

    def reset(self):
        """Forget every sample and outstanding probe (keeps the session id)."""
        with self._lock:
            self._reset_locked()

    def _reset_locked(self):
        self._filter.reset()
        self._pending.clear()
        self._offset_us = 0
        self._last_raw_offset_us = 0
        self._last_rtt_us = 0
        self._last_sample_local_us = None
        self.resets += 1

    # ---- probes ----------------------------------------------------------
    def register_probe(self, seq: int, t1_us: int):
        """Record an outstanding SYNC_REQ.  Call this BEFORE the datagram is sent."""
        with self._lock:
            self._expire_locked(t1_us)
            if len(self._pending) >= self.cfg.max_pending:
                oldest = min(self._pending)           # keys are T1: smallest = oldest
                del self._pending[oldest]
                self.expired_probes += 1
            self._pending[t1_us] = (seq, t1_us)
            self.probes_sent += 1

    def _expire_locked(self, now_us: int):
        limit = now_us - self.cfg.probe_timeout_us
        old = [t1 for t1 in self._pending if t1 < limit]
        for t1 in old:
            del self._pending[t1]
        self.expired_probes += len(old)

    def _reject_locked(self, reason: str, seq: int = -1, rtt: int = 0, raw: int = 0) -> SampleResult:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1
        return SampleResult(False, reason, seq, rtt, raw, self._offset_us, self._filter.n(),
                            self._filter.rtt_jitter_us(), self._state_locked(), self._session)

    # ---- replies ---------------------------------------------------------
    def on_response(self, t1_echo: int, t2: int, t3: int, t4: int) -> SampleResult:
        """Validate one SYNC_RESP and, if valid, feed it to the RWO filter."""
        with self._lock:
            probe = self._pending.pop(t1_echo, None)
            if probe is None:
                return self._reject_locked(R_UNMATCHED)
            seq = probe[0]
            rtt, raw = four_timestamp(t1_echo, t2, t3, t4)
            if t4 - t1_echo > self.cfg.probe_timeout_us:
                self.expired_probes += 1
                return self._reject_locked(R_EXPIRED, seq, rtt, raw)
            if t3 < t2:
                return self._reject_locked(R_SERVER_ORDER, seq, rtt, raw)
            if rtt < 0:
                return self._reject_locked(R_NEGATIVE_RTT, seq, rtt, raw)
            if rtt > self.cfg.max_rtt_us:
                return self._reject_locked(R_RTT_TOO_LARGE, seq, rtt, raw)
            self._offset_us = self._filter.add(rtt, raw)
            self._last_raw_offset_us = raw
            self._last_rtt_us = rtt
            self._last_sample_local_us = t4
            self.accepted += 1
            self._expire_locked(t4)
            return SampleResult(True, "", seq, rtt, raw, self._offset_us, self._filter.n(),
                                self._filter.rtt_jitter_us(), self._state_locked(), self._session)

    # ---- readiness -------------------------------------------------------
    def _age_locked(self) -> Optional[int]:
        if self._last_sample_local_us is None or self._clock is None:
            return None
        return max(0, self._clock() - self._last_sample_local_us)

    def _state_locked(self) -> str:
        n = self._filter.n()
        if n == 0:
            return NO_SAMPLES
        age = self._age_locked()
        if age is not None and age > self.cfg.max_sample_age_us:
            return STALE
        if n < self.cfg.min_samples:
            return WARMING_UP
        return READY

    def state(self) -> str:
        with self._lock:
            return self._state_locked()

    def is_ready(self) -> bool:
        return self.state() == READY

    # ---- read access -----------------------------------------------------
    def offset_us(self) -> int:
        with self._lock:
            return self._offset_us

    def last_rtt_us(self) -> int:
        with self._lock:
            return self._last_rtt_us

    def rtt_jitter_us(self) -> int:
        with self._lock:
            return self._filter.rtt_jitter_us()

    @property
    def filter(self) -> RWOFilter:
        """The RWO filter itself, for tests and diagnostics only.  Adding samples
        here bypasses validation; normal code must use on_response()."""
        return self._filter

    @property
    def session(self) -> Optional[int]:
        with self._lock:
            return self._session

    def snapshot(self) -> SyncSnapshot:
        with self._lock:
            rtts = self._filter.rtts()
            mean = statistics.fmean(rtts) if rtts else 0.0
            var = statistics.pvariance(rtts) if len(rtts) >= 2 else 0.0
            state = self._state_locked()
            return SyncSnapshot(
                session=self._session, state=state, ready=(state == READY),
                offset_us=self._offset_us, raw_offset_us=self._last_raw_offset_us,
                rtt_us=self._last_rtt_us, n_samples=len(rtts),
                rtt_mean_us=mean, rtt_std_us=var ** 0.5, rtt_var_us2=var,
                last_sample_age_us=self._age_locked(), pending_probes=len(self._pending),
                probes_sent=self.probes_sent, accepted=self.accepted,
                rejected=dict(self.rejected), expired_probes=self.expired_probes,
            )
