"""The enotea / Enotea integration."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .api import EnoteaAuthError, EnoteaClient, EnoteaConnectionError
from .const import DEFAULT_BASE_URL
from .coordinator import EnoteaConfigEntry, EnoteaCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: EnoteaConfigEntry) -> bool:
    """Set up enotea from a config entry."""
    client = EnoteaClient(
        email=entry.data[CONF_EMAIL],
        password=entry.data[CONF_PASSWORD],
        base_url=DEFAULT_BASE_URL,
    )

    try:
        await client.async_login()
    except EnoteaAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except EnoteaConnectionError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = EnoteaCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    # runtime_data is the modern replacement for hass.data[DOMAIN][entry_id].
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EnoteaConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.client.async_close()
    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: EnoteaConfigEntry) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
