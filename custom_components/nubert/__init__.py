from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import DOMAIN
from .desk import setup_desks
from .media_player import NubertSpeakerCoordinator

_LOGGER = logging.getLogger(__name__)

# Platforms supported by this integration
PLATFORMS: list[str] = ["media_player", "sensor", "number", "switch"]


ZONE_SCHEMA = vol.Schema(
    {
        vol.Required("name"): str,
        vol.Optional("enable_once", default=False): bool,
        vol.Required("addresses"): vol.All(
            [vol.All(str, vol.Upper, vol.Match(r"^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$"))],
            vol.Length(min=1, max=2),
        ),
    }
)
CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Optional("desk"): vol.Schema(
                    {
                        vol.Required("token"): vol.All(
                            str, vol.Length(min=32, max=128)
                        ),
                        vol.Required("zones"): {
                            vol.Match(r"^[a-z0-9_]+$"): ZONE_SCHEMA
                        },
                    }
                )
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Optionally enable locally controlled zones."""
    if desk := config.get(DOMAIN, {}).get("desk"):
        await setup_desks(hass, desk)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Nubert speaker from a config entry."""

    # Store per-entry data in hass.data[DOMAIN][entry_id]
    hass.data.setdefault(DOMAIN, {})

    # Build coordinator & ensure we can fetch initial data before forwarding platforms
    address: str | None = entry.data.get(CONF_ADDRESS)
    if address is None:
        _LOGGER.error("Config entry missing address")
        raise ConfigEntryNotReady

    coordinator = NubertSpeakerCoordinator(hass, address, entry.title)
    try:
        await coordinator.async_config_entry_first_refresh()
    except BaseException:
        await coordinator.async_disconnect()
        raise

    hass.data[DOMAIN][entry.entry_id] = {"coordinator": coordinator}

    # Defer platform setup now that coordinator is ready
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    stored = hass.data[DOMAIN].pop(entry.entry_id, None)
    if stored:
        await stored["coordinator"].async_disconnect()
    return True
