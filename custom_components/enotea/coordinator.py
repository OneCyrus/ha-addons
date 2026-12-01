"""Data coordinator for the enotea integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    Charger,
    EnoteaAuthError,
    EnoteaClient,
    EnoteaConnectionError,
    EnoteaError,
    LiveTransaction,
    Tariff,
    UserInfo,
)
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LIFETIME_REFRESH,
    STALE_STATUS_SECONDS,
    STATUS_CHARGING,
    STATUS_OFFLINE,
    TARIFF_TTL,
)

_LOGGER = logging.getLogger(__name__)

# Modern HA pattern: the config entry carries the coordinator as runtime_data,
# so platforms get a typed entry instead of digging through hass.data.
type EnoteaConfigEntry = ConfigEntry[EnoteaCoordinator]


@dataclass(slots=True)
class EnoteaData:
    """Everything the entities need in one snapshot."""

    chargers: list[Charger] = field(default_factory=list)
    live: list[LiveTransaction] = field(default_factory=list)
    user: UserInfo | None = None
    tariffs: dict[str, Tariff] = field(default_factory=dict)
    lifetime_kwh: dict[str, float] = field(default_factory=dict)

    def charger(self, device_id: str) -> Charger | None:
        """Return a charger by its device id."""
        for charger in self.chargers:
            if charger.device_id == device_id:
                return charger
        return None

    def tariff(self, device_id: str) -> Tariff | None:
        """Return the cached tariff for a charger."""
        return self.tariffs.get(device_id)

    def lifetime_energy(self, device_id: str) -> float | None:
        """Return the summed lifetime energy for a charger, if known."""
        return self.lifetime_kwh.get(device_id)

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


class EnoteaCoordinator(DataUpdateCoordinator[EnoteaData]):
    """Polls chargers, live sessions and account state."""

    config_entry: EnoteaConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: EnoteaConfigEntry, client: EnoteaClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> EnoteaData:
        try:
            chargers = await self.client.async_get_chargers()
            live = await self.client.async_get_live_transactions()
            try:
                user = await self.client.async_get_user_me()
            except EnoteaConnectionError:
                # Account summary is auxiliary; do not fail the whole update.
                user = None
        except EnoteaAuthError as err:
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except EnoteaConnectionError as err:
            raise UpdateFailed(f"Could not reach enotea: {err}") from err

        tariffs = await self._async_load_tariffs(chargers)
        lifetime = await self._async_load_lifetime_energy(chargers)

        return EnoteaData(
            chargers=chargers,
            live=live,
            user=user,
            tariffs=tariffs,
            lifetime_kwh=lifetime,
        )

    async def _async_load_tariffs(
        self, chargers: list[Charger]
    ) -> dict[str, Tariff]:
        """Fetch each charger's tariff.

        Tariffs change rarely, so they are refreshed on a slow cadence rather
        than every poll: only when a charger is new to us or the cached copy is
        older than TARIFF_TTL.
        """
        now = datetime.now(UTC)
        tariffs: dict[str, Tariff] = {}
        cache = getattr(self, "_tariff_cache", {})
        stamps = getattr(self, "_tariff_stamps", {})

        for charger in chargers:
            cached = cache.get(charger.device_id)
            stamp = stamps.get(charger.device_id)
            fresh = (
                cached is not None
                and stamp is not None
                and (now - stamp) < TARIFF_TTL
            )
            if fresh:
                tariffs[charger.device_id] = cached
                continue
            try:
                tariff = await self.client.async_get_charger_tariff(charger.id)
            except EnoteaError:
                # A missing tariff is not fatal; keep any previous value.
                if cached is not None:
                    tariffs[charger.device_id] = cached
                continue
            if tariff is not None:
                tariffs[charger.device_id] = tariff
                cache[charger.device_id] = tariff
                stamps[charger.device_id] = now

        self._tariff_cache = cache
        self._tariff_stamps = stamps
        return tariffs

    async def _async_load_lifetime_energy(
        self, chargers: list[Charger]
    ) -> dict[str, float]:
        """Sum historical session energy per charger.

        Used by the total-energy sensor. This is a full history scan, so it runs
        on a slow cadence (LIFETIME_REFRESH) and its result is cached.
        """
        now = datetime.now(UTC)
        cached = getattr(self, "_lifetime_cache", {})
        stamp = getattr(self, "_lifetime_stamp", None)

        if stamp is not None and (now - stamp) < LIFETIME_REFRESH and cached:
            return cached

        totals: dict[str, float] = {}
        try:
            for tx in await self.client.async_get_transaction_history():
                if not tx.charger_id or tx.energy_kwh is None:
                    continue
                totals[tx.charger_id] = totals.get(tx.charger_id, 0.0) + tx.energy_kwh
        except (EnoteaError, EnoteaConnectionError):
            return cached

        self._lifetime_cache = totals
        self._lifetime_stamp = now
        return totals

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
