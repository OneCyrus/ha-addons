"""Switch: cable lock."""

from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import Charger, MyGridCommandError
from .const import DOMAIN
from .coordinator import MyGridCoordinator
from .entity import MyGridChargerEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create a cable lock switch per charger."""
    coordinator: MyGridCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            MyGridCableLockSwitch(coordinator, charger)
            for charger in (coordinator.data.chargers if coordinator.data else [])
        ]
    )


class MyGridCableLockSwitch(MyGridChargerEntity, SwitchEntity):
    """Lock the charging cable to the charger.

    Note: the API has no read endpoint for this setting. The switch optimistically
    tracks the last value we wrote and is restored across restarts; it does not
    reflect changes made in the mobile app.
    """

    _attr_translation_key = "cable_lock"
    _attr_icon = "mdi:lock"

    def __init__(self, coordinator: MyGridCoordinator, charger: Charger) -> None:
        super().__init__(coordinator, charger)
        self._attr_unique_id = f"{charger.device_id}_cable_lock"
        self._attr_is_on = False

    async def async_turn_on(self, **kwargs: object) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: object) -> None:
        await self._async_set(False)

    async def _async_set(self, value: bool) -> None:
        charger = self.charger
        if charger is None:
            raise HomeAssistantError("Charger is unavailable")
        try:
            await self.coordinator.client.async_set_cable_lock(charger, value)
        except MyGridCommandError as err:
            raise HomeAssistantError(f"mygrid refused the command: {err}") from err
        self._attr_is_on = value
        self.async_write_ha_state()
