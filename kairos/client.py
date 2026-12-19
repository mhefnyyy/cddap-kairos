"""
KAIROS/1 Client — Executor node (CDDAP "distributed client").

Responsibilities (Project 3, §1.1):
  * Registration      : HELLO -> WELCOME (INIT exchange).
  * Clock sync        : periodic SYNC_REQ/SYNC_RESP; RTT + offset via the
                        four-timestamp method, smoothed by the RTT-Weighted
                        rolling Offset filter (RWO, original mechanism #1).
                        All sync state lives in kairos/clock_sync.py
                        (probe table, validation, readiness, session reset).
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
import struct
import sys
import threading
import time
from typing import Callable, Optional, Tuple

from .clock_sync import ClockSync, RWOFilter, SyncConfig  # RWOFilter re-exported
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
        self.cv = threading.Condition()
        self.running = True
        self.csv_lock = threading.Lock()
        self.min_sync_samples = getattr(a, "min_sync_samples", None) or a.window
        # Member 2: clock synchronization (estimate, validation, readiness)
        self.sync = ClockSync(
            SyncConfig(window=a.window,
                       min_samples=max(1, min(self.min_sync_samples, a.window)),
                       max_sample_age_us=int(getattr(a, "sync_max_age_ms", 1000.0) * 1000)),
            clock=self.local_now)
        self.scheduler = SchedulerRunner(local_fn=self.local_now,
                                         offset_fn=self.sync.offset_us,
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
                              "window_n", "rtt_jitter_us", "sync_state", "session",
                              "sim_skew_us"])
        self.exec_csv = open(os.path.join(a.outdir, f"{a.name}_exec.csv"), "w", newline="")
        self.exec_w = csv.writer(self.exec_csv)
        self.exec_w.writerow(EXEC_CSV_COLUMNS)

    # ---- sync state (read-only views of clock_sync.ClockSync) -------------------
    @property
    def offset_us(self) -> int:
        """Filtered offset estimate: server_clock - local_clock."""
        return self.sync.offset_us()

    @property
    def last_rtt_us(self) -> int:
        return self.sync.last_rtt_us()

    @property
    def filter(self) -> RWOFilter:
        """The RWO filter (tests and diagnostics only)."""
        return self.sync.filter

    # ---- clocks -------------------------------------------------------------
    def local_now(self) -> int:
        """This node's clock (optionally skewed for testing)."""
        return now_us() + self.skew_us

    def log(self, msg: str):
        print(f"[{self.a.name:>6} +{(now_us() - self.t0) / 1e6:8.3f}s] {msg}", flush=True)

    def send(self, mtype: MsgType, body: tuple, flags: int = 0,
             before_send: Optional[Callable[[int, int], None]] = None) -> Tuple[int, int]:
        """Returns (seq, send_time_us) — the exact T1 stamped into the header.
        `before_send(seq, t1)` runs after encoding but before sendto(), so a
        sync probe is on record before its reply can possibly arrive."""
        with self.cv:
            self.seq = (self.seq + 1) & 0xFFFF
            if self.skew_us:
                flags |= Flag.SIM_SKEW
            pkt = Packet(mtype, node_id=self.node_id or 0, seq=self.seq,
                         send_time_us=self.local_now(), flags=flags, body=body)
            raw = pkt.encode()
            if before_send is not None:
                before_send(pkt.seq, pkt.send_time_us)
            self.sock.sendto(raw, self.server)
            self.plog.log("TX", self.server, pkt, raw)
            return self.seq, pkt.send_time_us

    # ---- INIT: registration ---------------------------------------------------
    def sync_timeout(self) -> float:
        return max(3.0, 5 * self.sync_interval_ms / 1000.0)

    def sync_ready(self) -> bool:
        """Registered in a session, clock_sync READY (enough valid samples and the
        newest younger than --sync-max-age-ms), and a reply within sync_timeout()."""
        return (self.epoch is not None and self.sync.is_ready()
                and time.monotonic() - self.last_sync_mono <= self.sync_timeout())

    def invalidate_session(self):
        """Suspend syncing/execution until a matched WELCOME restores registration."""
        with self.cv:
            self.epoch = None
            self.node_id = None
            self.scheduler.set_session(None)
            self.sync.reset()             # samples, estimate and outstanding probes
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
                        self.sync.set_session(epoch)   # new epoch -> fresh sync state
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
                # The probe is recorded before sendto() (clock_sync probe table).
                try:
                    self.send(MsgType.SYNC_REQ, (self.epoch,), flags=flags,
                              before_send=self.sync.register_probe)
                except (OSError, ValueError) as e:   # socket/log closed during shutdown
                    if not self.running:
                        return
                    self.log(f"SYNC_REQ not sent: {e}")
                interval = self.sync_interval_ms / 1000.0
                self.cv.wait_for(lambda: not self.running or self.epoch is None,
                                 timeout=interval)

    def on_sync_resp(self, pkt: Packet, t4: Optional[int] = None):
        """t4 = local clock when the datagram was read (run() passes it, so
        decoding, logging and lock waits are not counted as network delay)."""
        if t4 is None:
            t4 = self.local_now()
        with self.cv:
            t1_echo, t2, epoch = pkt.body
            if self.epoch is None or epoch != self.epoch:
                self.plog.log("DROP", self.server, pkt, b"", note="epoch_mismatch")
                return
            t3 = pkt.send_time_us
            res = self.sync.on_response(t1_echo, t2, t3, t4)
            if not res.accepted:
                # unmatched / expired / negative_rtt / server_order / rtt_too_large
                self.plog.log("DROP", self.server, pkt, b"", note=f"sync_{res.reason}")
                if self.a.verbose:
                    self.log(f"sync reply rejected: {res.reason}")
                return
            self.last_sync_mono = time.monotonic()
        with self.csv_lock:
            if not self.sync_csv.closed:
                self.sync_w.writerow([t4, pkt.seq, t1_echo, t2, t3, t4, res.rtt_us,
                                      res.raw_offset_us, res.filtered_offset_us,
                                      res.n_samples, res.rtt_jitter_us, res.state,
                                      "" if res.session is None else res.session,
                                      self.skew_us])
                self.sync_csv.flush()
        if self.a.verbose:
            self.log(f"sync: rtt={res.rtt_us / 1000:.3f} ms raw_offset={res.raw_offset_us / 1000:+.3f} ms "
                     f"filtered={res.filtered_offset_us / 1000:+.3f} ms [{res.state}]")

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
        # rtt is uint32 and jitter uint16 on the wire: saturate, never crash
        rtt = min(max(c.rtt_us, 0), 0xFFFFFFFF)
        jitter = min(max(self.sync.rtt_jitter_us(), 0), 0xFFFF)
        with self.cv:
            if c.session != self.epoch:
                return
            try:
                self.send(MsgType.ACTION_CONFIRM,
                          (c.cmd_id, int(status), local_t, corr_t, c.offset_sched_us,
                           rtt, jitter, c.session))
            except OSError:
                pass   # socket already closed during shutdown
            except (struct.error, ValueError) as e:
                self.log(f"cmd {c.cmd_id}: ACTION_CONFIRM not sent, encode error: {e}")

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
                t_rx = self.local_now()   # T4 for a SYNC_RESP: stamped before decode/logging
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
                    self.on_sync_resp(pkt, t4=t_rx)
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
    p.add_argument("--sync-max-age-ms", type=float, default=1000.0,
                   help="clock counts as STALE (not ready) without a valid sample this long")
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
