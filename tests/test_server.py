import unittest
import argparse
import tempfile
from unittest.mock import Mock

from kairos.server import Server, ClientRec
from kairos.protocol import Packet, MsgType


class ServerValidationTests(unittest.TestCase):

    def test_node_id_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(
                seed=1,
                bind="127.0.0.1",
                port=0,
                outdir=tmp, clients=4, sync_interval_ms=100, lead_min_ms=300
            )

            server = Server(args)
            server.send = Mock()

            try:
                addr = ("127.0.0.1", 51002)

                server.clients[addr] = ClientRec(
                    node_id=2,
                    addr=addr,
                    joined_us=100,
                    last_seen_us=100
                )

                packet = Packet(
                    MsgType.SYNC_REQ,
                    node_id=1,
                    seq=1, body=(server.epoch,)
                )

                server.handle(packet.encode(), addr)

                self.assertEqual(
                    server.clients[addr].sync_count, 0
                )

                server.send.assert_not_called()

            finally:
                server.sock.close()
                server.plog.close()

    def test_node_id_overflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(
                seed=1,
                bind="127.0.0.1",
                port=0,
                outdir=tmp, clients=4, sync_interval_ms=100, lead_min_ms=300
            )

            server = Server(args)
            server.send = Mock()

            try:
                server.next_node_id = 256

                addr = ("127.0.0.1", 51003)

                packet = Packet(
                    MsgType.HELLO,
                    node_id=0,
                    seq=1,
                    body=(100,)
                )

                server.handle(packet.encode(), addr)

                self.assertNotIn(addr, server.clients)
                server.send.assert_not_called()

            finally:
                server.sock.close()
                server.plog.close()

    def test_existing_client_at_id_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(
                seed=1,
                bind="127.0.0.1",
                port=0,
                outdir=tmp,
                sync_interval_ms=100,
                lead_min_ms=300
            )

            server = Server(args)
            server.send = Mock()

            try:
                server.next_node_id = 256
                addr = ("127.0.0.1", 51002)

                server.clients[addr] = ClientRec(
                    node_id=2,
                    addr=addr,
                    joined_us=100,
                    last_seen_us=100
                )

                packet = Packet(
                    MsgType.HELLO,
                    node_id=0,
                    seq=1,
                    body=(100,)
                )

                server.handle(packet.encode(), addr)

                server.send.assert_called_once_with(
                    MsgType.WELCOME, addr,
                    (2, 100, 300, server.epoch, 0)
                )

                self.assertEqual(server.next_node_id, 256)

            finally:
                server.sock.close()
                server.plog.close()