"""
KAIROS/1 Client — Executor node (CDDAP "distributed client").

Responsibilities (Project 3, §1.1):
  * Registration      : HELLO -> WELCOME (INIT exchange).
  * Clock sync        : periodic SYNC_REQ/SYNC_RESP; RTT + offset via the
                        four-timestamp method, smoothed by the RTT-Weighted
                        rolling Offset filter (RWO, original mechanism #1).
  * Deadline execution: buffers EXECUTE_AT and fires exactly when the
                        offset-corrected clock reaches the target.
  * Late handling     : an EXECUTE_AT whose deadline already passed is
                        dropped, logged as a deadline miss and reported.

Run:  python -m kairos.client --server 127.0.0.1 --port 5600 --name c1
A simulated clock skew (--clock-skew-ms) lets the offset estimator do real
work even when every node runs on the same machine.
"""
from __future__ import annotations

import argparse
import csv
import os
import socket
import statistics
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple

from .packetlog import PacketLog
from .protocol import (ActionCommand, ConfirmStatus, Flag, MsgType, Packet,
                       now_us)

from .scheduler import EXEC_CSV_COLUMNS, Command, Outcome, Record, SchedulerRunner

if sys.platform.startswith("win"):
    try:   # 1 ms timer resolution + HIGH_PRIORITY_CLASS so the scheduler
        import ctypes  # does not park the firing thread behind other apps
        ctypes.windll.winmm.timeBeginPeriod(1)
        ctypes.windll.kernel32.SetPriorityClass(
            ctypes.windll.kernel32.GetCurrentProcess(), 0x00000080)
    except Exception:
        pass

# outcomes that are reported to the server with an ACTION_CONFIRM
_CONFIRM_STATUS = {
    Outcome.EXECUTED: ConfirmStatus.EXECUTED,
    Outcome.LATE_DROPPED: ConfirmStatus.LATE_DROPPED,
    Outcome.DUPLICATE: ConfirmStatus.DUPLICATE,
}


def _action_name(a: int) -> str:
    try:
        return ActionCommand(a).name
    except ValueError:
        return f"ACTION_{a}"
# let the spin-waiting executor thread regain the interpreter lock quickly
sys.setswitchinterval(0.0005)


# ---------------------------------------------------------------------------
# Original mechanism #1: RTT-Weighted rolling Offset (RWO)
# ---------------------------------------------------------------------------
class RWOFilter:
    """
    Keeps the last `window` (rtt, offset) samples.  Samples whose RTT is an
    outlier (> median + k * MAD) are ignored, the rest are averaged with
    weight 1/RTT so that fast, symmetric round trips dominate the estimate.
    """

    def __init__(self, window: int = 8, k: float = 3.0, floor_us: int = 50):
        self.window, self.k, self.floor = window, k, floor_us
        self.samples: List[Tuple[int, int]] = []     # (rtt_us, offset_us)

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
        rtts = [r for r, _ in self.samples]
        return int(statistics.pstdev(rtts)) if len(rtts) >= 2 else 0

    def n(self) -> int:
        return len(self.samples)


class Client:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        self.server = (socket.gethostbyname(a.server), a.port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", a.local_port))
        self.sock.settimeout(0.05)
        self.skew_us = int(a.clock_skew_ms * 1000)
        self.node_id: Optional[int] = None
        self.epoch: Optional[int] = None
        self.last_sync_mono = 0.0
        self.lead_min_ms = 300
        self.seq = 0
        self.sync_interval_ms = a.sync_interval_ms
        self.filter = RWOFilter(window=a.window)
        self.offset_us = 0                      # server_clock - local_clock
        self.last_rtt_us = 0
        self.pending: Dict[int, int] = {}        # seq of SYNC_REQ -> T1 (local)
        self.cv = threading.Condition()
        self.running = True
        self.csv_lock = threading.Lock()
        self.min_sync_samples = getattr(a, "min_sync_samples", None) or a.window
        self.scheduler = SchedulerRunner(local_fn=self.local_now,
                                         offset_fn=lambda: self.offset_us,
                                         ready_fn=self.sync_ready,
                                         on_outcome=self.on_outcome,
                                         remember=65535)
        self.t0 = now_us()
        os.makedirs(a.outdir, exist_ok=True)
        self.plog = PacketLog(os.path.join(a.outdir, f"packets_{a.name}.csv"), a.name)
        self.sync_csv = open(os.path.join(a.outdir, f"{a.name}_sync.csv"), "w", newline="")
        self.sync_w = csv.writer(self.sync_csv)
        self.sync_w.writerow(["ts_local_us", "seq", "t1_us", "t2_us", "t3_us", "t4_us",
                              "rtt_us", "raw_offset_us", "filtered_offset_us",
                              "window_n", "rtt_jitter_us"])
        self.exec_csv = open(os.path.join(a.outdir, f"{a.name}_exec.csv"), "w", newline="")
        self.exec_w = csv.writer(self.exec_csv)
        self.exec_w.writerow(EXEC_CSV_COLUMNS)

    # ---- clocks -------------------------------------------------------------
    def local_now(self) -> int:
        """This node's clock (optionally skewed for testing)."""
        return now_us() + self.skew_us

    def log(self, msg: str):
        print(f"[{self.a.name:>6} +{(now_us() - self.t0) / 1e6:8.3f}s] {msg}", flush=True)

    def send(self, mtype: MsgType, body: tuple, flags: int = 0) -> Tuple[int, int]:
        """Returns (seq, send_time_us) — the exact T1 stamped into the header."""
        with self.cv:
            self.seq = (self.seq + 1) & 0xFFFF
            if self.skew_us:
                flags |= Flag.SIM_SKEW
            pkt = Packet(mtype, node_id=self.node_id or 0, seq=self.seq,
                         send_time_us=self.local_now(), flags=flags, body=body)
            raw = pkt.encode()
            self.sock.sendto(raw, self.server)
            self.plog.log("TX", self.server, pkt, raw)
            return self.seq, pkt.send_time_us

    # ---- INIT: registration ---------------------------------------------------
    def sync_timeout(self) -> float:
        return max(3.0, 5 * self.sync_interval_ms / 1000.0)

    def sync_ready(self) -> bool:
        return (self.epoch is not None and self.filter.n() >= self.min_sync_samples
                and time.monotonic() - self.last_sync_mono <= self.sync_timeout())

    def invalidate_session(self):
        """Suspend syncing/execution until a matched WELCOME restores registration."""
        with self.cv:
            self.epoch = None
            self.node_id = None
            self.pending.clear()
            self.scheduler.set_session(None)
            self.filter = RWOFilter(window=self.a.window)
            self.offset_us = 0
            self.last_rtt_us = 0
            self.last_sync_mono = 0.0
            self.cv.notify_all()

    def register(self) -> bool:
        for attempt in range(self.a.hello_retries):
            _, hello_t1 = self.send(MsgType.HELLO, (self.sync_interval_ms,),
                                    flags=Flag.RETRANSMIT if attempt else 0)
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline:
                try:
                    raw, addr = self.sock.recvfrom(2048)
                except socket.timeout:
                    continue
                try:
                    pkt = Packet.decode(raw)
                except ValueError as e:
                    self.plog.log("DROP", addr, None, raw, note=str(e))
                    continue
                if addr != self.server or pkt.node_id != 0:
                    self.plog.log("DROP", addr, pkt, raw, note="unexpected_server")
                    continue
                self.plog.log("RX", addr, pkt, raw)
                if pkt.msg_type == MsgType.WELCOME and pkt.body[4] == hello_t1:
                    with self.cv:
                        node_id, interval, lead_min, epoch, _ = pkt.body
                        self.node_id, self.sync_interval_ms = node_id, interval
                        self.lead_min_ms, self.epoch = lead_min, epoch
                        self.last_sync_mono = time.monotonic()
                        self.scheduler.set_session(epoch)
                        self.cv.notify_all()
                    self.log(f"WELCOME: node_id={self.node_id}, sync every "
                             f"{self.sync_interval_ms} ms, simulated skew={self.skew_us / 1000:+.1f} ms")
                    return True
            self.log(f"no WELCOME, retrying HELLO ({attempt + 1}/{self.a.hello_retries})")
        return False

    # ---- clock synchronisation -------------------------------------------------
    def sync_loop(self):
        while self.running:
            with self.cv:
                if self.epoch is None:
                    self.cv.wait(0.1)
                    continue
                flags = Flag.SYNC_READY if self.sync_ready() else 0
                # Register the outstanding request under the same lock as its response.
                seq, t1 = self.send(MsgType.SYNC_REQ, (self.epoch,), flags=flags)
                self.pending[seq] = t1
                if len(self.pending) > 16:
                    del self.pending[next(iter(self.pending))]
                interval = self.sync_interval_ms / 1000.0
                self.cv.wait_for(lambda: not self.running or self.epoch is None,
                                 timeout=interval)

    def on_sync_resp(self, pkt: Packet):
        with self.cv:
            t4 = self.local_now()
            t1_echo, t2, epoch = pkt.body
            if self.epoch is None or epoch != self.epoch:
                self.plog.log("DROP", self.server, pkt, b"", note="epoch_mismatch")
                return
            t3 = pkt.send_time_us
            # match the echo to a probe we sent (protects against replays/garbage)
            match = [s for s, t1 in self.pending.items() if t1 == t1_echo]
            if not match:
                self.plog.log("DROP", self.server, pkt, b"", note="unmatched_sync_resp")
                return
            del self.pending[match[0]]
            rtt = (t4 - t1_echo) - (t3 - t2)
            if rtt < 0 or t3 < t2:
                self.plog.log("DROP", self.server, pkt, b"", note="invalid_sync_sample")
                return
            self.last_sync_mono = time.monotonic()
            raw_offset = ((t2 - t1_echo) + (t3 - t4)) // 2      # server - local
            self.offset_us = self.filter.add(rtt, raw_offset)
            self.last_rtt_us = rtt
            self.sync_w.writerow([t4, pkt.seq, t1_echo, t2, t3, t4, rtt, raw_offset,
                                  self.offset_us, self.filter.n(), self.filter.rtt_jitter_us()])
            self.sync_csv.flush()
            if self.a.verbose:
                self.log(f"sync: rtt={rtt / 1000:.3f} ms raw_offset={raw_offset / 1000:+.3f} ms "
                         f"filtered={self.offset_us / 1000:+.3f} ms")

    # ---- DATA: EXECUTE_AT handling ---------------------------------------------
    def on_execute_at(self, pkt: Packet):
        cmd_id, action, target_server, lead_ms, epoch = pkt.body
        if self.epoch is None or epoch != self.epoch:
            self.plog.log("DROP", self.server, pkt, b"", note="epoch_mismatch")
            if self.epoch is not None:
                # The scheduler records the rejected command with its normal CSV schema.
                self.scheduler.submit(Command(cmd_id, action, target_server, lead_ms, epoch,
                                              rtt_us=max(self.last_rtt_us, 0)))
            return
        if lead_ms < self.lead_min_ms:
            self.plog.log("DROP", self.server, pkt, b"", note="lead_below_minimum")
            return
        if not self.sync_ready():
            self.plog.log("DROP", self.server, pkt, b"", note="sync_not_ready")
        cmd = Command(cmd_id=cmd_id, action=action, target_server_us=target_server,
                      lead_ms=lead_ms, session=epoch, rtt_us=max(self.last_rtt_us, 0))
        rec = self.scheduler.submit(cmd)
        if rec.status is Outcome.QUEUED:
            self.log(f"cmd {cmd_id}: buffered {_action_name(action)}, fires in "
                     f"{cmd.margin_us / 1000:.1f} ms (offset {cmd.offset_sched_us / 1000:+.3f} ms)")

    def on_outcome(self, rec: Record):
        """Single sink for every terminal outcome (receive + executor threads)."""
        c = rec.cmd
        if rec.status is Outcome.EXECUTED:
            self.log(f"cmd {c.cmd_id}: *** {_action_name(c.action)} EXECUTED *** "
                     f"(local {rec.local_exec_us}, server-time err "
                     f"{rec.target_error_us / 1000:+.3f} ms, overshoot "
                     f"{rec.overshoot_us / 1000:.3f} ms)")
        elif rec.status is Outcome.LATE_DROPPED:
            self.log(f"cmd {c.cmd_id}: DEADLINE MISS, arrived {-c.margin_us / 1000:.3f} ms "
                     f"late -> dropped")
        else:
            self.log(f"cmd {c.cmd_id}: {rec.status.value} {rec.note}".rstrip())
        with self.csv_lock:
            if not self.exec_csv.closed:
                self.exec_w.writerow(rec.csv_row(_action_name))
                self.exec_csv.flush()
        status = _CONFIRM_STATUS.get(rec.status)
        if status is None:
            return     # no wire code for this outcome (yet); it is in the CSV only
        if rec.status is Outcome.EXECUTED:
            local_t, corr_t = rec.local_exec_us, rec.corrected_exec_us
        elif rec.status is Outcome.LATE_DROPPED:
            local_t, corr_t = c.arrival_local_us, c.arrival_local_us + c.offset_sched_us
        else:
            local_t = corr_t = 0
        with self.cv:
            if c.session != self.epoch:
                return
            try:
                self.send(MsgType.ACTION_CONFIRM,
                          (c.cmd_id, int(status), local_t, corr_t, c.offset_sched_us,
                           min(max(c.rtt_us, 0), 0xFFFFFFFF),
                           min(self.filter.rtt_jitter_us(), 65535), c.session))
            except OSError:
                pass   # socket already closed during shutdown

    # ---- main loop ---------------------------------------------------------------
    def run(self) -> int:
        self.log(f"KAIROS/1 client '{self.a.name}' -> {self.server}")
        sync_t = None
        try:
            if not self.register():
                self.log("ERROR: registration failed")
                return 2
            sync_t = threading.Thread(target=self.sync_loop, name="kairos-sync", daemon=True)
            sync_t.start()
            self.scheduler.start()
            end = time.monotonic() + self.a.duration_s
            while self.running and time.monotonic() < end:
                if time.monotonic() - self.last_sync_mono > self.sync_timeout():
                    self.log("synchronization expired; re-registering")
                    self.invalidate_session()
                    if not self.register():
                        self.log("ERROR: re-registration failed")
                        return 2
                    continue
                try:
                    raw, addr = self.sock.recvfrom(2048)
                except socket.timeout:
                    continue
                try:
                    pkt = Packet.decode(raw)
                except ValueError as e:
                    self.plog.log("DROP", addr, None, raw, note=f"decode_error={e}")
                    continue
                if addr != self.server or pkt.node_id != 0:
                    self.plog.log("DROP", addr, pkt, raw, note="unexpected_server")
                    continue
                self.plog.log("RX", addr, pkt, raw)
                if pkt.msg_type == MsgType.SYNC_RESP:
                    self.on_sync_resp(pkt)
                elif pkt.msg_type == MsgType.EXECUTE_AT:
                    self.on_execute_at(pkt)
                elif pkt.msg_type == MsgType.BYE:
                    if pkt.body[1] != self.epoch:
                        self.plog.log("DROP", addr, pkt, raw, note="epoch_mismatch")
                        continue
                    self.log("BYE from server, shutting down")
                    break
                elif pkt.msg_type == MsgType.WELCOME:
                    pass   # duplicate WELCOME (our HELLO was retransmitted)
        finally:
            self.shutdown(sync_t)
        return 0

    def shutdown(self, sync_thread: Optional[threading.Thread] = None):
        """Stop threads first, then report leftovers, then close files/socket."""
        with self.cv:
            self.running = False
            self.cv.notify_all()
        cancelled = self.scheduler.stop()
        if cancelled:
            self.log(f"shutdown: {len(cancelled)} queued command(s) cancelled")
        if sync_thread is not None:
            sync_thread.join()
        try:
            if self.epoch is not None:
                self.send(MsgType.BYE, (0, self.epoch))
        except OSError:
            pass
        with self.csv_lock:
            self.sync_csv.close(); self.exec_csv.close()
        self.plog.close()
        self.sock.close()


def main(argv=None):
    p = argparse.ArgumentParser(description="KAIROS/1 executor (CDDAP client)")
    p.add_argument("--server", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5600)
    p.add_argument("--local-port", type=int, default=0)
    p.add_argument("--name", default="client")
    p.add_argument("--sync-interval-ms", type=int, default=100)
    p.add_argument("--window", type=int, default=8, help="RWO filter window size")
    p.add_argument("--clock-skew-ms", type=float, default=0.0,
                   help="simulated local clock offset (testing only)")
    p.add_argument("--min-sync-samples", type=int, default=None,
                   help="sync samples required (default: full filter window)")
    p.add_argument("--hello-retries", type=int, default=20)
    p.add_argument("--duration-s", type=float, default=120.0, help="safety stop")
    p.add_argument("--outdir", default="results/latest")
    p.add_argument("--verbose", action="store_true")
    a = p.parse_args(argv)
    if not 1 <= a.sync_interval_ms <= 65535 or a.window < 1 or a.hello_retries < 1:
        p.error("invalid synchronization interval, window or registration retries")
    if a.min_sync_samples is not None and not 1 <= a.min_sync_samples <= a.window:
        p.error("min-sync-samples must be within the filter window")
    try:
        return Client(a).run()
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
