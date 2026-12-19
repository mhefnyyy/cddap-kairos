"""
KAIROS/1 deadline scheduler (Phase 2, Member 3).

Turns an EXECUTE_AT (server-time deadline) into a local firing instant, buffers
it in a deadline heap and fires it on time.  The module is split in two so the
timing logic can be tested deterministically:

  * DeadlineScheduler   pure, clock-free core: admission, duplicate / session /
                        readiness checks, late-drop decision, deadline heap.
                        Every method takes the current time as an argument, so
                        unit tests drive it with a fake clock.
  * SchedulerRunner     the executor thread: sleeps on a monotonic clock, spins
                        for the last few ms, fires due commands and reports
                        each outcome through a callback.  Joins cleanly.

Offset snapshot policy (documented in Mini-RFC section 5, "Deadline execution")
-------------------------------------------------------------------------------
* The clock offset (server - local) is snapshotted ONCE, when the command is
  admitted:   target_local = target_server - offset_sched.
* The remaining time (target_local - local_now) is converted into a target on
  the MONOTONIC clock, and the executor waits on that monotonic target.  A
  wall-clock step (NTP, manual change) after admission therefore cannot move
  the firing instant; a wall-clock step before admission is absorbed by the
  next sync samples like any other offset change.
* The confirmation reports corrected_exec = local_exec + offset_sched, i.e. the
  SAME offset that was used for scheduling, so "target", "executed" and
  "error" are all expressed with one consistent offset.  The offset current at
  execution time (offset_exec) is recorded separately in the CSV so analysis
  can see how much the estimate drifted while the command was buffered.

Outcome states (kept separate on purpose)
-----------------------------------------
  EXECUTED           fired; overshoot_us = local_exec - target_local (>= 0)
  LATE_DROPPED       arrived after its adjusted deadline -> never executed
  DUPLICATE          same (session, cmd_id) already seen -> never executed twice
  REJECTED_NOT_READY clock sync not ready yet -> not executed
  REJECTED_SESSION   command carries a stale/foreign session id -> not executed
  CANCELLED          still queued at shutdown or purged by a session change
A command that never arrives produces no local record at all; the analysis
side reports it as "missing", never as late.
"""
from __future__ import annotations

import heapq
import itertools
import sys
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, Set, Tuple

# Executor stops sleeping this long before the deadline and spin-waits.
# Windows' default timer granularity is ~15.6 ms, so it needs a bigger margin.
SPIN_MARGIN_US = 25_000 if sys.platform.startswith("win") else 3_000


class Outcome(str, Enum):
    QUEUED = "QUEUED"
    EXECUTED = "EXECUTED"
    LATE_DROPPED = "LATE_DROPPED"
    DUPLICATE = "DUPLICATE"
    REJECTED_NOT_READY = "REJECTED_NOT_READY"
    REJECTED_SESSION = "REJECTED_SESSION"
    CANCELLED = "CANCELLED"


# Column order of <client>_exec.csv.  The first 11 columns are the Phase 1
# schema unchanged (so existing tooling keeps working); new columns follow.
EXEC_CSV_COLUMNS = [
    "cmd_id", "action", "status", "arrival_local_us", "target_server_us",
    "target_local_us", "margin_ms", "local_exec_us", "corrected_exec_us",
    "offset_us", "rtt_us",
    # --- Phase 2 additions ---
    "session", "lead_ms", "offset_sched_us", "offset_exec_us", "overshoot_us",
    "target_error_us", "note",
]


@dataclass
class Command:
    """One EXECUTE_AT as seen by this client."""
    cmd_id: int
    action: int
    target_server_us: int
    lead_ms: int
    session: int
    arrival_local_us: int = 0
    arrival_mono_us: int = 0
    offset_sched_us: int = 0
    target_local_us: int = 0
    target_mono_us: int = 0
    rtt_us: int = 0

    @property
    def key(self) -> Tuple[int, int]:
        """Command identity: cmd_id is only unique within one session."""
        return (self.session, self.cmd_id)

    @property
    def margin_us(self) -> int:
        return self.target_local_us - self.arrival_local_us


@dataclass
class Record:
    """Outcome of one command; one row of <client>_exec.csv."""
    cmd: Command
    status: Outcome
    local_exec_us: Optional[int] = None
    offset_exec_us: Optional[int] = None
    note: str = ""

    @property
    def corrected_exec_us(self) -> Optional[int]:
        if self.local_exec_us is None:
            return None
        return self.local_exec_us + self.cmd.offset_sched_us

    @property
    def overshoot_us(self) -> Optional[int]:
        if self.local_exec_us is None:
            return None
        return self.local_exec_us - self.cmd.target_local_us

    @property
    def target_error_us(self) -> Optional[int]:
        """corrected execution minus the server deadline (signed)."""
        c = self.corrected_exec_us
        return None if c is None else c - self.cmd.target_server_us

    def csv_row(self, action_name: Callable[[int], str] = str) -> list:
        c = self.cmd
        blank = lambda v: "" if v is None else v
        return [
            c.cmd_id, action_name(c.action), self.status.value, c.arrival_local_us,
            c.target_server_us, c.target_local_us, f"{c.margin_us / 1000.0:.3f}",
            blank(self.local_exec_us), blank(self.corrected_exec_us),
            c.offset_sched_us, c.rtt_us,
            c.session, c.lead_ms, c.offset_sched_us, blank(self.offset_exec_us),
            blank(self.overshoot_us), blank(self.target_error_us), self.note,
        ]


class DeadlineScheduler:
    """
    Clock-free scheduling core.  Not thread-safe by itself: SchedulerRunner
    serialises every call under its condition variable.
    """

    def __init__(self, remember: int = 4096):
        self._heap: List[Tuple[int, int, Command]] = []   # (target_mono, tiebreak, cmd)
        self._tie = itertools.count()
        self._seen: Set[Tuple[int, int]] = set()
        self._seen_order: List[Tuple[int, int]] = []
        self._remember = remember
        self.session: Optional[int] = None

    # -- session handling -------------------------------------------------------
    def set_session(self, session: Optional[int]) -> List[Record]:
        """Adopt a new session id; queued commands of the old one are cancelled."""
        if session == self.session:
            return []
        old = self.session
        self.session = session
        cancelled = [Record(cmd, Outcome.CANCELLED, note=f"session {old}->{session}")
                     for _, _, cmd in self._heap if cmd.session != session]
        self._heap = [e for e in self._heap if e[2].session == session]
        heapq.heapify(self._heap)
        return cancelled

    # -- admission ---------------------------------------------------------------
    def admit(self, cmd: Command, local_now_us: int, mono_now_us: int,
              offset_us: int, ready: bool = True) -> Record:
        """
        Decide what to do with a freshly received command.  Returns a Record
        whose status is QUEUED (now buffered) or a terminal rejection.
        """
        cmd.arrival_local_us = local_now_us
        cmd.arrival_mono_us = mono_now_us
        cmd.offset_sched_us = offset_us
        cmd.target_local_us = cmd.target_server_us - offset_us
        cmd.target_mono_us = mono_now_us + (cmd.target_local_us - local_now_us)

        if self.session is not None and cmd.session != self.session:
            return Record(cmd, Outcome.REJECTED_SESSION,
                          note=f"expected session {self.session}")
        if cmd.key in self._seen:
            return Record(cmd, Outcome.DUPLICATE)
        if not ready:
            # not remembered: a retransmission after readiness may still run
            return Record(cmd, Outcome.REJECTED_NOT_READY)
        self._remember_key(cmd.key)
        if cmd.target_local_us <= local_now_us:
            return Record(cmd, Outcome.LATE_DROPPED,
                          note=f"late by {(local_now_us - cmd.target_local_us) / 1000:.3f} ms")
        heapq.heappush(self._heap, (cmd.target_mono_us, next(self._tie), cmd))
        return Record(cmd, Outcome.QUEUED)

    def _remember_key(self, key: Tuple[int, int]):
        self._seen.add(key)
        self._seen_order.append(key)
        if len(self._seen_order) > self._remember:     # bounded memory
            self._seen.discard(self._seen_order.pop(0))

    # -- heap access -----------------------------------------------------------
    def next_deadline_mono(self) -> Optional[int]:
        return self._heap[0][0] if self._heap else None

    def pop_due(self, mono_now_us: int, horizon_us: int = 0) -> List[Command]:
        """Pop every command whose monotonic target is <= now + horizon."""
        due = []
        while self._heap and self._heap[0][0] <= mono_now_us + horizon_us:
            due.append(heapq.heappop(self._heap)[2])
        return due

    def pop_next(self) -> Command:
        return heapq.heappop(self._heap)[2]

    def drain(self, note: str = "shutdown") -> List[Record]:
        out = [Record(e[2], Outcome.CANCELLED, note=note) for e in sorted(self._heap)]
        self._heap.clear()
        return out

    def __len__(self) -> int:
        return len(self._heap)


def mono_us() -> int:
    return time.perf_counter_ns() // 1000


class SchedulerRunner:
    """
    Executor thread around DeadlineScheduler.

    Interface with the clock-sync side (Member 2):
        offset_fn()  -> int    current filtered offset, server - local, in us
        ready_fn()   -> bool   enough fresh valid sync samples to trust offset
    Interface with the client:
        local_fn()   -> int    this node's (possibly skewed) local clock, us
        on_outcome(Record)     called for EVERY terminal outcome, from either
                               the receive thread (rejections) or the executor
                               thread (EXECUTED / CANCELLED).  Must be quick.
    """

    def __init__(self, local_fn: Callable[[], int], offset_fn: Callable[[], int],
                 on_outcome: Callable[[Record], None],
                 ready_fn: Callable[[], bool] = lambda: True,
                 mono_fn: Callable[[], int] = mono_us,
                 spin_margin_us: int = SPIN_MARGIN_US, remember: int = 4096):
        self.core = DeadlineScheduler(remember=remember)
        self.local_fn, self.offset_fn, self.ready_fn = local_fn, offset_fn, ready_fn
        self.mono_fn = mono_fn
        self.on_outcome = on_outcome
        self.spin_margin_us = spin_margin_us
        self.cv = threading.Condition()
        self._running = False
        self._generation = 0
        self._thread: Optional[threading.Thread] = None

    # -- lifecycle ---------------------------------------------------------------
    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="kairos-executor")
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> List[Record]:
        """Stop the executor, join it, and cancel whatever is still queued."""
        with self.cv:
            self._running = False
            self.cv.notify_all()
        if self._thread is not None:
            self._thread.join(timeout)
        with self.cv:
            leftovers = self.core.drain()
        for r in leftovers:
            self.on_outcome(r)
        return leftovers

    # -- called from the receive thread -------------------------------------------
    def set_session(self, session: Optional[int]):
        with self.cv:
            if self.core.session != session:
                self._generation += 1
            cancelled = self.core.set_session(session)
            self.cv.notify()
        for r in cancelled:
            self.on_outcome(r)

    def submit(self, cmd: Command) -> Record:
        offset, ready = self.offset_fn(), self.ready_fn()   # one snapshot
        with self.cv:
            rec = self.core.admit(cmd, self.local_fn(), self.mono_fn(), offset, ready)
            if rec.status is Outcome.QUEUED:
                self.cv.notify()
        if rec.status is not Outcome.QUEUED:
            self.on_outcome(rec)
        return rec

    def pending(self) -> int:
        with self.cv:
            return len(self.core)

    # -- executor thread ---------------------------------------------------------
    def _loop(self):
        while True:
            with self.cv:
                if not self._running:
                    return
                nxt = self.core.next_deadline_mono()
                if nxt is None:
                    self.cv.wait(0.1)
                    continue
                wait_us = nxt - self.mono_fn()
                if wait_us > self.spin_margin_us + 1000:
                    # coarse sleep; a new earlier command or stop() wakes us
                    self.cv.wait((wait_us - self.spin_margin_us) / 1e6)
                    continue
                cmd = self.core.pop_next()
                generation = self._generation
            # fine-grained spin outside the lock for sub-ms precision
            while (self._running and generation == self._generation
                   and self.mono_fn() < cmd.target_mono_us):
                pass
            with self.cv:
                if not self._running or generation != self._generation:
                    rec = Record(cmd, Outcome.CANCELLED, note="session reset or shutdown")
                elif not self.ready_fn():
                    rec = Record(cmd, Outcome.REJECTED_NOT_READY, note="sync expired before firing")
                else:
                    rec = Record(cmd, Outcome.EXECUTED, local_exec_us=self.local_fn(),
                                 offset_exec_us=self.offset_fn())
            self.on_outcome(rec)
