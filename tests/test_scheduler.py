"""
Scheduler tests (Phase 2, Member 3).

* DeadlineSchedulerTests  deterministic, fake clock (no sleeping, no threads)
* SchedulerRunnerTests    real clock + executor thread (timing behaviour)
* ClientSchedulerTests    Client.on_execute_at -> scheduler -> ACTION_CONFIRM

Run:  python -m unittest -v tests.test_scheduler
"""
import argparse
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kairos.protocol import ActionCommand, ConfirmStatus, MsgType, Packet, now_us
from kairos.scheduler import (Command, DeadlineScheduler, Outcome, Record,
                              SchedulerRunner, mono_us)

MS = 1000


def cmd(cmd_id, target_server_us, session=1, lead_ms=500):
    return Command(cmd_id=cmd_id, action=int(ActionCommand.BREACH),
                   target_server_us=target_server_us, lead_ms=lead_ms, session=session)


class FakeClock:
    """Local wall clock and monotonic clock that only move when told to."""

    def __init__(self, local_us=10_000_000, mono=500_000):
        self.local, self.mono = local_us, mono

    def advance(self, us):
        self.local += us
        self.mono += us


class DeadlineSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.s = DeadlineScheduler()
        self.clk = FakeClock()

    def admit(self, c, offset=0, ready=True):
        return self.s.admit(c, self.clk.local, self.clk.mono, offset, ready)

    # -- deadline conversion ----------------------------------------------------
    def test_roadmap_example_conversion(self):
        # server deadline 5000 ms, offset -100 ms -> local deadline 5100 ms
        self.clk.local = 4000 * MS
        r = self.admit(cmd(1, 5000 * MS), offset=-100 * MS)
        self.assertEqual(r.status, Outcome.QUEUED)
        self.assertEqual(r.cmd.target_local_us, 5100 * MS)
        self.assertEqual(r.cmd.margin_us, 1100 * MS)

    def test_fires_exactly_when_due(self):
        self.admit(cmd(1, self.clk.local + 500 * MS))
        self.clk.advance(500 * MS - 1)
        self.assertEqual(self.s.pop_due(self.clk.mono), [])
        self.clk.advance(1)
        self.assertEqual([c.cmd_id for c in self.s.pop_due(self.clk.mono)], [1])

    # -- late arrivals ----------------------------------------------------------
    def test_late_arrival_is_dropped_not_queued(self):
        r = self.admit(cmd(1, self.clk.local - 20 * MS))
        self.assertEqual(r.status, Outcome.LATE_DROPPED)
        self.assertEqual(len(self.s), 0)
        self.assertIn("late by 20.000 ms", r.note)

    def test_deadline_equal_to_arrival_is_late(self):
        r = self.admit(cmd(1, self.clk.local))
        self.assertEqual(r.status, Outcome.LATE_DROPPED)

    def test_offset_can_make_a_command_late(self):
        # 50 ms ahead in server time, but this client is 80 ms ahead of the
        # server (offset -80 ms): local deadline is already 30 ms in the past
        r = self.admit(cmd(1, self.clk.local + 50 * MS), offset=+80 * MS)
        self.assertEqual(r.status, Outcome.LATE_DROPPED)

    # -- duplicates and command identity ------------------------------------------
    def test_duplicate_never_queued_twice(self):
        self.assertEqual(self.admit(cmd(7, self.clk.local + 100 * MS)).status, Outcome.QUEUED)
        self.assertEqual(self.admit(cmd(7, self.clk.local + 100 * MS)).status, Outcome.DUPLICATE)
        self.assertEqual(len(self.s), 1)

    def test_duplicate_of_late_dropped_command(self):
        self.admit(cmd(7, self.clk.local - 1))
        self.assertEqual(self.admit(cmd(7, self.clk.local + 100 * MS)).status, Outcome.DUPLICATE)

    def test_same_cmd_id_in_new_session_is_a_new_command(self):
        self.admit(cmd(7, self.clk.local + 100 * MS, session=1))
        self.assertEqual(self.admit(cmd(7, self.clk.local + 100 * MS, session=2)).status,
                         Outcome.QUEUED)

    def test_duplicate_memory_is_bounded(self):
        s = DeadlineScheduler(remember=3)
        for i in range(5):
            s.admit(cmd(i, self.clk.local - 1), self.clk.local, self.clk.mono, 0)
        self.assertEqual(len(s._seen), 3)

    # -- readiness / session --------------------------------------------------------
    def test_not_ready_rejected_and_not_remembered(self):
        c = cmd(1, self.clk.local + 100 * MS)
        self.assertEqual(self.admit(c, ready=False).status, Outcome.REJECTED_NOT_READY)
        self.assertEqual(len(self.s), 0)
        # a later copy, once synchronised, is accepted (not a DUPLICATE)
        self.assertEqual(self.admit(cmd(1, self.clk.local + 100 * MS)).status, Outcome.QUEUED)

    def test_stale_session_rejected(self):
        self.s.set_session(5)
        self.assertEqual(self.admit(cmd(1, self.clk.local + 100 * MS, session=4)).status,
                         Outcome.REJECTED_SESSION)
        self.assertEqual(self.admit(cmd(1, self.clk.local + 100 * MS, session=5)).status,
                         Outcome.QUEUED)

    def test_session_change_cancels_old_queue(self):
        self.s.set_session(1)
        self.admit(cmd(1, self.clk.local + 100 * MS, session=1))
        self.admit(cmd(2, self.clk.local + 200 * MS, session=1))
        cancelled = self.s.set_session(2)
        self.assertEqual(sorted(r.cmd.cmd_id for r in cancelled), [1, 2])
        self.assertTrue(all(r.status is Outcome.CANCELLED for r in cancelled))
        self.assertEqual(len(self.s), 0)

    # -- ordering ---------------------------------------------------------------
    def test_out_of_order_arrivals_fire_in_deadline_order(self):
        base = self.clk.local
        self.admit(cmd(1, base + 300 * MS))
        self.admit(cmd(2, base + 100 * MS))     # arrives later, due earlier
        self.admit(cmd(3, base + 200 * MS))
        self.clk.advance(400 * MS)
        self.assertEqual([c.cmd_id for c in self.s.pop_due(self.clk.mono)], [2, 3, 1])

    def test_equal_deadlines_are_all_kept(self):
        t = self.clk.local + 100 * MS
        for i in range(4):
            self.admit(cmd(i, t))
        self.assertEqual(self.s.pop_next().cmd_id, 0)
        self.assertEqual(len(self.s), 3)
        self.clk.advance(100 * MS)
        self.assertEqual(len(self.s.pop_due(self.clk.mono)), 3)

    # -- offset snapshot policy / clocks -------------------------------------------
    def test_reporting_uses_scheduling_offset(self):
        r = self.admit(cmd(1, self.clk.local + 500 * MS), offset=-100 * MS)
        c = r.cmd
        self.clk.advance(600 * MS)                 # exactly the local deadline
        rec = Record(c, Outcome.EXECUTED, local_exec_us=self.clk.local,
                     offset_exec_us=-97 * MS)      # estimate drifted meanwhile
        self.assertEqual(rec.corrected_exec_us, c.target_server_us)
        self.assertEqual(rec.target_error_us, 0)
        self.assertEqual(rec.overshoot_us, 0)
        row = dict(zip(__import__("kairos.scheduler").scheduler.EXEC_CSV_COLUMNS,
                       rec.csv_row()))
        self.assertEqual(row["offset_sched_us"], -100 * MS)
        self.assertEqual(row["offset_exec_us"], -97 * MS)

    def test_wall_clock_step_after_admission_does_not_move_firing(self):
        self.admit(cmd(1, self.clk.local + 500 * MS))
        self.clk.local += 10_000 * MS              # NTP step: wall clock jumps 10 s
        self.assertEqual(self.s.pop_due(self.clk.mono), [])
        self.clk.mono += 500 * MS
        self.assertEqual(len(self.s.pop_due(self.clk.mono)), 1)

    def test_drain_cancels_everything(self):
        self.admit(cmd(1, self.clk.local + 100 * MS))
        self.admit(cmd(2, self.clk.local + 50 * MS))
        out = self.s.drain()
        self.assertEqual([r.cmd.cmd_id for r in out], [2, 1])
        self.assertTrue(all(r.status is Outcome.CANCELLED for r in out))
        self.assertEqual(len(self.s), 0)


class SchedulerRunnerTests(unittest.TestCase):
    """Real clock.  Tolerances are loose so a busy CI box does not flake."""
    TOL_US = 10 * MS

    def setUp(self):
        self.out, self.lock = [], threading.Lock()
        self.offset = -40 * MS        # pretend we are 40 ms ahead of the server

        def sink(rec):
            with self.lock:
                self.out.append(rec)
        self.r = SchedulerRunner(local_fn=now_us, offset_fn=lambda: self.offset,
                                 on_outcome=sink)
        self.r.start()

    def tearDown(self):
        self.r.stop()

    def by_status(self, st):
        with self.lock:
            return [x for x in self.out if x.status is st]

    def test_commands_fire_on_time_in_order(self):
        server_now = now_us() + self.offset
        for i, lead in enumerate([150, 60, 100]):
            self.r.submit(cmd(i, server_now + lead * MS))
        time.sleep(0.3)
        ex = self.by_status(Outcome.EXECUTED)
        self.assertEqual([x.cmd.cmd_id for x in ex], [1, 2, 0])
        for x in ex:
            self.assertGreaterEqual(x.overshoot_us, 0)
            self.assertLess(abs(x.target_error_us), self.TOL_US)

    def test_earlier_command_interrupts_long_sleep(self):
        server_now = now_us() + self.offset
        self.r.submit(cmd(1, server_now + 2000 * MS))
        time.sleep(0.05)              # executor is now in a long wait
        self.r.submit(cmd(2, server_now + 120 * MS))
        time.sleep(0.2)
        ex = self.by_status(Outcome.EXECUTED)
        self.assertEqual([x.cmd.cmd_id for x in ex], [2])
        self.assertLess(abs(ex[0].target_error_us), self.TOL_US)

    def test_rejections_reported_immediately(self):
        server_now = now_us() + self.offset
        self.r.submit(cmd(1, server_now - 5 * MS))
        self.r.submit(cmd(2, server_now + 50 * MS))
        self.r.submit(cmd(2, server_now + 50 * MS))
        self.assertEqual(len(self.by_status(Outcome.LATE_DROPPED)), 1)
        self.assertEqual(len(self.by_status(Outcome.DUPLICATE)), 1)
        time.sleep(0.15)
        self.assertEqual(len(self.by_status(Outcome.EXECUTED)), 1)

    def test_session_reset_cancels_command_already_spinning(self):
        self.r.set_session(1)
        self.r.spin_margin_us = 500 * MS
        self.r.submit(cmd(99, now_us() + self.offset + 300 * MS))
        deadline = time.monotonic() + 0.2
        while self.r.pending() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertEqual(self.r.pending(), 0)
        self.r.set_session(None)
        self.r.set_session(1)  # reconnect to same epoch must not revive the command
        time.sleep(0.35)
        self.assertEqual(len(self.by_status(Outcome.EXECUTED)), 0)
        self.assertEqual(len(self.by_status(Outcome.CANCELLED)), 1)

    def test_readiness_expiry_before_firing(self):
        self.r.submit(cmd(99, now_us() + self.offset + 100 * MS))
        self.r.ready_fn = lambda: False
        time.sleep(0.18)
        self.assertEqual(len(self.by_status(Outcome.EXECUTED)), 0)
        self.assertEqual(len(self.by_status(Outcome.REJECTED_NOT_READY)), 1)

    def test_shutdown_with_queued_work(self):
        server_now = now_us() + self.offset
        for i in range(3):
            self.r.submit(cmd(i, server_now + (5000 + i) * MS))
        t0 = time.monotonic()
        leftovers = self.r.stop()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertFalse(self.r._thread.is_alive())
        self.assertEqual(len(leftovers), 3)
        self.assertEqual(len(self.by_status(Outcome.CANCELLED)), 3)
        self.assertEqual(len(self.by_status(Outcome.EXECUTED)), 0)


class ClientSchedulerTests(unittest.TestCase):
    def make_client(self):
        from kairos.client import Client
        a = argparse.Namespace(server="127.0.0.1", port=1, local_port=0, name="t",
                               sync_interval_ms=100, window=8, clock_skew_ms=0.0,
                               hello_retries=1, duration_s=1, outdir=tempfile.mkdtemp(),
                               verbose=False, min_sync_samples=2)
        c = Client(a)
        c.node_id = 1
        c.epoch = 1
        c.scheduler.set_session(1)
        c.last_sync_mono = time.monotonic()
        c.sent = []
        c.send = lambda mtype, body, flags=0: (c.sent.append((mtype, body)) or (1, 0))
        return c

    def execute_at(self, c, cmd_id, target, epoch=1):
        c.on_execute_at(Packet(MsgType.EXECUTE_AT, 0, cmd_id, now_us(),
                               body=(cmd_id, int(ActionCommand.BREACH), target, 500, epoch)))

    def test_not_ready_until_enough_sync_samples(self):
        c = self.make_client()
        self.execute_at(c, 1, now_us() + 100 * MS)
        self.assertEqual(c.sent, [])                  # no confirm, not executed
        c.filter.add(400, 0); c.filter.add(400, 0)
        c.scheduler.start()
        self.execute_at(c, 1, now_us() + 50 * MS)
        time.sleep(0.15)
        c.shutdown()
        confirms = [b for t, b in c.sent if t == MsgType.ACTION_CONFIRM]
        self.assertEqual(len(confirms), 1)
        self.assertEqual(confirms[0][1], int(ConfirmStatus.EXECUTED))
        with open(os.path.join(c.a.outdir, "t_exec.csv")) as f:
            rows = f.read().splitlines()
        self.assertEqual(len(rows), 3)                 # header + rejection + execution
        self.assertIn("REJECTED_NOT_READY", rows[1])
        self.assertIn("EXECUTED", rows[2])


if __name__ == "__main__":
    unittest.main()
