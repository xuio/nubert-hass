"""nuPro X and X-Sub single-byte GATT operations."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from enum import IntEnum

_LOGGER = logging.getLogger(__name__)


class Field(IntEnum):
    VOLUME = 0x0A
    SOURCE = 0x0E
    AUTO_POWER = 0x1A
    POWER_OFF = 0x1E
    PHASE = 0xA4
    BASS = 0x20
    MID_HIGH = 0x22
    BALANCE = 0x24
    LOUDNESS = 0x2A
    MUTE = 0x4A
    SLAVE = 0x4C


CORE = (Field.POWER_OFF, Field.VOLUME, Field.SOURCE, Field.MUTE, Field.SLAVE)
TONE = {Field.BASS: "Bass", Field.MID_HIGH: "Mid/high", Field.BALANCE: "Balance"}
SOUND = (*TONE, Field.LOUDNESS)
SUB_SETTINGS = (Field.AUTO_POWER, Field.PHASE)


def valid(field, value, sub):
    if (field in SOUND and sub) or (field in SUB_SETTINGS and not sub):
        return False
    if field == Field.SLAVE:
        return value in (0, 1, 2)
    if field in TONE:
        return 0 <= value <= 40
    if field == Field.VOLUME:
        return 0 <= value <= (21 if sub else 100)
    if field == Field.SOURCE:
        return 0 <= value <= 255
    return value in (0, 1)


def decode(packet, sub):
    """Emit complete, supported TLVs, ignoring noise and truncated tails."""
    i = 0
    while i + 2 <= len(packet):
        code, size = packet[i : i + 2]
        i += 2
        if (size == 1 or (code == Field.SLAVE and size > 1)) and i + size <= len(
            packet
        ):
            with suppress(ValueError):
                field = Field(code)
                if valid(field, packet[i], sub):
                    yield field, packet[i]
        i += size


class SpeakerLink:
    """Serialize queries and absolute writes. Replies belong to one connection."""

    def __init__(self, connect, notify, speaker_uuid, sub_uuid, lost=None):
        self.connect = connect
        self.notify = notify
        self.uuids = (speaker_uuid, sub_uuid)
        self.lock = asyncio.Lock()
        self.client = None
        self.sub = False
        self.values = {}
        self.replies = {}
        self.changed = asyncio.Event()
        self.closed = False
        self.lost = lost
        self.unsubscribe = None
        self.connections = 0
        self.transactions = 0
        self.confirmed = {}
        self.last_ms = None
        self.source = None
        self.recent = {}

    def _received(self, client, data):
        if client is not self.client:
            return
        if len(data) >= 2 and data[0] in Field._value2member_map_:
            self.recent[data[0]] = data[:10].hex()
        fields = dict(decode(data, self.sub))
        if fields:
            self.values.update(fields)
            self.confirmed.update(dict.fromkeys(fields, time.monotonic()))
            self.replies.update(fields)
            self.changed.set()
            if not self.lock.locked():
                self.notify()

    def _lost(self, client):
        if client is self.client:
            self.client = None
            self._unsubscribe()
            self.changed.set()
            if self.lost and not self.closed:
                self.lost()

    def _unsubscribe(self):
        if self.unsubscribe:
            remove, self.unsubscribe = self.unsubscribe, None
            remove()

    async def _drop(self):
        client, self.client = self.client, None
        self._unsubscribe()
        if client is not None:
            with suppress(Exception):
                async with asyncio.timeout(4):
                    await client.disconnect()

    async def release(self):
        async with self.lock:
            await self._drop()

    async def close(self):
        self.closed = True
        async with self.lock:
            await self._drop()

    async def _open(self):
        if self.closed:
            raise ConnectionError("Speaker unloaded")
        if self.client is not None and self.client.is_connected:
            return
        await self._drop()
        client = self.client = await self.connect(self._lost)
        for uuid in self.uuids:
            char = client.services.get_characteristic(uuid)
            if char is not None:
                self.char = char
                self.sub = uuid == self.uuids[1]
                break
        else:
            raise ConnectionError("No compatible Nubert characteristic")
        backend = getattr(client, "_backend", None)
        self.source = getattr(backend, "_source", None)
        self.connections += 1
        self.confirmed.clear()

        def receive(_, data):
            self._received(client, data)

        # Older nuPro X firmware sends notifications without exposing 0x2902.
        # Like X-Remote, register for notifications without a descriptor write.
        # Only ESPHome exposes this operation separately from start_notify.
        if (
            not self.sub
            and type(backend).__module__.startswith("bleak_esphome.")
            and "notify" in self.char.properties
            and not self.char.get_descriptor("00002902-0000-1000-8000-00805f9b34fb")
        ):
            api = getattr(backend, "_client", None)
            if not hasattr(api, "bluetooth_gatt_start_notify"):
                raise ConnectionError("ESPHome notification API not available")
            _, self.unsubscribe = await api.bluetooth_gatt_start_notify(
                int(client.address.replace(":", ""), 16), self.char.handle, receive
            )
        else:
            await client.start_notify(self.char, receive)

    async def _write(self, packet):
        if self.client is None:
            raise ConnectionError("Speaker disconnected")
        async with asyncio.timeout(5):
            await self.client.write_gatt_char(self.char, packet, response=not self.sub)

    async def _query(self, fields, required, timeout=2.5):
        self.replies.clear()
        await self._write(bytes((0x40, len(fields), *fields)))
        try:
            async with asyncio.timeout(timeout):
                while not set(fields).issubset(self.replies):
                    if self.client is None:
                        raise ConnectionError("Disconnected during readback")
                    self.changed.clear()
                    await self.changed.wait()
        except TimeoutError:
            if not set(required).issubset(self.replies):
                _LOGGER.debug(
                    "Missing replies for %s via %s. Received %s",
                    fields,
                    self.source,
                    self.replies,
                )
                raise TimeoutError(
                    "Missing fresh Nubert replies: "
                    + str(set(required).difference(self.replies))
                ) from None
        return dict(self.replies)

    async def _perform(self, field, value):
        await self._open()
        if field is None:
            await self._query(CORE, CORE[:3])
            await self._query(SUB_SETTINGS if self.sub else SOUND, (), 1.5)
            return
        if field == Field.SLAVE or not valid(field, value, self.sub):
            raise ValueError(f"Unsupported {field.name} value")
        # A burst of UI events targeting the last confirmed state needs no
        # additional radio traffic. Invalidate this cache on every reconnect.
        if (
            self.values.get(field) == value
            and time.monotonic() - self.confirmed.get(field, -10) < 1
        ):
            return
        if field == Field.POWER_OFF:
            await self._power(value)
            return
        # SET is always the next opcode.
        self.replies.clear()
        await self._write(bytes((field + 1, 1, value)))
        for delay in (0.045, 0.35, 0.8):
            await asyncio.sleep(delay)
            if self.replies.get(field) == value:
                return
            try:
                current = await self._query((field,), (field,), 1.4)
            except TimeoutError:
                continue
            if current.get(field) == value:
                return
        raise ConnectionError(f"Speaker did not confirm {field.name}")

    async def _power(self, value):
        # The amplifier can be silent over BLE for several seconds during
        # boot. A repeated SET during this window can restart the transition.
        if self.values.get(Field.POWER_OFF) == value:
            current = await self._query(CORE[:3], (Field.POWER_OFF,), 2.5)
            if current.get(Field.POWER_OFF) == value:
                return
        self.replies.clear()
        await self._write(bytes((Field.POWER_OFF + 1, 1, value)))
        deadline = time.monotonic() + (8 if value else 16)
        while time.monotonic() < deadline:
            # Prefer the unsolicited status event. Fall back to the full
            # power/volume/source request used by the remote on startup.
            try:
                async with asyncio.timeout(1 if value else 2):
                    while self.replies.get(Field.POWER_OFF) != value:
                        if self.client is None:
                            break
                        self.changed.clear()
                        await self.changed.wait()
            except TimeoutError:
                pass
            if self.replies.get(Field.POWER_OFF) == value:
                return
            await self._open()
            try:
                snapshot = await self._query(CORE[:3], (Field.POWER_OFF,), 1.8)
            except TimeoutError:
                continue
            if snapshot.get(Field.POWER_OFF) == value:
                return
        raise ConnectionError("Speaker did not confirm power transition")

    async def run(self, field=None, value=None):
        started = time.monotonic()
        async with self.lock:
            self.transactions += 1
            for attempt in range(2):
                try:
                    async with asyncio.timeout(40 if field == Field.POWER_OFF else 22):
                        if attempt and field == Field.POWER_OFF:
                            # Re-read after a dropped link before any further SET.
                            await self._open()
                            snapshot = await self._query(CORE[:3], (field,))
                            if snapshot.get(field) == value:
                                self.last_ms = round(
                                    (time.monotonic() - started) * 1000
                                )
                                return
                        await self._perform(field, value)
                    self.last_ms = round((time.monotonic() - started) * 1000)
                    return
                except asyncio.CancelledError:
                    await self._drop()
                    raise
                except Exception as exc:
                    await self._drop()
                    if self.closed or attempt or isinstance(exc, ValueError):
                        raise
                    await asyncio.sleep(0.35)
