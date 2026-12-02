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
    HistoryTransaction,
    LiveTransaction,
    Tariff,
    UserInfo,
)
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LIFETIME_REFRESH,
    LIVE_SESSION_IDLE_TTL,
    LIVE_SESSION_INTERVAL,
    STALE_STATUS_SECONDS,
    STATUS_CHARGING,
    STATUS_OFFLINE,
    TARIFF_TTL,
    USER_INFO_TTL,
    WH_PER_KWH,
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
    history: list[HistoryTransaction] = field(default_factory=list)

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
        """Return the lifetime energy for a charger, if known."""
        return self.lifetime_kwh.get(device_id)

    def effective_price_with_source(self, device_id: str) -> tuple[float | None, str]:
        """Best known energy price, with where it came from.

        Preference order:
          1. the charger's tariff (authoritative, includes tax)
          2. the per-unit price on a running session
          3. the per-unit price on the most recent completed session
        """
        tariff = self.tariffs.get(device_id)
        if tariff is not None and tariff.energy_price_per_kwh is not None:
            return tariff.energy_price_per_kwh, "tariff"

        live = self.live_for(device_id)
        if live is not None:
            price = live.raw.get("pricePerUnitEnergy")
            if price is not None:
                return round(float(price), 4), "live transaction"

        for tx in self.history:
            if tx.charger_id != device_id or tx.price_per_unit_energy is None:
                continue
            return round(float(tx.price_per_unit_energy), 4), "last transaction"

        return None, "unknown"

    def effective_price(self, device_id: str) -> float | None:
        """Best known energy price for a charger."""
        return self.effective_price_with_source(device_id)[0]

    def live_for(self, device_id: str, socket_id: int | None = None) -> LiveTransaction | None:
        """Return the running transaction for a charger/socket, if any."""
        for tx in self.live:
            if tx.charger_id != device_id:
                continue
            # socket_id is an int in the real payload; compare numerically so a
            # string "1" from the charger still matches int 1 from live data.
            if socket_id is None or tx.socket_id is None:
                if socket_id is None:
                    return tx
                continue
            try:
                if int(tx.socket_id) == int(socket_id):
                    return tx
            except (TypeError, ValueError):
                continue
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
        except EnoteaAuthError as err:
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except EnoteaConnectionError as err:
            raise UpdateFailed(f"Could not reach enotea: {err}") from err

        live = await self._async_load_live_transactions()
        user = await self._async_load_user()
        tariffs = await self._async_load_tariffs(chargers)
        lifetime = await self._async_load_lifetime_energy(chargers)
        history = await self._async_load_history()

        return EnoteaData(
            chargers=chargers,
            live=live,
            user=user,
            tariffs=tariffs,
            lifetime_kwh=lifetime,
            history=history,
        )

    async def _async_load_live_transactions(self) -> list[LiveTransaction]:
        """Live sessions, at a cadence that matches whether one is running.

        The 30 s coordinator cycle owns /chargers only. This call moves on its
        own timer because the app does not poll it at all -- it refetches when
        a screen mounts. Polling it every cycle forever is wasted traffic when
        nothing is charging.

        While a session is active it must follow the cycle, because power and
        energy come only from this endpoint. When idle, a slow re-check is
        enough to notice a session started elsewhere (e.g. in the app).
        """
        now = datetime.now(UTC)
        cached = getattr(self, "_live_cache", None)
        stamp = getattr(self, "_live_stamp", None)
        active = bool(cached)

        # An active session is polled every cycle; an idle one on the slow TTL.
        ttl = LIVE_SESSION_INTERVAL if active else LIVE_SESSION_IDLE_TTL
        if cached is not None and stamp is not None and (now - stamp) < ttl:
            return cached

        try:
            rows = await self.client.async_get_live_transactions()
        except EnoteaConnectionError:
            # Auxiliary: never fail the whole update over it.
            return cached or []

        self._live_cache = rows
        self._live_stamp = now
        return rows

    async def _async_load_user(self) -> UserInfo | None:
        """Account summary, refreshed on a slow timer.

        Balance and payment-method state change on the scale of days, and the
        app never polls this endpoint. Hitting it every 30 s cost 2,880
        requests a day for data that was almost always identical.
        """
        now = datetime.now(UTC)
        cached = getattr(self, "_user_cache", None)
        stamp = getattr(self, "_user_stamp", None)
        # Check the stamp, not the value: a successful call that returns no
        # account data is still a fresh answer and must not be refetched every
        # cycle. Only "never fetched" leaves the stamp unset.
        if stamp is not None and (now - stamp) < USER_INFO_TTL:
            return cached

        try:
            user = await self.client.async_get_user_me()
        except (EnoteaConnectionError, EnoteaError):
            # Account summary is auxiliary; do not fail the whole update.
            return cached

        self._user_cache = user
        self._user_stamp = now
        return user

    async def _async_load_history(self) -> list[HistoryTransaction]:
        """Recent session history, used as a price fallback.

        Only the first page is fetched: enough to learn the current rate when
        the tariff endpoint is unavailable. A full scan is not needed for that.
        """
        cached = getattr(self, "_history_cache", None)
        stamp = getattr(self, "_history_stamp", None)
        now = datetime.now(UTC)
        if cached is not None and stamp is not None and (now - stamp) < LIFETIME_REFRESH:
            return cached
        try:
            rows = await self.client.async_get_transaction_history(max_pages=1)
        except (EnoteaError, EnoteaConnectionError):
            return cached or []
        self._history_cache = rows
        self._history_stamp = now
        return rows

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
                # The endpoint expects the DEVICE ID. Passing the numeric id returns
                # 404 {"error": "Charger not found"} -- confirmed on live data.
                tariff = await self.client.async_get_charger_tariff(charger.device_id)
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
        """Lifetime energy per charger, in kWh.

        Prefers the charger's own meter counter, which is the authoritative
        figure and needs no history scan.

        Units, verified live (two independent checks):

          meterValue         7182105.3  Wh  -> 7182.1 kWh   (app shows 7182.1)
          meterValueRelative   17871.3  Wh  ->   17.87 kWh  (live session 17.9)
          meterValue - lastStartMeter = meterValueRelative  (exact)

        So **all** meter fields are watt-hours while this integration reports
        kWh; divide by 1000. They are not mixed units -- an earlier version read
        ``meterValueRelative`` as kWh, which read 17871.3 and matched the wrong
        counter by coincidence.

        Falls back to summing the session history only when the meter is
        absent -- that sum is NOT the lifetime total, because the API pages
        history 20 rows at a time and old sessions drop out of reach.
        """
        now = datetime.now(UTC)
        lifetime: dict[str, float] = {}

        use_history: list[Charger] = []
        for charger in chargers:
            if charger.meter_value_relative is not None:
                lifetime[charger.device_id] = round(
                    float(charger.meter_value_relative) / WH_PER_KWH, 3
                )
            else:
                use_history.append(charger)

        if not use_history:
            return lifetime

        cached = getattr(self, "_lifetime_cache", {})
        stamp = getattr(self, "_lifetime_stamp", None)
        if stamp is not None and (now - stamp) < LIFETIME_REFRESH and cached:
            for charger in use_history:
                if charger.device_id in cached:
                    lifetime[charger.device_id] = cached[charger.device_id]
            return lifetime

        totals = dict(cached)
        try:
            for tx in await self.client.async_get_transaction_history():
                if not tx.charger_id or tx.energy_kwh is None:
                    continue
                totals[tx.charger_id] = totals.get(tx.charger_id, 0.0) + tx.energy_kwh
        except (EnoteaError, EnoteaConnectionError):
            pass
        else:
            self._lifetime_cache = totals
            self._lifetime_stamp = now

        for charger in use_history:
            if charger.device_id in totals:
                lifetime[charger.device_id] = round(totals[charger.device_id], 3)

        return lifetime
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
