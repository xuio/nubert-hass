from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from bleak import BleakClient
from bleak_retry_connector import establish_connection
from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
)
from homeassistant.components.media_player.const import MediaPlayerState
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_SUGGESTED_AREA
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    CHAR_UUID_SPEAKER,
    CHAR_UUID_SUB,
    DOMAIN,
    SOURCE_NAMES_SPEAKER,
    SOURCE_NAMES_SUB,
)
from .operations import Requests
from .protocol import Field, SpeakerLink

_LOGGER = logging.getLogger(__name__)


class NubertSpeakerCoordinator(DataUpdateCoordinator[None]):
    def __init__(self, hass, address, name, *, probe=False):
        super().__init__(
            hass,
            _LOGGER,
            name=name or address,
            update_interval=timedelta(seconds=60),
            **({"config_entry": None} if probe else {}),
        )
        self.address = address
        self.operations = Requests(hass.async_create_task)
        self.reconnect = None
        self.link = SpeakerLink(
            self._connect,
            lambda: self.async_set_updated_data(None),
            CHAR_UUID_SPEAKER,
            CHAR_UUID_SUB,
            lost=None if probe else self._lost,
        )

    async def _connect(self, disconnected):
        # Resolve again on every reconnect. The closest available proxy can change.
        device = async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            raise ConnectionError(f"No connectable Bluetooth path to {self.address}")
        return await establish_connection(
            BleakClient,
            device,
            self.name,
            disconnected_callback=disconnected,
            max_attempts=2,
            timeout=10,
            ble_device_callback=lambda: (
                async_ble_device_from_address(self.hass, self.address, connectable=True)
                or device
            ),
        )

    def _lost(self):
        if self.reconnect is None and not self.hass.is_stopping:
            self.reconnect = self.hass.loop.call_later(2, self._recover)

    def _recover(self):
        self.reconnect = None
        if (
            not self.link.closed
            and not self.hass.is_stopping
            and self.link.client is None
        ):
            self.hass.async_create_task(self.async_request_refresh())

    async def async_disconnect(self):
        if self.reconnect:
            self.reconnect.cancel()
            self.reconnect = None
        await self.operations.close()
        await self.link.close()

    async def exchange(self, field=None, value=None):
        await self.operations.submit(
            (field, value), lambda: self._exchange(field, value)
        )

    async def _exchange(self, field, value):
        # Preserve healthy sessions. Limit overlapping new connection attempts,
        # while independent established speakers can process commands in parallel.
        if self.link.client is not None and self.link.client.is_connected:
            await self.link.run(field, value)
            return
        gate = self.hass.data.setdefault("nubert_connect_gate", asyncio.Semaphore(2))
        async with gate:
            await self.link.run(field, value)

    async def _async_update_data(self):
        try:
            await self.exchange()
        except Exception as err:
            raise UpdateFailed(f"Cannot read {self.address}: {err}") from err

    async def set_field(self, field, value):
        try:
            await self.exchange(field, value)
        except Exception as err:
            if not self.link.client:
                self._lost()
            self.async_set_update_error(err)
            raise HomeAssistantError(f"{field.name} failed: {err}") from err
        self.async_set_updated_data(None)

    @property
    def is_sub(self):
        return self.link.sub

    @property
    def source_names(self):
        return SOURCE_NAMES_SUB if self.is_sub else SOURCE_NAMES_SPEAKER

    @property
    def power(self):
        off = self.link.values.get(Field.POWER_OFF)
        return None if off is None else not off

    @property
    def volume_db(self):
        raw = self.link.values.get(Field.VOLUME)
        return None if raw is None else raw - (15 if self.is_sub else 100)

    @property
    def source_code(self):
        return self.link.values.get(Field.SOURCE)

    @property
    def muted(self):
        raw = self.link.values.get(Field.MUTE)
        return None if raw is None else bool(raw)

    @property
    def is_slave(self):
        raw = self.link.values.get(Field.SLAVE)
        return None if raw is None else bool(raw)


class NubertMediaPlayer(CoordinatorEntity[NubertSpeakerCoordinator], MediaPlayerEntity):
    """Representation of a Nubert SPEAKER."""

    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.VOLUME_MUTE
    )

    def __init__(
        self, coordinator: NubertSpeakerCoordinator, suggested_area: str | None
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = coordinator.address
        self._attr_name = coordinator.name
        self._attr_source_list = list(coordinator.source_names.values())
        self._suggested_area = suggested_area

    # ---------------------------------------------------------------------
    # MediaPlayerEntity properties
    # ---------------------------------------------------------------------

    @property
    def state(self) -> MediaPlayerState | None:  # type: ignore[override]
        if self.coordinator.power is None:
            return None
        return MediaPlayerState.ON if self.coordinator.power else MediaPlayerState.OFF

    @property
    def volume_level(self) -> float | None:  # 0..1
        if self.coordinator.volume_db is None:
            return None
        # Map -100..0 dB to 0.0..1.0
        if self.coordinator.is_sub:
            vol_raw = self.coordinator.volume_db + 15  # 0..21
            return max(0.0, min(1.0, vol_raw / 21))
        else:
            vol_raw = self.coordinator.volume_db + 100  # 0..100
            return max(0.0, min(1.0, vol_raw / 100))

    @property
    def source(self) -> str | None:
        if self.coordinator.source_code is None:
            return None
        return self.coordinator.source_names.get(self.coordinator.source_code)

    @property
    def device_info(self) -> DeviceInfo:  # type: ignore[override]
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.address)},
            name=self._attr_name,
            suggested_area=self._suggested_area,
        )

    @property
    def is_volume_muted(self) -> bool | None:
        return self.coordinator.muted

    @property
    def extra_state_attributes(self) -> dict:
        return {"is_slave": self.coordinator.is_slave}

    # ---------------------------------------------------------------------
    # MediaPlayerEntity commands
    # ---------------------------------------------------------------------

    async def async_turn_on(self) -> None:
        await self.coordinator.set_field(Field.POWER_OFF, 0)

    async def async_turn_off(self) -> None:
        await self.coordinator.set_field(Field.POWER_OFF, 1)

    async def async_set_volume_level(self, volume: float) -> None:
        limit = 21 if self.coordinator.is_sub else 100
        await self.coordinator.set_field(
            Field.VOLUME, round(max(0, min(1, volume)) * limit)
        )

    async def async_select_source(self, source: str) -> None:
        for code, name in self.coordinator.source_names.items():
            if source.upper() == name.upper():
                await self.coordinator.set_field(Field.SOURCE, code)
                break

    async def async_mute_volume(self, mute: bool) -> None:
        await self.coordinator.set_field(Field.MUTE, int(mute))


# ---------------------------------------------------------------------------
async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(
        [NubertMediaPlayer(coordinator, entry.data.get(ATTR_SUGGESTED_AREA))]
    )
