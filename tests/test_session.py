"""Protocol/session regressions for Member 1's Phase 2 changes."""
import argparse
import csv
import json
import struct
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from kairos.client import Client
from kairos.protocol import (ConfirmStatus, Flag, MsgType, Packet, fletcher16,
                             now_us)
from kairos.server import ClientRec, CommandRec, Server


class WireValidationTests(unittest.TestCase):
    def test_bad_body_length_even_with_valid_checksum(self):
        raw = Packet(MsgType.SYNC_REQ, 1, 1, body=(123,)).encode() + b"\x00"
        raw = raw[:14] + b"\x00\x00" + raw[16:]
        raw = raw[:14] + struct.pack("!H", fletcher16(raw)) + raw[16:]
        with self.assertRaisesRegex(ValueError, "body length"):
            Packet.decode(raw)

    def test_oversized_datagram(self):
        with self.assertRaisesRegex(ValueError, "oversized"):
            Packet.decode(bytes(257))

    def test_wrong_body_shape(self):
        with self.assertRaises(ValueError):
            Packet(MsgType.SYNC_REQ, 1, 1).encode()

    def test_unknown_type(self):
        raw = bytearray(Packet(MsgType.HELLO, 0, 1, body=(100,)).encode())
        raw[1] = 0x1F
        with self.assertRaisesRegex(ValueError, "unknown message type"):
            Packet.decode(bytes(raw))


class ServerSessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.args = argparse.Namespace(
            seed=1, bind="127.0.0.1", port=0, outdir=tmp.name,
            clients=2, sync_interval_ms=100, lead_min_ms=300,
            commands=1, lead_ms=500, tolerance_ms=5)
        self.s = Server(self.args)
        self.addCleanup(self.s.sock.close)
        self.addCleanup(self.s.plog.close)
        self.s.send = Mock()
        self.addr = ("127.0.0.1", 51001)
        self.other_addr = ("127.0.0.1", 51002)
        self.s.clients[self.addr] = ClientRec(1, self.addr, 0, 0)
        self.s.clients[self.other_addr] = ClientRec(2, self.other_addr, 0, 0)
        self.s.next_node_id = 3
        self.cmd = CommandRec(1, 1, 1000, 2000, 500, expected_nodes={1, 2},
                              expires_mono=time.monotonic() + 5)
        self.s.commands[1] = self.cmd

    def receive(self, msg_type, body, addr=None, node=1, flags=0, timestamp=100):
        pkt = Packet(msg_type, node, 1, timestamp, flags, body)
        self.s.handle(pkt.encode(), addr or self.addr)

    def confirm(self, status=ConfirmStatus.EXECUTED, node=1, addr=None,
                epoch=None, cmd=1, corrected=2010):
        epoch = self.s.epoch if epoch is None else epoch
        self.receive(MsgType.ACTION_CONFIRM,
                     (cmd, status, 2000, corrected, 10, 20, 0, epoch),
                     node=node, addr=addr)

    def test_real_registration_and_retry(self):
        self.s.clients.clear()
        self.s.next_node_id = 1
        self.receive(MsgType.HELLO, (100,), node=0, timestamp=123)
        self.receive(MsgType.HELLO, (100,), node=0, timestamp=124)
        self.assertEqual(len(self.s.clients), 1)
        self.assertEqual(self.s.next_node_id, 2)
        self.s.send.assert_called_with(MsgType.WELCOME, self.addr,
                                       (1, 100, 300, self.s.epoch, 124))

    def test_sequence_wrap(self):
        s = self.s
        s.seq = 65535
        with patch.object(s.sock.__class__, "sendto", return_value=24):
            Server.send(s, MsgType.BYE, self.addr, (0, s.epoch))
        self.assertEqual(s.seq, 0)

    def test_restart_changes_epoch(self):
        with patch("kairos.server.generate_epoch", side_effect=[10, 11]):
            first = Server(self.args)
            try:
                first_epoch = first.epoch
            finally:
                first.sock.close()
                first.plog.close()
            second = Server(self.args)
            try:
                self.assertNotEqual(first_epoch, second.epoch)
                self.assertEqual(second.seq, 0)
            finally:
                second.sock.close()
                second.plog.close()

    def test_readiness_requires_current_sync(self):
        rec = self.s.clients[self.addr]
        self.receive(MsgType.SYNC_REQ, (self.s.epoch,))
        self.assertEqual(self.s.ready_clients(), [])
        self.receive(MsgType.SYNC_REQ, (self.s.epoch,), flags=Flag.SYNC_READY,
                     timestamp=101)
        self.assertEqual(self.s.ready_clients(), [rec])
        rec.last_sync_mono -= self.s.sync_timeout() + 1
        self.assertEqual(self.s.ready_clients(), [])

    def test_stale_sync_and_bye_rejected(self):
        old = self.s.epoch ^ 1
        self.receive(MsgType.SYNC_REQ, (old,), flags=Flag.SYNC_READY)
        self.receive(MsgType.BYE, (0, old))
        self.assertEqual(self.s.clients[self.addr].sync_count, 0)
        self.assertIn(self.addr, self.s.clients)
        self.s.send.assert_not_called()

    def test_old_hello_does_not_reset_newer_readiness(self):
        self.receive(MsgType.HELLO, (100,), node=0, timestamp=50)
        self.receive(MsgType.SYNC_REQ, (self.s.epoch,),
                     flags=Flag.SYNC_READY, timestamp=100)
        self.receive(MsgType.HELLO, (100,), node=0, timestamp=75)
        self.assertTrue(self.s.clients[self.addr].ready)
        self.receive(MsgType.HELLO, (100,), node=0, timestamp=101)
        self.assertFalse(self.s.clients[self.addr].ready)

    def test_duplicate_confirm_does_not_overwrite_outcome(self):
        self.confirm()
        saved = self.cmd.confirms[1]
        self.confirm(corrected=9999)
        self.confirm(status=ConfirmStatus.LATE_DROPPED)
        self.assertEqual(self.cmd.confirms[1], saved)
        self.assertEqual(self.cmd.late_drops, 0)
        self.assertEqual(self.cmd.duplicates, 2)
        self.assertEqual(self.cmd.missing_nodes(), {2})

    def test_late_and_unknown_are_distinct(self):
        self.confirm(status=ConfirmStatus.LATE_DROPPED)
        self.confirm(status=ConfirmStatus.LATE_DROPPED)
        self.assertEqual(self.cmd.late_drops, 1)
        self.assertEqual(self.cmd.late_nodes, {1})
        self.assertEqual(self.cmd.missing_nodes(), {2})
        self.assertEqual(len(self.cmd.confirms), 0)

    def test_duplicate_notice_is_not_execution(self):
        self.confirm(status=ConfirmStatus.DUPLICATE)
        self.assertEqual(self.cmd.missing_nodes(), {1, 2})
        self.confirm()
        self.assertEqual(self.cmd.missing_nodes(), {2})

    def test_wrong_epoch_unknown_command_and_bad_timestamp(self):
        self.confirm(epoch=self.s.epoch ^ 1)
        self.confirm(cmd=99)
        self.confirm(corrected=9999)
        self.assertEqual(self.cmd.confirms, {})

    def test_confirmation_from_nonrecipient(self):
        self.cmd.expected_nodes = {1}
        self.confirm(node=2, addr=self.other_addr)
        self.assertEqual(self.cmd.confirms, {})

    def test_report_missing_confirmation_fails_acceptance(self):
        self.confirm()
        self.assertEqual(self.s.report(), 1)
        with open(self.args.outdir + "/summary.json") as f:
            summary = json.load(f)
        self.assertEqual(summary["unknown_outcome_count"], 1)
        self.assertEqual(summary["deadline_miss_count"], 0)
        self.assertIsNone(summary["execution_divergence_ms"]["max"])
        self.assertFalse(summary["pass"])
        with open(self.args.outdir + "/commands.csv", newline="") as f:
            row = next(csv.DictReader(f))
        self.assertEqual(row["execution_divergence_ms"], "")
        self.assertEqual(row["unknown_nodes"], "2")

    def test_expired_confirmation_and_disconnected_peer(self):
        self.cmd.expires_mono = time.monotonic() - 1
        self.confirm()
        self.assertEqual(self.cmd.confirms, {})
        self.receive(MsgType.BYE, (0, self.s.epoch))
        self.assertNotIn(self.addr, self.s.clients)
        self.cmd.expires_mono = time.monotonic() + 5
        self.confirm()
        self.assertEqual(self.cmd.missing_nodes(), {1, 2})


class ClientSessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args = argparse.Namespace(
            server="127.0.0.1", port=5600, local_port=0, name="test",
            sync_interval_ms=100, window=8, clock_skew_ms=0, hello_retries=1,
            duration_s=1, outdir=tmp.name, verbose=False)
        self.c = Client(args)
        for obj in (self.c.sock, self.c.plog, self.c.sync_csv, self.c.exec_csv):
            self.addCleanup(obj.close)
        self.c.node_id = 1
        self.c.epoch = 100
        self.c.scheduler.set_session(100)
        for _ in range(8):
            self.c.filter.add(400, 0)
        self.c.last_sync_mono = time.monotonic()
        self.c.send = Mock(return_value=(1, 123))

    def execute_packet(self, epoch=100, cmd=1):
        return Packet(MsgType.EXECUTE_AT, 0, 1, now_us(),
                      body=(cmd, 1, now_us() + 500000, 500, epoch))

    def test_wrong_epoch_command_not_buffered(self):
        self.c.on_execute_at(self.execute_packet(epoch=99))
        self.assertEqual(self.c.scheduler.pending(), 0)
        self.assertNotIn((100, 1), self.c.scheduler.core._seen)
        self.c.send.assert_not_called()

    def test_stale_sync_command_not_buffered(self):
        self.c.last_sync_mono -= self.c.sync_timeout() + 1
        self.c.on_execute_at(self.execute_packet())
        self.assertEqual(self.c.scheduler.pending(), 0)
        self.c.send.assert_not_called()

    def test_session_reset_discards_pending_work(self):
        self.c.on_execute_at(self.execute_packet())
        self.c.sync.register_probe(3, 123)          # an outstanding SYNC_REQ
        self.assertEqual(self.c.scheduler.pending(), 1)
        self.c.invalidate_session()
        self.assertIsNone(self.c.epoch)
        self.assertEqual(self.c.scheduler.pending(), 0)
        self.assertEqual(self.c.sync.snapshot().pending_probes, 0)
        self.assertEqual(self.c.filter.n(), 0)
        self.assertFalse(self.c.sync_ready())
        self.assertIsNone(self.c.scheduler.core.session)

    def test_old_welcome_wrong_peer_and_new_session(self):
        self.c.on_execute_at(self.execute_packet())
        self.c.invalidate_session()
        old = Packet(MsgType.WELCOME, 0, 1, body=(1, 100, 300, 100, 122))
        new = Packet(MsgType.WELCOME, 0, 2, body=(1, 100, 300, 101, 123))
        with patch.object(self.c.sock.__class__, "recvfrom", side_effect=[
            (old.encode(), self.c.server),
            (new.encode(), ("127.0.0.1", 5601)),
            (new.encode(), self.c.server),
        ]):
            self.assertTrue(self.c.register())
        self.assertEqual(self.c.epoch, 101)
        self.assertEqual(self.c.scheduler.core.session, 101)
        self.assertNotIn((101, 1), self.c.scheduler.core._seen)
        self.assertFalse(self.c.sync_ready())
        for _ in range(self.c.min_sync_samples):
            self.c.filter.add(400, 0)
        self.c.on_execute_at(self.execute_packet(epoch=101))
        self.assertEqual(self.c.scheduler.pending(), 1)

    def test_same_session_reconnect_preserves_duplicate_history(self):
        self.c.on_execute_at(self.execute_packet())
        self.c.invalidate_session()
        welcome = Packet(MsgType.WELCOME, 0, 1,
                         body=(1, 100, 300, 100, 123))
        with patch.object(self.c.sock.__class__, "recvfrom",
                          return_value=(welcome.encode(), self.c.server)):
            self.assertTrue(self.c.register())
        self.assertIn((100, 1), self.c.scheduler.core._seen)

    def test_same_epoch_reconnect_with_new_node_preserves_history(self):
        self.c.on_execute_at(self.execute_packet())
        self.c.invalidate_session()
        welcome = Packet(MsgType.WELCOME, 0, 1,
                         body=(2, 100, 300, 100, 123))
        with patch.object(self.c.sock.__class__, "recvfrom",
                          return_value=(welcome.encode(), self.c.server)):
            self.assertTrue(self.c.register())
        self.assertEqual(self.c.node_id, 2)
        self.assertIn((100, 1), self.c.scheduler.core._seen)

    def test_stale_sync_response_cannot_change_estimate(self):
        self.c.sync.register_probe(1, 123)
        pkt = Packet(MsgType.SYNC_RESP, 0, 1, 200, body=(123, 150, 99))
        self.c.on_sync_resp(pkt)
        self.assertEqual(self.c.sync.snapshot().pending_probes, 1)   # probe untouched
        self.assertEqual(self.c.offset_us, 0)

    def test_duplicate_buffered_command_not_enqueued_twice(self):
        pkt = self.execute_packet()
        self.c.on_execute_at(pkt)
        self.c.on_execute_at(pkt)
        self.assertEqual(self.c.scheduler.pending(), 1)
        self.assertEqual(self.c.send.call_args.args[0], MsgType.ACTION_CONFIRM)
        self.assertEqual(self.c.send.call_args.args[1][1], ConfirmStatus.DUPLICATE)
