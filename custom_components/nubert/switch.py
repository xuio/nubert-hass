"""nuPro loudness and X-Sub settings."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .protocol import Field


class NubertSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True

    _attr_icon = "mdi:volume-high"

    def __init__(self, coordinator, field, name):
        super().__init__(coordinator)
        self._attr_name = name
        self.field = field
        self._attr_unique_id = f"{coordinator.address}_{field.name.lower()}"
        self._attr_device_info = {"identifiers": {(DOMAIN, coordinator.address)}}

    @property
    def available(self):
        return super().available and self.field in self.coordinator.link.values

    @property
    def is_on(self):
        raw = self.coordinator.link.values.get(self.field)
        return bool(raw) if raw is not None else None

    async def async_turn_on(self, **kwargs):
        await self.coordinator.set_field(self.field, 1)

    async def async_turn_off(self, **kwargs):
        await self.coordinator.set_field(self.field, 0)


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    controls = (
        {Field.PHASE: "Invert phase (180°)", Field.AUTO_POWER: "Auto power"}
        if coordinator.is_sub
        else {Field.LOUDNESS: "Loudness"}
    )
    async_add_entities(
        NubertSwitch(coordinator, field, name)
        for field, name in controls.items()
        if field in coordinator.link.values
    )
