import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "custom_components/nubert")
)
from protocol import CORE, SOUND, SUB_SETTINGS, Field, SpeakerLink, decode


class Client:
    def __init__(self, sub=False):
        self.sub = sub
        self.services = self
        self.is_connected = True
        self.packets = []
        self.state = dict.fromkeys((*CORE, *SOUND, *SUB_SETTINGS), 0)
        self.silent = False

    def get_characteristic(self, uuid):
        return uuid if uuid == ("sub" if self.sub else "x") else None

    async def start_notify(self, char, callback):
        self.callback = callback

    async def disconnect(self):
        self.is_connected = False

    async def write_gatt_char(self, char, packet, response):
        self.packets.append((packet, response))
        if packet[0] == 0x40:
            if not self.silent:
                for f in packet[2:]:
                    self.callback(None, bytes((f, 1, self.state[f])))
        else:
            self.state[packet[0] - 1] = packet[2]


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clients = []
        self.sub = False

        async def connect(lost):
            client = Client(self.sub)
            client.lost = lost
            self.clients.append(client)
            return client

        self.link = SpeakerLink(connect, lambda: None, "x", "sub")

    def test_packets(self):
        data = bytes.fromhex("0001001e01012001142201282a01012401")
        self.assertEqual(
            dict(decode(data, False)),
            {Field.POWER_OFF: 1, Field.BASS: 20, Field.MID_HIGH: 40, Field.LOUDNESS: 1},
        )
        self.assertEqual(dict(decode(data, True)), {Field.POWER_OFF: 1})
        self.assertEqual(dict(decode(bytes.fromhex("1e01022001290a01ff"), False)), {})

    async def test_writes_are_serialized_and_read_back(self):
        await self.link.run()
        c = self.clients[0]
        self.assertEqual(c.packets[0], (bytes.fromhex("40051e0a0e4a4c"), True))
        await asyncio.gather(
            self.link.run(Field.POWER_OFF, 1), self.link.run(Field.BASS, 24)
        )
        self.assertEqual(
            [p.hex() for p, _ in c.packets[2:]],
            ["1f0101", "40031e0a0e", "210118", "400120"],
        )
        self.assertEqual(self.link.values[Field.BASS], 24)

    async def test_stale_snapshot_rejected(self):
        await self.link.run()
        self.clients[0].silent = True
        with self.assertRaises(TimeoutError):
            await self.link._query(CORE, CORE[:3], 0.005)

    async def test_reconnect_and_ignore_old_client(self):
        await self.link.run()
        first = self.clients[0]
        first.lost(first)
        await self.link.run(Field.POWER_OFF, 1)
        first.callback(None, bytes.fromhex("1e0100"))
        self.assertEqual(self.link.values[Field.POWER_OFF], 1)
        await self.link.close()
        self.assertFalse(self.clients[-1].is_connected)

    async def test_sub(self):
        self.sub = True
        await self.link.run()
        self.assertEqual(len(self.clients[0].packets), 2)
        self.assertFalse(self.clients[0].packets[0][1])
        with self.assertRaises(ValueError):
            await self.link.run(Field.BASS, 5)

    async def test_failure_is_retried_and_propagates(self):
        calls = []

        async def fail(lost):
            calls.append(1)
            raise ConnectionError

        self.link.connect = fail
        with self.assertRaises(ConnectionError):
            await self.link.run()
        self.assertEqual(len(calls), 2)

    async def test_persistent_session_and_explicit_release(self):
        await self.link.run()
        await self.link.run(Field.MUTE, 1)
        self.assertEqual(len(self.clients), 1)
        await self.link.release()
        self.assertFalse(self.clients[0].is_connected)
        await self.link.run()
        self.assertEqual(len(self.clients), 2)

    def test_role_with_firmware_metadata(self):
        self.assertEqual(
            dict(decode(bytes.fromhex("4c0402000101"), False)), {Field.SLAVE: 2}
        )
        self.assertEqual(dict(decode(bytes.fromhex("4c040000"), False)), {})

    async def test_legacy_nupro_notifications_without_cccd(self):
        from types import SimpleNamespace

        class API:
            async def bluetooth_gatt_start_notify(self, address, handle, callback):
                self.address = address
                self.handle = handle
                self.callback = callback
                self.removed = False
                return None, lambda: setattr(self, "removed", True)

        api = API()
        backend = type(
            "ESPHomeClient",
            (),
            {"__module__": "bleak_esphome.backend.client", "_client": api},
        )()
        client = Client()
        client.address = "11:22:33:44:55:66"
        client._backend = backend
        client.get_characteristic = lambda _: SimpleNamespace(
            handle=14, properties=["notify"], get_descriptor=lambda _: None
        )

        async def connect(lost):
            return client

        self.link.connect = connect
        await self.link._open()
        api.callback(14, bytes.fromhex("4c03000001"))
        self.assertEqual(self.link.values[Field.SLAVE], 0)
        self.assertEqual((api.handle, api.address), (14, 0x112233445566))
        self.link._lost(client)
        self.assertTrue(api.removed)
