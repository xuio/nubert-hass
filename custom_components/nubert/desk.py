"""Opt-in local controller for explicitly selected nuPro pairs. No Home Assistant token on the Mac."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from datetime import timedelta

from aiohttp import web
from homeassistant.components import bluetooth, webhook
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .media_player import NubertSpeakerCoordinator
from .operations import BusyError, Requests
from .protocol import SUB_SETTINGS, TONE, Field

_LOGGER = logging.getLogger(__name__)
HOOK = "nubert_desk_v1"


class Desk:
    """A renewable playback lease. Expiry is enforced here even if the Mac sleeps."""

    def __init__(self, hass, config):
        self.hass = hass
        self.addresses = config["addresses"]
        self.name = config["name"]
        self.enable_once = config.get("enable_once", False)
        self.address = None
        self.roles = {}
        self.store = Store(
            hass,
            1,
            f"nubert.desk.{self.addresses[0].replace(':', '')}",
            atomic_writes=True,
        )
        self.lock = asyncio.Lock()
        self.requests = Requests(hass.async_create_task)
        self.deadline = 0.0
        self.retry_after = 0.0

    async def start(self):
        state = await self.store.async_load() or {}
        self.deadline = state.get("deadline", 0)
        async_track_time_interval(self.hass, self.expire, timedelta(seconds=2))
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.data.get("address") in self.addresses and not entry.disabled_by:
                self.address = entry.data["address"]
                return
        async_at_started(self.hass, self._schedule)

    async def _schedule(self, hass):
        hass.async_create_background_task(
            self.discover(), f"Nubert primary: {self.name}"
        )

    async def discover(self):
        """Read the pair's roles before registering a primary. Never wake on discovery."""
        while True:
            entries = {
                e.data.get("address"): e
                for e in self.hass.config_entries.async_entries(DOMAIN)
            }
            for address in self.addresses:
                if address in entries:
                    self.address = address
                    if self.enable_once:
                        marker = Store(
                            self.hass, 1, f"nubert.enabled.{entries[address].entry_id}"
                        )
                        if not await marker.async_load():
                            if entries[address].disabled_by:
                                await self.hass.config_entries.async_set_disabled_by(
                                    entries[address].entry_id, None
                                )
                            await marker.async_save({"enabled": True})
                    return
            for address in self.addresses:
                if not bluetooth.async_ble_device_from_address(
                    self.hass, address, connectable=True
                ):
                    self.roles[address] = "not visible"
                    continue
                probe = NubertSpeakerCoordinator(
                    self.hass, address, self.name, probe=True
                )
                try:
                    await probe.exchange()
                    _LOGGER.info(
                        "Nubert %s initial status via %s: %s",
                        address,
                        probe.link.source,
                        probe.link.recent,
                    )
                    self.roles[address] = (
                        "secondary"
                        if probe.is_slave
                        else ("primary" if probe.is_slave is False else "unknown")
                    )
                    if not probe.is_sub and probe.is_slave is not False:
                        continue
                except Exception as err:
                    self.roles[address] = type(err).__name__
                    _LOGGER.exception("Nubert role probe %s failed", address)
                    continue
                finally:
                    await probe.async_disconnect()
                self.address = address
                await self.hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": SOURCE_IMPORT},
                    data={"address": address, "name": self.name},
                )
                return
            await asyncio.sleep(30)

    def speaker(self):
        for item in self.hass.data.get(DOMAIN, {}).values():
            if (
                isinstance(item, dict)
                and (c := item.get("coordinator"))
                and c.address.upper() == self.address
            ):
                return c
        return None

    def snapshot(self):
        c = self.speaker()
        result = {
            "version": 1,
            "roles": self.roles,
            "address": self.address,
            "available": False,
            "remaining": max(0, round(self.deadline - time.time())),
        }
        if c is None:
            return result
        result.update(
            name=c.name,
            available=c.last_update_success,
            on=c.power,
            mute=c.muted,
            volume=c.volume_db,
            source=c.source_names.get(c.source_code),
            sources=list(c.source_names.values()),
            slave=c.is_slave,
            sub=c.is_sub,
            connected=c.link.client is not None,
            proxy=c.link.source,
            connections=c.link.connections,
            transactions=c.link.transactions,
            joined=self.requests.joined + c.operations.joined,
            ms=c.link.last_ms,
        )
        for field in TONE:
            if (value := c.link.values.get(field)) is not None:
                result[field.name.lower()] = value / 2 - 10
        for field in (Field.LOUDNESS, *SUB_SETTINGS):
            if (value := c.link.values.get(field)) is not None:
                result[field.name.lower()] = bool(value)
        return result

    async def lease(self, deadline):
        old = self.deadline
        if deadline == old:
            return
        self.deadline = deadline
        if not old or not deadline:
            await self.store.async_save({"deadline": deadline})
        else:
            self.store.async_delay_save(lambda: {"deadline": self.deadline}, 15)

    async def expire(self, _now):
        if (
            not self.deadline
            or time.time() < max(self.deadline, self.retry_after)
            or self.lock.locked()
        ):
            return
        async with self.lock:
            c = self.speaker()
            if c is None or (not c.is_sub and c.is_slave is not False):
                return
            try:
                await c.set_field(Field.POWER_OFF, 1)
                await self.lease(0)
            except Exception:
                self.retry_after = time.time() + 10
                _LOGGER.warning("Standby failed, retrying in 10 seconds", exc_info=True)

    async def execute(self, action, value):
        if action == "refresh":
            if speaker := self.speaker():
                await speaker.async_refresh()
        else:
            async with self.lock:
                await self.command(action, value)
        return self.snapshot()

    async def command(self, action, value):
        if action == "quiet" and type(value) is int and 15 <= value <= 3600:
            if self.deadline:
                await self.lease(time.time() + value)
            return
        if action == "release":
            if self.deadline:
                await self.lease(0)
            return
        c = self.speaker()
        if c is None or (not c.is_sub and c.is_slave is not False):
            raise ConnectionError("Desk speaker unavailable or not primary")
        if action == "playing" and type(value) is int and 15 <= value <= 3600:
            previous = self.deadline
            await self.lease(time.time() + value)
            if (
                not previous
                or c.power is not True
                or not c.last_update_success
                or c.link.client is None
            ):
                await c.set_field(Field.POWER_OFF, 0)
            return
        if action == "power" and type(value) is bool:
            await c.set_field(Field.POWER_OFF, int(not value))
            await self.lease(0)
            return
        if (
            action in ("mute", "loudness", "auto_power", "phase")
            and type(value) is bool
        ):
            field = Field[action.upper()]
            if field in c.link.values:
                await c.set_field(field, int(value))
                return
        if action == "source":
            for key, name in c.source_names.items():
                if value == name:
                    await c.set_field(Field.SOURCE, key)
                    return
        if (
            action == "volume"
            and type(value) is int
            and (-15 if c.is_sub else -100) <= value <= (6 if c.is_sub else 0)
        ):
            await c.set_field(Field.VOLUME, value + (15 if c.is_sub else 100))
            return
        for field in TONE:
            if (
                action == field.name.lower()
                and field in c.link.values
                and type(value) in (float, int)
                and -10 <= value <= 10
                and (value * 2) % 1 == 0
            ):
                await c.set_field(field, round((value + 10) * 2))
                return
        raise ValueError("Invalid setting")


async def setup_desks(hass, config):
    zones = {key: Desk(hass, zone) for key, zone in config["zones"].items()}
    for zone in zones.values():
        await zone.start()

    async def handle(_hass, _id, request):
        if not secrets.compare_digest(
            request.headers.get("X-Nubert-Key", "").encode(), config["token"].encode()
        ):
            return web.Response(status=403)
        if not request.content_length or request.content_length > 512:
            return web.Response(status=400)
        try:
            data = await request.json()
            if not isinstance(data, dict) or not isinstance(
                action := data.get("action"), str
            ):
                raise TypeError
            zone = zones.get(data.get("zone"))
            if zone is None:
                raise ValueError("Unknown zone")
            if action == "diagnostics":
                info = {}
                for scanner in bluetooth.async_current_scanners(hass):
                    if (get := getattr(scanner, "get_allocations", None)) and (
                        slots := get()
                    ):
                        info[scanner.source] = {
                            "free": slots.free,
                            "limit": slots.slots,
                        }
                return web.json_response(
                    {
                        "slots": info,
                        "replies": zone.speaker().link.recent if zone.speaker() else {},
                        "seen": [
                            (i.name, i.address, i.rssi, i.source)
                            for i in bluetooth.async_discovered_service_info(hass)
                            if i.address in zone.addresses
                        ],
                    }
                )
            if action == "status":
                return web.json_response(zone.snapshot())
            value = data.get("value")
            result = await zone.requests.submit(
                (action, type(value), value), lambda: zone.execute(action, value)
            )
            return web.json_response(result)
        except BusyError:
            return web.Response(status=429, headers={"Retry-After": "1"})
        except (ValueError, TypeError):
            return web.Response(status=400)
        except Exception:
            _LOGGER.warning("Desk command failed", exc_info=True)
            return web.Response(status=503)

    webhook.async_register(
        hass,
        DOMAIN,
        "Nubert Desk",
        HOOK,
        handle,
        local_only=True,
        allowed_methods=["POST"],
    )
