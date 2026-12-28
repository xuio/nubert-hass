"""Half-decibel tone adjustments for nuPro X speakers."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .protocol import TONE


class ToneNumber(CoordinatorEntity, NumberEntity):
    _attr_native_min_value = -10.0
    _attr_native_max_value = 10.0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "dB"
    _attr_mode = NumberMode.SLIDER
    _attr_has_entity_name = True
    _attr_icon = "mdi:tune"

    def __init__(self, coordinator, field):
        super().__init__(coordinator)
        self.field = field
        self._attr_name = TONE[field]
        self._attr_unique_id = f"{coordinator.address}_{field.name.lower()}"
        self._attr_device_info = {"identifiers": {(DOMAIN, coordinator.address)}}

    @property
    def available(self):
        return super().available and self.field in self.coordinator.link.values

    @property
    def native_value(self):
        raw = self.coordinator.link.values.get(self.field)
        return None if raw is None else raw / 2 - 10

    async def async_set_native_value(self, value):
        await self.coordinator.set_field(self.field, round((value + 10) * 2))


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    if not coordinator.is_sub:
        async_add_entities(ToneNumber(coordinator, field) for field in TONE)
