import unittest
from kairos.protocol import Packet, MsgType


class ProtocolValidationTests(unittest.TestCase):

    def test_invalid_action(self):
        packet = Packet(
            MsgType.EXECUTE_AT,
            node_id=0,
            seq=1,
            body=(42, 99, 5000000, 500, 1)
        )

        raw = packet.encode()

        with self.assertRaises(ValueError):
            Packet.decode(raw)

    def test_invalid_status(self):
        packet = Packet(
            MsgType.ACTION_CONFIRM,
            node_id=1,
            seq=2,
            body=(42, 99, 5000100, 5000100, 0, 400, 20, 1)
        )

        raw = packet.encode()

        with self.assertRaises(ValueError):
            Packet.decode(raw)

    def test_invalid_lead_time(self):
        for lead in [299, 1001]:
            packet = Packet(
                MsgType.EXECUTE_AT,
                node_id=0,
                seq=1,
                body=(42, 1, 5000000, lead, 1)
            )

            raw = packet.encode()

            with self.assertRaises(ValueError):
                Packet.decode(raw)

    def test_valid_lead_time(self):
        for lead in [300, 1000]:
            packet = Packet(
                MsgType.EXECUTE_AT,
                node_id=0,
                seq=1,
                body=(42, 1, 5000000, lead, 1)
            )

            raw = packet.encode()

            self.assertEqual(Packet.decode(raw), packet)

    def test_invalid_hello_interval(self):
        packet = Packet(
            MsgType.HELLO,
            node_id=0,
            seq=1,
            body=(0,)
        )

        raw = packet.encode()

        with self.assertRaises(ValueError):
            Packet.decode(raw)

    def test_invalid_welcome_node_id(self):
        packet = Packet(
            MsgType.WELCOME,
            node_id=0,
            seq=1,
            body=(0, 100, 300,1,0)
        )

        raw = packet.encode()

        with self.assertRaises(ValueError):
            Packet.decode(raw)

    def test_invalid_welcome_interval(self):
        packet = Packet(
            MsgType.WELCOME,
            node_id=0,
            seq=1,
            body=(2, 0, 300,1,0)
        )

        raw = packet.encode()

        with self.assertRaises(ValueError):
            Packet.decode(raw)

    def test_invalid_node_id(self):
        packet = Packet(MsgType.SYNC_REQ, node_id=256, seq=1, body=(1,))

        with self.assertRaises(ValueError):
            packet.encode()

    def test_invalid_flags(self):
        packet = Packet(MsgType.SYNC_REQ, node_id=1, seq=1, flags=256, body=(1,))

        with self.assertRaises(ValueError):
            packet.encode()

    def test_invalid_sequence(self):
        packet = Packet(MsgType.SYNC_REQ, node_id=1, seq=65536, body=(1,))

        with self.assertRaises(ValueError):
            packet.encode()

    def test_invalid_timestamp(self):
        packet = Packet(MsgType.SYNC_REQ, node_id=1, seq=1, send_time_us=-1, body=(1,))

        with self.assertRaises(ValueError):
            packet.encode()

    def test_invalid_version(self):
        for version in [0, 2, 15, 17]:
            packet = Packet(
                MsgType.SYNC_REQ,
                node_id=1,
                seq=1,
                version=version, body=(1,)
            )

            with self.assertRaises(ValueError):
                packet.encode()

    def test_large_epoch(self):
        packet = Packet(
            MsgType.EXECUTE_AT,
            node_id=0,
            seq=1,
            body=(42, 1, 5000000, 500, 123456789012345)
        )

        raw = packet.encode()

        self.assertEqual(Packet.decode(raw), packet)
        self.assertEqual(len(raw), 37)