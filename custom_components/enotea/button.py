"""Buttons: start and stop charging."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import Charger, EnoteaCommandError, Socket
from .const import STARTABLE_STATES, STOPPABLE_STATES
from .coordinator import EnoteaCoordinator, effective_status
from .entity import EnoteaSocketEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create start/stop buttons per socket."""
    coordinator = entry.runtime_data
    entities: list[ButtonEntity] = []

    for charger in (coordinator.data.chargers if coordinator.data else []):
        for socket in charger.sockets:
            entities.append(EnoteaStartButton(coordinator, charger, socket))
            entities.append(EnoteaStopButton(coordinator, charger, socket))

    async_add_entities(entities)


class EnoteaCommandButton(EnoteaSocketEntity, ButtonEntity):
    """Shared logic for the two command buttons."""

    _requires_state: frozenset[str] = frozenset()

    async def _async_send(self, charger: Charger, socket: Socket) -> None:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        charger = self.charger
        socket = self.socket
        if charger is None or socket is None:
            return False
        status = effective_status(charger, socket.status, socket.status_report)
        return status in self._requires_state

    async def async_press(self) -> None:
        """Send the command and surface refusals as a usable message."""
        charger = self.charger
        socket = self.socket
        if charger is None or socket is None:
            raise HomeAssistantError("Charger is unavailable")

        try:
            await self._async_send(charger, socket)
        except EnoteaCommandError as err:
            if err.is_payment_problem:
                raise HomeAssistantError(
                    "enotea refused the command: no payment method on the account. "
                    "Add a card in the enotea app first."
                ) from err
            raise HomeAssistantError(f"enotea refused the command: {err}") from err

        # The API needs a moment; refresh so the UI is not stuck on old state.
        await self.coordinator.async_request_refresh()


class EnoteaStartButton(EnoteaCommandButton):
    """Start charging on this socket."""

    _attr_translation_key = "start_charging"
    _attr_icon = "mdi:play-circle"
    _requires_state = STARTABLE_STATES

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_start"
        self._attr_translation_placeholders = {"socket": socket.name or str(socket.socket_id)}

    async def _async_send(self, charger: Charger, socket: Socket) -> None:
        await self.coordinator.client.async_start_charging(charger, socket)


class EnoteaStopButton(EnoteaCommandButton):
    """Stop charging on this socket."""

    _attr_translation_key = "stop_charging"
    _attr_icon = "mdi:stop-circle"
    _requires_state = STOPPABLE_STATES

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_stop"
        self._attr_translation_placeholders = {"socket": socket.name or str(socket.socket_id)}

    async def _async_send(self, charger: Charger, socket: Socket) -> None:
        await self.coordinator.client.async_stop_charging(charger, socket)
