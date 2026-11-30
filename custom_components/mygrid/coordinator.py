"""Data coordinator for the mygrid integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    Charger,
    LiveTransaction,
    MyGridAuthError,
    MyGridClient,
    MyGridConnectionError,
    UserInfo,
)
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    STALE_STATUS_SECONDS,
    STATUS_CHARGING,
    STATUS_OFFLINE,
)

_LOGGER = logging.getLogger(__name__)

# Modern HA pattern: the config entry carries the coordinator as runtime_data,
# so platforms get a typed entry instead of digging through hass.data.
type MyGridConfigEntry = ConfigEntry[MyGridCoordinator]


@dataclass(slots=True)
class MyGridData:
    """Everything the entities need in one snapshot."""

    chargers: list[Charger] = field(default_factory=list)
    live: list[LiveTransaction] = field(default_factory=list)
    user: UserInfo | None = None

    def charger(self, device_id: str) -> Charger | None:
        """Return a charger by its device id."""
        for charger in self.chargers:
            if charger.device_id == device_id:
                return charger
        return None

    def live_for(self, device_id: str, socket_id: int | None = None) -> LiveTransaction | None:
        """Return the running transaction for a charger/socket, if any."""
        for tx in self.live:
            if tx.charger_id != device_id:
                continue
            if socket_id is None or tx.socket in (None, str(socket_id)):
                return tx
        return None


def effective_status(charger: Charger, socket_status: str, status_report: int | None) -> str:
    """Resolve the status to trust.

    The API can keep reporting a stale status on a charger that has lost its
    connection. If the last report is old and the charger is not connected, treat
    it as offline rather than believing the reported state.
    """
    if not charger.active_connection:
        if status_report is None:
            return STATUS_OFFLINE
        age = datetime.now(UTC).timestamp() - status_report
        if age > STALE_STATUS_SECONDS:
            return STATUS_OFFLINE
    return socket_status


class MyGridCoordinator(DataUpdateCoordinator[MyGridData]):
    """Polls chargers, live sessions and account state."""

    config_entry: MyGridConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MyGridConfigEntry, client: MyGridClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> MyGridData:
        try:
            chargers = await self.client.async_get_chargers()
            live = await self.client.async_get_live_transactions()
            try:
                user = await self.client.async_get_user_me()
            except MyGridConnectionError:
                # Account summary is auxiliary; do not fail the whole update.
                user = None
        except MyGridAuthError as err:
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except MyGridConnectionError as err:
            raise UpdateFailed(f"Could not reach mygrid: {err}") from err

        return MyGridData(chargers=chargers, live=live, user=user)

    @property
    def any_charging(self) -> bool:
        """True when at least one socket is charging."""
        for charger in self.data.chargers if self.data else []:
            for socket in charger.sockets:
                if effective_status(charger, socket.status, socket.status_report) == STATUS_CHARGING:
                    return True
        return False

    async def async_send_command_and_wait(self, send_coro) -> None:
        """Send a command, then refresh promptly.

        The app allows 15 s for the effect to show up, so we refresh once
        immediately and let the normal poll interval settle the rest.
        """
        await send_coro
        await self.async_request_refresh()
