"""
Unit tests for kairos/clock_sync.py (Phase 2, Member 2).   Run:
    python -m unittest tests.test_sync -v

Every test drives ClockSync with a fake clock and hand-built timestamps, so the
results are exact and repeatable (no sockets, no sleeping).
"""
import argparse
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kairos.clock_sync import (NO_SAMPLES, R_EXPIRED, R_NEGATIVE_RTT, R_RTT_TOO_LARGE,
                               R_SERVER_ORDER, R_UNMATCHED, READY, STALE, WARMING_UP,
                               ClockSync, RWOFilter, SyncConfig, four_timestamp)
from kairos.protocol import MsgType, Packet

MS = 1000  # microseconds per millisecond
EPOCH = 7                                   # session id used by the client tests


class FakeClock:
    """The client's local clock, in microseconds, moved by hand."""

    def __init__(self, start_us=1_000_000_000):
        self.now = start_us

    def __call__(self):
        return self.now


def exchange(sync, clock, seq, true_offset_us, fwd_us, ret_us, proc_us=20):
    """Simulate one SYNC_REQ/SYNC_RESP round trip.

    true_offset_us = server_clock - client_clock.  The client sends at its local
    time T1; the server stamps T2/T3 on its own clock; the reply reaches the
    client at local time T4.  The fake clock is advanced to T4.
    """
    t1 = clock.now
    sync.register_probe(seq, t1)
    t2 = t1 + true_offset_us + fwd_us
    t3 = t2 + proc_us
    t4 = t3 - true_offset_us + ret_us
    clock.now = t4
    return sync.on_response(t1, t2, t3, t4)


def make(**cfg):
    clock = FakeClock()
    return ClockSync(SyncConfig(**cfg), clock=clock), clock


class MathTests(unittest.TestCase):
    def test_roadmap_example(self):
        # Roadmap p.3: T1=1100, T2=1050, T3=1060, T4=1210 ms -> RTT 100 ms, offset -100 ms
        rtt, off = four_timestamp(1100 * MS, 1050 * MS, 1060 * MS, 1210 * MS)
        self.assertEqual(rtt, 100 * MS)
        self.assertEqual(off, -100 * MS)

    def test_guide_example(self):
        # Client 100 ms behind the server, 50 ms each way, 1 ms server processing
        rtt, off = four_timestamp(1000 * MS, 1150 * MS, 1151 * MS, 1101 * MS)
        self.assertEqual(rtt, 100 * MS)
        self.assertEqual(off, 100 * MS)

    def test_corrected_time(self):
        # corrected_time = local_time + offset
        _, off = four_timestamp(1100 * MS, 1050 * MS, 1060 * MS, 1210 * MS)
        self.assertEqual(1210 * MS + off, 1110 * MS)


class EstimationTests(unittest.TestCase):
    def test_known_skew_no_delay(self):
        s, c = make()
        for i in range(8):
            r = exchange(s, c, i, true_offset_us=+146 * MS, fwd_us=200, ret_us=200)
            self.assertTrue(r.accepted)
            c.now += 100 * MS
        self.assertEqual(s.offset_us(), 146 * MS)

    def test_symmetric_delay_is_cancelled(self):
        # netem "delay 50ms" on loopback: 50 ms each way, RTT 100 ms
        s, c = make()
        for i in range(8):
            r = exchange(s, c, i, true_offset_us=-100 * MS, fwd_us=50 * MS, ret_us=50 * MS)
            c.now += 100 * MS
        self.assertEqual(r.rtt_us, 100 * MS)
        self.assertEqual(s.offset_us(), -100 * MS)

    def test_asymmetric_delay_bias_is_half_the_difference(self):
        # 80 ms there, 50 ms back: estimate is off by (80 - 50) / 2 = 15 ms.
        # No filter can see this from the four timestamps alone.
        s, c = make()
        for i in range(8):
            exchange(s, c, i, true_offset_us=-100 * MS, fwd_us=80 * MS, ret_us=50 * MS)
            c.now += 100 * MS
        self.assertEqual(s.offset_us(), -85 * MS)

    def test_jitter_outlier_does_not_move_estimate(self):
        s, c = make()
        for i in range(7):
            exchange(s, c, i, true_offset_us=0, fwd_us=400, ret_us=400)
            c.now += 100 * MS
        # one slow, very asymmetric sample: 200 ms there, 1 ms back (raw error ~ +99.5 ms)
        r = exchange(s, c, 99, true_offset_us=0, fwd_us=200 * MS, ret_us=1 * MS)
        self.assertTrue(r.accepted)
        self.assertGreater(r.raw_offset_us, 90 * MS)
        self.assertLess(abs(s.offset_us()), 1 * MS)


class ValidationTests(unittest.TestCase):
    def test_unmatched_reply(self):
        s, c = make()
        r = s.on_response(123, 200, 210, 400)
        self.assertFalse(r.accepted)
        self.assertEqual(r.reason, R_UNMATCHED)

    def test_duplicate_reply_counted_once(self):
        s, c = make()
        t1 = c.now
        s.register_probe(1, t1)
        self.assertTrue(s.on_response(t1, t1 + 100, t1 + 110, t1 + 300).accepted)
        dup = s.on_response(t1, t1 + 100, t1 + 110, t1 + 300)
        self.assertEqual(dup.reason, R_UNMATCHED)
        self.assertEqual(s.snapshot().accepted, 1)

    def test_server_replied_before_receiving(self):
        s, c = make()
        t1 = c.now
        s.register_probe(1, t1)
        self.assertEqual(s.on_response(t1, t1 + 500, t1 + 400, t1 + 900).reason, R_SERVER_ORDER)

    def test_negative_rtt(self):
        s, c = make()
        t1 = c.now
        s.register_probe(1, t1)
        # client says 100 us passed, server says it held the packet 300 us
        self.assertEqual(s.on_response(t1, t1 + 10, t1 + 310, t1 + 100).reason, R_NEGATIVE_RTT)

    def test_rtt_too_large(self):
        s, c = make(max_rtt_us=500 * MS)
        t1 = c.now
        s.register_probe(1, t1)
        self.assertEqual(s.on_response(t1, t1 + 300 * MS, t1 + 300 * MS, t1 + 600 * MS).reason,
                         R_RTT_TOO_LARGE)

    def test_late_reply_after_timeout_is_rejected(self):
        s, c = make(probe_timeout_us=2_000 * MS)
        t1 = c.now
        s.register_probe(1, t1)
        self.assertEqual(s.on_response(t1, t1 + 10, t1 + 20, t1 + 2_500 * MS).reason, R_EXPIRED)

    def test_rejected_reply_never_changes_offset(self):
        s, c = make()
        for i in range(4):
            exchange(s, c, i, true_offset_us=5 * MS, fwd_us=300, ret_us=300)
            c.now += 100 * MS
        before = s.offset_us()
        s.on_response(42, 1, 2, 3)                      # garbage
        self.assertEqual(s.offset_us(), before)


class ProbeTableTests(unittest.TestCase):
    def test_missing_responses_expire_by_age(self):
        s, c = make(probe_timeout_us=1_000 * MS)
        for i in range(5):                              # 5 probes, no replies
            s.register_probe(i, c.now)
            c.now += 100 * MS
        self.assertEqual(s.snapshot().pending_probes, 5)
        c.now += 2_000 * MS
        s.register_probe(6, c.now)                      # triggers the age check
        snap = s.snapshot()
        self.assertEqual(snap.pending_probes, 1)
        self.assertEqual(snap.expired_probes, 5)

    def test_sequence_wraparound(self):
        # Phase 1 evicted min(seq): right after 65535 -> 0 that is the NEWEST probe.
        s, c = make(max_pending=3)
        probes = []
        for seq in (65534, 65535, 0, 1):
            probes.append((seq, c.now))
            s.register_probe(seq, c.now)
            c.now += 100 * MS
        # the cap of 3 evicted the oldest by time (seq 65534), not seq 0
        t1_of_seq0 = probes[2][1]
        r = s.on_response(t1_of_seq0, t1_of_seq0 + 100, t1_of_seq0 + 110, t1_of_seq0 + 300)
        self.assertTrue(r.accepted)
        self.assertEqual(r.seq, 0)
        t1_of_oldest = probes[0][1]
        self.assertEqual(s.on_response(t1_of_oldest, 1, 2, 3).reason, R_UNMATCHED)

    def test_out_of_order_replies_still_match(self):
        s, c = make()
        t1a = c.now
        s.register_probe(1, t1a)
        c.now += 100 * MS
        t1b = c.now
        s.register_probe(2, t1b)
        rb = s.on_response(t1b, t1b + 100, t1b + 110, t1b + 300)   # newer reply first
        ra = s.on_response(t1a, t1a + 100, t1a + 110, t1a + 300)
        self.assertTrue(ra.accepted and rb.accepted)
        self.assertEqual((ra.seq, rb.seq), (1, 2))


class ReadinessTests(unittest.TestCase):
    def test_state_progression(self):
        s, c = make(min_samples=4, max_sample_age_us=1_000 * MS)
        self.assertEqual(s.state(), NO_SAMPLES)
        for i in range(3):
            exchange(s, c, i, 0, 300, 300)
            c.now += 100 * MS
            self.assertEqual(s.state(), WARMING_UP)
        exchange(s, c, 3, 0, 300, 300)
        self.assertEqual(s.state(), READY)
        self.assertTrue(s.is_ready())
        c.now += 1_500 * MS                             # sync stopped (loss, server gone)
        self.assertEqual(s.state(), STALE)
        self.assertFalse(s.snapshot().ready)
        exchange(s, c, 4, 0, 300, 300)                  # one fresh sample restores it
        self.assertEqual(s.state(), READY)

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            SyncConfig(window=8, min_samples=9)


class SessionTests(unittest.TestCase):
    def test_session_change_resets_everything(self):
        s, c = make()
        self.assertFalse(s.set_session(1))              # first session: nothing to reset
        for i in range(6):
            exchange(s, c, i, 40 * MS, 300, 300)
            c.now += 100 * MS
        old_t1 = c.now
        s.register_probe(77, old_t1)                    # in flight when the server restarts
        self.assertTrue(s.is_ready())
        self.assertTrue(s.set_session(2))               # server restarted
        snap = s.snapshot()
        self.assertEqual((snap.state, snap.offset_us, snap.n_samples, snap.pending_probes),
                         (NO_SAMPLES, 0, 0, 0))
        self.assertEqual(snap.session, 2)
        # the reply to the old-session probe must not be used
        self.assertEqual(s.on_response(old_t1, old_t1 + 40 * MS, old_t1 + 40 * MS, old_t1 + 600).reason,
                         R_UNMATCHED)

    def test_same_session_is_not_a_reset(self):
        s, c = make()
        s.set_session(5)
        exchange(s, c, 1, 0, 300, 300)
        self.assertFalse(s.set_session(5))
        self.assertEqual(s.snapshot().n_samples, 1)


class SnapshotTests(unittest.TestCase):
    def test_rtt_statistics_and_units(self):
        s, c = make()
        for i, d in enumerate((10 * MS, 20 * MS, 30 * MS, 40 * MS)):   # RTT 20,40,60,80 ms
            exchange(s, c, i, 0, d, d, proc_us=0)
            c.now += 100 * MS
        snap = s.snapshot()
        self.assertAlmostEqual(snap.rtt_mean_us, 50 * MS)
        self.assertAlmostEqual(snap.rtt_var_us2, 500 * MS * MS)           # population variance
        self.assertAlmostEqual(snap.rtt_var_ms2, 500.0)                    # ms^2
        self.assertAlmostEqual(snap.rtt_std_ms, 500 ** 0.5, places=6)      # ms

    def test_concurrent_access(self):
        s = ClockSync(SyncConfig(), clock=lambda: 10_000_000)
        errors = []

        def writer(base):
            try:
                for i in range(2000):
                    t1 = base + i * 10
                    s.register_probe(i & 0xFFFF, t1)
                    s.on_response(t1, t1 + 50, t1 + 60, t1 + 200)
            except Exception as e:      # pragma: no cover - only on failure
                errors.append(e)

        def reader():
            try:
                for _ in range(2000):
                    snap = s.snapshot()
                    assert snap.n_samples <= 8
            except Exception as e:      # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=writer, args=(b,)) for b in (0, 5_000_000)]
        threads += [threading.Thread(target=reader) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        snap = s.snapshot()
        self.assertEqual(snap.probes_sent, 4000)
        self.assertEqual(snap.accepted + sum(snap.rejected.values()), 4000)


class RWOFilterTests(unittest.TestCase):
    def test_reset(self):
        f = RWOFilter()
        f.add(400, 1000)
        f.reset()
        self.assertEqual((f.n(), f.estimate()), (0, 0))

    def test_window_is_bounded(self):
        f = RWOFilter(window=4)
        for i in range(10):
            f.add(400, i)
        self.assertEqual(f.n(), 4)


class ClientIntegrationTests(unittest.TestCase):
    """The client records each probe before the datagram leaves (race fix)."""

    def _client(self):
        from kairos.client import Client
        tmp = tempfile.mkdtemp()
        a = argparse.Namespace(server="127.0.0.1", port=1, local_port=0, name="t",
                               sync_interval_ms=100, window=8, clock_skew_ms=-100.0,
                               min_sync_samples=4, sync_max_age_ms=1000.0,
                               hello_retries=1, duration_s=1, outdir=tmp, verbose=False)
        c = Client(a)
        c.epoch = EPOCH            # as if WELCOME had been received
        c.sync.set_session(EPOCH)
        return c

    def test_probe_recorded_before_sendto(self):
        c = self._client()
        seen = []
        real = c.sock

        class Spy:
            def sendto(_self, raw, addr):
                seen.append(c.sync.snapshot().pending_probes)
                return len(raw)

        c.sock = Spy()
        c.send(MsgType.SYNC_REQ, (EPOCH,), before_send=c.sync.register_probe)
        self.assertEqual(seen, [1])
        c.sock = real
        c.shutdown()

    def test_sync_reply_updates_offset_and_csv(self):
        c = self._client()
        real = c.sock

        class Null:
            def sendto(self, raw, addr):
                return len(raw)

        c.sock = Null()
        # server clock = real clock; client clock = real - 100 ms -> offset +100 ms
        for _ in range(4):
            seq, t1 = c.send(MsgType.SYNC_REQ, (EPOCH,), before_send=c.sync.register_probe)
            t2 = t1 + 100 * MS              # instant "network", server 100 ms ahead
            resp = Packet(MsgType.SYNC_RESP, 0, seq, send_time_us=t2, body=(t1, t2, EPOCH))
            c.on_sync_resp(resp)
        self.assertAlmostEqual(c.offset_us, 100 * MS, delta=5 * MS)
        self.assertTrue(c.sync.is_ready())
        self.assertTrue(c.sync_ready())                 # what the scheduler asks
        c.sock = real
        c.shutdown()
        with open(os.path.join(c.a.outdir, "t_sync.csv")) as f:
            rows = f.read().strip().splitlines()
        self.assertEqual(len(rows), 5)                  # header + 4 samples
        self.assertTrue(rows[0].endswith("sync_state,session,sim_skew_us"))
        self.assertIn(",READY,", rows[-1])

    def test_reply_from_another_epoch_is_ignored(self):
        c = self._client()
        real = c.sock

        class Null:
            def sendto(self, raw, addr):
                return len(raw)

        c.sock = Null()
        seq, t1 = c.send(MsgType.SYNC_REQ, (EPOCH,), before_send=c.sync.register_probe)
        resp = Packet(MsgType.SYNC_RESP, 0, seq, send_time_us=t1, body=(t1, t1, EPOCH + 1))
        c.on_sync_resp(resp)
        snap = c.sync.snapshot()
        self.assertEqual((snap.accepted, snap.pending_probes), (0, 1))   # probe still open
        c.sock = real
        c.shutdown()


class ClientRobustnessTests(unittest.TestCase):
    """Found in the first netem run (Docker, delay 50ms): 19 Dec 2026."""

    def _client(self):
        from kairos.client import Client
        a = argparse.Namespace(server="127.0.0.1", port=1, local_port=0, name="r",
                               sync_interval_ms=100, window=8, clock_skew_ms=0.0,
                               min_sync_samples=4, sync_max_age_ms=1000.0,
                               hello_retries=1, duration_s=1, outdir=tempfile.mkdtemp(),
                               verbose=False)
        c = Client(a)
        c.epoch = 1
        c.sync.set_session(1)
        return c

    def test_large_rtt_jitter_saturates_instead_of_crashing(self):
        # RTT spread of hundreds of ms -> jitter > 65535 us, the uint16 field max
        from kairos.scheduler import Command, Outcome, Record
        c = self._client()
        for rtt in (100_000, 400_000, 100_000, 400_000):
            c.sync.filter.add(rtt, 0)
        self.assertGreater(c.sync.rtt_jitter_us(), 0xFFFF)
        sent = []
        real_send = c.send
        c.send = lambda mtype, body, flags=0: sent.append((mtype, body)) or (1, 0)
        cmd = Command(cmd_id=1, action=1, target_server_us=10_000, lead_ms=500, session=1)
        c.on_outcome(Record(cmd, Outcome.EXECUTED, local_exec_us=10_000, offset_exec_us=0))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][1][6], 0xFFFF)                  # jitter saturated
        Packet(MsgType.ACTION_CONFIRM, 1, 1, send_time_us=1, body=sent[0][1]).encode()
        c.send = real_send
        c.shutdown()

    def test_t4_is_the_receive_stamp_passed_in(self):
        c = self._client()

        class Null:
            def sendto(self, raw, addr):
                return len(raw)
        real = c.sock
        c.sock = Null()
        seq, t1 = c.send(MsgType.SYNC_REQ, (1,), before_send=c.sync.register_probe)
        t2 = t1 + 50 * MS
        resp = Packet(MsgType.SYNC_RESP, 0, seq, send_time_us=t2, body=(t1, t2, 1))
        c.on_sync_resp(resp, t4=t1 + 100 * MS)            # read at +100 ms, handled later
        self.assertEqual(c.last_rtt_us, 100 * MS)
        self.assertEqual(c.offset_us, 0)
        c.sock = real
        c.shutdown()


if __name__ == "__main__":
    unittest.main()
