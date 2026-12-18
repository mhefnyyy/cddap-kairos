#!/usr/bin/env python3
"""
Controlled late-arrival test (Phase 2, Member 3).

Packet loss alone rarely produces late arrivals, so this test manufactures
them.  A scripted in-process server registers ONE real client process, answers
its SYNC_REQs, waits for readiness and then sends a fixed command mix:

  * ON_TIME   deadline = now + lead            -> must be EXECUTED
  * LATE      deadline already in the past     -> must be LATE_DROPPED
  * DUPLICATE an ON_TIME command sent again    -> must be DUPLICATE, executed once
  * STALE     ON_TIME deadline, another epoch  -> must NOT execute (session
              check; only enforced once Member 1's session id is integrated,
              so it is reported but not failed by default)

The client's <name>_exec.csv and the ACTION_CONFIRMs it sends are checked
against those expectations.  Works on localhost, no netem or root needed.

    python scripts/late_arrival_test.py --on-time 10 --late 10 --dup 5
Exit code 0 = PASS.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kairos.protocol import (ActionCommand, ConfirmStatus, MsgType, Packet,  # noqa: E402
                             now_us)


class ScriptedServer:
    def __init__(self, port: int):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.sock.settimeout(0.01)
        self.port = self.sock.getsockname()[1]
        self.client = None
        self.seq = 0
        self.syncs = 0
        self.confirms = []          # (cmd_id, status)

    def send(self, mtype, body):
        self.seq = (self.seq + 1) & 0xFFFF
        self.sock.sendto(Packet(mtype, 0, self.seq, now_us(), body=body).encode(), self.client)

    def pump(self, seconds: float):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                raw, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            t2 = now_us()
            try:
                pkt = Packet.decode(raw)
            except ValueError:
                continue
            if pkt.msg_type == MsgType.HELLO:
                self.client = addr
                self.send(MsgType.WELCOME, (1, 50, 300))
            elif pkt.msg_type == MsgType.SYNC_REQ:
                self.syncs += 1
                self.send(MsgType.SYNC_RESP, (pkt.send_time_us, t2))
            elif pkt.msg_type == MsgType.ACTION_CONFIRM:
                self.confirms.append((pkt.body[0], pkt.body[1]))

    def execute_at(self, cmd_id, target_us, lead_ms=500, epoch=1):
        self.send(MsgType.EXECUTE_AT, (cmd_id, int(ActionCommand.BREACH), target_us, lead_ms, epoch))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    p.add_argument("--on-time", type=int, default=10)
    p.add_argument("--late", type=int, default=10)
    p.add_argument("--dup", type=int, default=5)
    p.add_argument("--stale", type=int, default=3)
    p.add_argument("--late-by-ms", type=float, default=20.0, help="how far in the past")
    p.add_argument("--lead-ms", type=int, default=300)
    p.add_argument("--clock-skew-ms", type=float, default=75.0)
    p.add_argument("--jitter-delay-ms", type=float, default=0.0,
                   help="route through scripts/jitter_proxy.py with this mean delay "
                        "(netem fallback; 0 = direct)")
    p.add_argument("--jitter-ms", type=float, default=20.0)
    p.add_argument("--strict-session", action="store_true",
                   help="fail if stale-session commands execute")
    p.add_argument("--outdir", default=os.path.join(
        ROOT, "results", time.strftime("late_arrival_%Y%m%d-%H%M%S")))
    a = p.parse_args(argv)
    os.makedirs(a.outdir, exist_ok=True)

    srv = ScriptedServer(0)
    client_port, proxy = srv.port, None
    if a.jitter_delay_ms > 0:
        import threading
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        from jitter_proxy import JitterProxy
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0)); client_port = probe.getsockname()[1]; probe.close()
        proxy = JitterProxy(client_port, ("127.0.0.1", srv.port), a.jitter_delay_ms,
                            a.jitter_ms, seed=1)
        threading.Thread(target=proxy.serve, daemon=True).start()
    cli = subprocess.Popen(
        [sys.executable, "-m", "kairos.client", "--server", "127.0.0.1", "--port", str(client_port),
         "--name", "c1", "--sync-interval-ms", "50", "--clock-skew-ms", str(a.clock_skew_ms),
         "--duration-s", "60", "--outdir", a.outdir],
        cwd=ROOT, stdout=open(os.path.join(a.outdir, "client.log"), "w"),
        stderr=subprocess.STDOUT)
    expect = {}
    try:
        srv.pump(1.5)                                   # register + sync warm-up
        if srv.client is None:
            print("FAIL: client never registered")
            return 1
        cid = 0
        for i in range(max(a.on_time, a.late)):
            if i < a.on_time:
                cid += 1
                srv.execute_at(cid, now_us() + a.lead_ms * 1000, a.lead_ms)
                expect[cid] = "EXECUTED"
                if i < a.dup:                           # immediate retransmission
                    srv.execute_at(cid, now_us() + a.lead_ms * 1000, a.lead_ms)
            if i < a.late:
                cid += 1
                srv.execute_at(cid, now_us() - int(a.late_by_ms * 1000), a.lead_ms)
                expect[cid] = "LATE_DROPPED"
            srv.pump(0.05)
        for _ in range(a.stale):
            cid += 1
            srv.execute_at(cid, now_us() + a.lead_ms * 1000, a.lead_ms, epoch=0)
            expect[cid] = "STALE"
        srv.pump(a.lead_ms / 1000 + 1.0)
        srv.send(MsgType.BYE, (0,))
        cli.wait(5)
    finally:
        if cli.poll() is None:
            cli.kill()
        if proxy is not None:
            proxy.stop()

    with open(os.path.join(a.outdir, "c1_exec.csv"), newline="") as f:
        rows = list(csv.DictReader(f))
    by_cmd = {}
    for r in rows:
        by_cmd.setdefault(int(r["cmd_id"]), []).append(r["status"])

    failures = []
    for c, want in expect.items():
        got = by_cmd.get(c, [])
        if want == "STALE":
            if "EXECUTED" in got and a.strict_session:
                failures.append(f"cmd {c}: stale-session command executed")
            continue
        final = [x for x in got if x != "DUPLICATE"]   # duplicate rows may come first
        if final != [want]:
            failures.append(f"cmd {c}: expected {want}, got {got}")
        if got.count("EXECUTED") > 1:
            failures.append(f"cmd {c}: executed {got.count('EXECUTED')} times")
    dup_rows = sum(s.count("DUPLICATE") for s in by_cmd.values())
    if dup_rows != a.dup:
        failures.append(f"expected {a.dup} DUPLICATE records, got {dup_rows}")
    conf = {}
    for c, st in srv.confirms:
        conf.setdefault(ConfirmStatus(st).name, 0)
        conf[ConfirmStatus(st).name] += 1
    late_confirms = conf.get("LATE_DROPPED", 0)
    if late_confirms != a.late:
        failures.append(f"server got {late_confirms} LATE_DROPPED confirms, expected {a.late}")
    errs = [abs(int(r["target_error_us"])) / 1000 for r in rows
            if r["status"] == "EXECUTED" and r.get("target_error_us")]
    stale_exec = sum("EXECUTED" in by_cmd.get(c, []) for c, w in expect.items() if w == "STALE")

    summary = {
        "on_time": a.on_time, "late": a.late, "dup": a.dup, "stale": a.stale,
        "late_by_ms": a.late_by_ms, "jitter_proxy": (
            f"{a.jitter_delay_ms}±{a.jitter_ms} ms" if a.jitter_delay_ms > 0 else None), "lead_ms": a.lead_ms, "clock_skew_ms": a.clock_skew_ms,
        "sync_samples_answered": srv.syncs, "exec_csv_status_counts":
            {s: sum(v.count(s) for v in by_cmd.values()) for s in
             sorted({x for v in by_cmd.values() for x in v})},
        "server_confirm_counts": conf,
        "stale_session_executed": stale_exec,
        "abs_target_error_ms": {"max": max(errs), "median": sorted(errs)[len(errs) // 2]}
        if errs else None,
        "failures": failures, "pass": not failures,
    }
    with open(os.path.join(a.outdir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=2))
    print(f"outputs in {a.outdir}")
    print("LATE-ARRIVAL TEST:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
