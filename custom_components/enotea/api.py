"""Async client for the enotea / Enotea API.

Endpoint and payload details here were derived from the app's Hermes bytecode and
the vendor's published OpenAPI specs. Where the two disagree, the bytecode wins --
it is what the shipped app actually calls. See the repo's API-NOTES.md.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from .const import (
    CMD_SET_CABLE_LOCK,
    CMD_START_CHARGING,
    CMD_STOP_CHARGING,
    DEFAULT_BASE_URL,
    ERR_NO_PAYMENT_METHOD,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = 30


class EnoteaError(Exception):
    """Base error."""


class EnoteaAuthError(EnoteaError):
    """Credentials rejected."""


class EnoteaConnectionError(EnoteaError):
    """Transport or server failure."""


class EnoteaCommandError(EnoteaError):
    """A command was refused by the server."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code

    @property
    def is_payment_problem(self) -> bool:
        """True when the charge was refused for billing reasons."""
        return self.code == ERR_NO_PAYMENT_METHOD


@dataclass(slots=True)
class Socket:
    """One charging socket on a charger."""

    socket_id: int
    name: str
    status: str
    last_reported_status: str | None = None
    status_report: int | None = None
    max_power: int | None = None
    type: str | None = None
    outlet: str | None = None


@dataclass(slots=True)
class Charger:
    """A charging station."""

    id: int
    device_id: str
    name: str
    status: str
    active_connection: bool
    sockets: list[Socket] = field(default_factory=list)
    charger_status: str | None = None
    last_seen: str | None = None
    power_active_import: float | None = None
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    firmware_version: str | None = None
    address: str | None = None
    # Meter totals in kWh-equivalent raw units. Verified live:
    # meterValue 7182105.3, meterValueRelative 17871.3 (kWh since commissioning),
    # lastStartMeter 7164234.0. The relative value is the useful lifetime counter.
    meter_value: float | None = None
    meter_value_relative: float | None = None
    last_start_meter: float | None = None
    sitename: str | None = None
    parking_spot: str | None = None


@dataclass(slots=True)
class LiveTransaction:
    """An in-progress charging session.

    Real payload (verified live) uses ``socketId`` (int) for the socket and
    ``assetDeviceId`` for the charger, plus ``consumptionKWH`` and a
    ``start`` in ISO form. The previously assumed ``socket`` name field does
    not exist, which is why session energy always read Unknown.
    """

    transaction_id: str | None
    charger_id: str | None
    socket_id: int | None
    socket_name: str | None
    start: str | None
    energy_kwh: float | None
    power_w: float | None = None
    cost: float | None = None
    currency: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class HistoryTransaction:
    """A completed charging session from /transactions/history."""

    transaction_id: str | None
    charger_id: str | None
    start: str | None
    energy_kwh: float | None
    cost: float | None
    currency: str | None
    price_per_unit_energy: float | None = None


@dataclass(slots=True)
class PriceElement:
    """One priced component of a tariff (energy, session fee, ...)."""

    type: str | None
    price: float | None
    price_unit: str | None
    tax: float | None


@dataclass(slots=True)
class Tariff:
    """A tariff as returned by /chargers/{id}/tariff.

    The response carries TWO tariffs:

      {
        "currentPrice": 0.52, "currency": "CHF",
        "tariffs":  {"priceElements": [...]},   # the tariff in force NOW
        "upcoming": {"tariffs": {"priceElements": [...]},   # the NEXT tariff
                     "validFrom": "01.01.2027",
                     "validTo":   "31.12.2027"}
      }

    The app renders a Current / Upcoming toggle from exactly these two
    (``prices:current`` and ``prices:upcoming`` i18n keys). The top level is the
    current tariff; ``upcoming`` is the successor that takes effect on its
    ``validFrom``.

    The published OpenAPI spec documents only ``tariffs`` and omits ``upcoming``.
    """

    current_price: float | None = None
    currency: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    price_elements: list[PriceElement] = field(default_factory=list)
    #: The tariff that will take effect next, if the server announces one.
    upcoming_valid_from: str | None = None
    upcoming_valid_to: str | None = None
    upcoming_energy_price: float | None = None

    @property
    def energy_price_per_kwh(self) -> float | None:
        """Current price per kWh including tax."""
        return _energy_price(self.price_elements)

    @property
    def session_fee(self) -> float | None:
        """Flat per-session fee, if present."""
        for el in self.price_elements:
            if (el.type or "").lower() in ("session", "flat"):
                return _gross(el.price, el.tax)
        return None


@dataclass(slots=True)
class UserInfo:
    """Account summary, used to pre-check whether charging can be billed."""

    email: str | None = None
    billing_enabled: bool | None = None
    balance: float | None = None
    payment_method_mandatory: bool | None = None
    firstname: str | None = None
    lastname: str | None = None


class EnoteaClient:
    """Minimal async client covering the endpoints the integration needs."""

    def __init__(
        self,
        email: str,
        password: str,
        base_url: str | None = None,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._email = email
        self._password = password
        self._base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self._session = session
        self._owns_session = session is None
        self._token: str | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ plumbing

    @property
    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
            )
        return self._session

    async def async_close(self) -> None:
        """Close the owned session."""
        if self._owns_session and self._session and not self._session.closed:
            await self._session.close()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        _retry: bool = True,
    ) -> Any:
        session = await self._ensure_session()
        url = f"{self._base_url}{path}"
        try:
            async with session.request(
                method, url, headers=self._headers, json=json, params=params
            ) as resp:
                text = await resp.text()
                if resp.status == 401:
                    # Token expired. The API has no refresh token; re-login once.
                    if _retry:
                        await self.async_login()
                        return await self._request(
                            method, path, json=json, params=params, _retry=False
                        )
                    raise EnoteaAuthError("Authentication rejected")
                if resp.status >= 400:
                    raise EnoteaConnectionError(
                        f"HTTP {resp.status} for {path}: {text[:200]}"
                    )
                if not text:
                    return None
                try:
                    payload = await resp.json(content_type=None)
                except ValueError:
                    # Some endpoints answer with HTML on error paths.
                    raise EnoteaConnectionError(
                        f"Non-JSON response for {path}: {text[:200]}"
                    ) from None
        except aiohttp.ClientError as err:
            raise EnoteaConnectionError(f"Connection error: {err}") from err
        except TimeoutError as err:
            raise EnoteaConnectionError("Request timed out") from err
        return payload

    # ---------------------------------------------------------------------- auth

    async def async_login(self) -> None:
        """Authenticate and store the bearer token.

        Note: this endpoint answers HTTP 200 even when the login fails, with
        {"success": false, "error": "..."} in the body. Checking the status code
        alone would treat a bad password as success.
        """
        async with self._lock:
            session = await self._ensure_session()
            url = f"{self._base_url}/auth/login"
            try:
                async with session.post(
                    url,
                    json={"email": self._email, "password": self._password},
                    headers={"Accept": "application/json"},
                ) as resp:
                    if resp.status >= 400:
                        raise EnoteaAuthError(f"Login failed with HTTP {resp.status}")
                    body = await resp.json(content_type=None)
            except aiohttp.ClientError as err:
                raise EnoteaConnectionError(f"Connection error: {err}") from err

            if not isinstance(body, dict) or not body.get("success"):
                error = (body or {}).get("error", "login failed")
                raise EnoteaAuthError(f"Login failed: {error}")

            token = body.get("token")
            if not token:
                raise EnoteaAuthError("Login succeeded but no token was returned")
            self._token = token
            _LOGGER.debug("Authenticated as %s", self._email)

    # --------------------------------------------------------------------- reads

    async def async_get_chargers(self) -> list[Charger]:
        """Return every charger the account can see, with socket state."""
        data = await self._request("GET", "/chargers")
        return [_parse_charger(item) for item in (data or [])]

    async def async_get_live_transactions(self) -> list[LiveTransaction]:
        """Return in-progress charging sessions."""
        try:
            data = await self._request("GET", "/transactions/live")
        except EnoteaConnectionError:
            # Not present for every account; absence is not an error.
            return []
        return [_parse_live(item) for item in (data or [])]

    async def async_get_transaction_history(
        self, max_pages: int = 50
    ) -> list[HistoryTransaction]:
        """Return completed sessions.

        The app uses an infinite query here, so the endpoint paginates. The
        response is either a bare list or wrapped in a data envelope; both are
        handled.
        """
        out: list[HistoryTransaction] = []
        for page in range(1, max_pages + 1):
            try:
                payload = await self._request(
                    "GET", "/transactions/history", params={"page": page}
                )
            except EnoteaConnectionError:
                break

            if isinstance(payload, dict):
                items = payload.get("data") or payload.get("results") or []
                has_more = bool(payload.get("has_more") or payload.get("next"))
            else:
                items = payload or []
                has_more = False

            if not isinstance(items, list) or not items:
                break

            for item in items:
                if not isinstance(item, dict):
                    continue
                out.append(
                    HistoryTransaction(
                        transaction_id=item.get("transactionId"),
                        charger_id=item.get("chargerId")
                        or item.get("assetDeviceId"),
                        start=item.get("start"),
                        energy_kwh=item.get("consumptionKWH"),
                        cost=item.get("costNet"),
                        currency=item.get("currency"),
                        price_per_unit_energy=item.get("pricePerUnitEnergy"),
                    )
                )

            if not has_more:
                break
        return out

    async def async_get_user_me(self) -> UserInfo:
        """Return the account summary (billing state matters before charging)."""
        data = await self._request("GET", "/users/me") or {}
        return UserInfo(
            email=data.get("email"),
            billing_enabled=data.get("billingEnabled"),
            balance=data.get("balance"),
            payment_method_mandatory=data.get("paymentMethodMandatory"),
            firstname=data.get("firstname"),
            lastname=data.get("lastname"),
        )

    async def async_get_charger_tariff(self, charger_id: int | str) -> Tariff | None:
        """Return the tariff for a charger."""
        raw = await self._request("GET", f"/chargers/{charger_id}/tariff")
        return _parse_tariff(raw) if raw else None

    # ------------------------------------------------------------------- commands

    async def async_send_command(self, body: dict[str, Any]) -> Any:
        """POST /commands.

        The server rejects a start for billing reasons even when the socket looks
        available, so surface that distinctly rather than as a generic failure.
        """
        try:
            result = await self._request("POST", "/commands", json=body)
        except EnoteaConnectionError as err:
            raise EnoteaCommandError(str(err)) from err

        if isinstance(result, dict) and result.get("error"):
            raise EnoteaCommandError(
                str(result["error"]), code=result.get("error")
            )
        if isinstance(result, dict) and result.get("success") is False:
            raise EnoteaCommandError(
                str(result.get("error", "command refused")),
                code=result.get("error"),
            )
        return result

    async def async_start_charging(self, charger: Charger, socket: Socket) -> Any:
        """Start a charging session.

        Field rules, taken from the app's bytecode:
          * chargerId is the charger's deviceId, not the numeric id
          * socketId is sent as a string
        """
        return await self.async_send_command(
            {
                "type": CMD_START_CHARGING,
                "chargerId": charger.device_id,
                "socketId": str(socket.socket_id),
            }
        )

    async def async_stop_charging(self, charger: Charger, socket: Socket) -> Any:
        """Stop a charging session."""
        return await self.async_send_command(
            {
                "type": CMD_STOP_CHARGING,
                "chargerId": charger.device_id,
                "socketId": str(socket.socket_id),
            }
        )

    async def async_set_cable_lock(self, charger: Charger, locked: bool) -> Any:
        """Lock or unlock the cable.

        This command is charger-scoped: the app sends a boolean `value` and no
        socketId, unlike the two charging commands.
        """
        return await self.async_send_command(
            {
                "type": CMD_SET_CABLE_LOCK,
                "chargerId": charger.device_id,
                "value": bool(locked),
            }
        )


# ----------------------------------------------------------------------- parsers


def _parse_socket(raw: dict[str, Any]) -> Socket:
    return Socket(
        socket_id=int(raw.get("socketId") or 0),
        name=str(raw.get("name") or raw.get("socketId") or ""),
        status=str(raw.get("status") or "Unknown"),
        last_reported_status=raw.get("lastReportedStatus"),
        status_report=raw.get("statusReport"),
        max_power=raw.get("maxPower"),
        type=raw.get("type"),
        outlet=raw.get("outlet"),
    )


def _parse_charger(raw: dict[str, Any]) -> Charger:
    location = raw.get("locationInfo") or {}
    address = " ".join(
        str(part)
        for part in (
            location.get("streetAddress"),
            location.get("streetNumber"),
            location.get("postalNumber"),
            location.get("city"),
        )
        if part
    )
    return Charger(
        id=int(raw.get("id") or 0),
        device_id=str(raw.get("deviceId") or ""),
        name=str(raw.get("name") or raw.get("deviceId") or ""),
        status=str(raw.get("status") or "Unknown"),
        active_connection=bool(raw.get("activeConnection")),
        sockets=[_parse_socket(s) for s in (raw.get("sockets") or [])],
        charger_status=raw.get("chargerStatus"),
        last_seen=raw.get("lastSeen"),
        power_active_import=raw.get("powerActiveImport"),
        manufacturer=raw.get("manufacturer"),
        model=raw.get("chargerModel"),
        serial_number=raw.get("serialNumber"),
        firmware_version=raw.get("firmwareVersion"),
        address=address or None,
        meter_value=raw.get("meterValue"),
        meter_value_relative=raw.get("meterValueRelative"),
        last_start_meter=raw.get("lastStartMeter"),
        sitename=raw.get("sitename"),
        parking_spot=raw.get("parkingSpot"),
    )


def _parse_price_element(raw: dict[str, Any]) -> PriceElement:
    return PriceElement(
        type=raw.get("type"),
        price=raw.get("price"),
        price_unit=raw.get("priceUnit") or raw.get("price_unit"),
        tax=raw.get("tax"),
    )


def _gross(price: float | None, tax: float | None) -> float | None:
    """Return a price that is already VAT-inclusive.

    Despite the field name, the tariff's ``price`` / ``currentPrice`` values are
    **gross** (VAT included) and ``tax`` is informational. Verified against real
    billed sessions on a live account:

      consumptionKWH x 0.36 == totalCostInclVat
        18.3 x 0.36 = 6.588  -> billed 6.57
        19.3 x 0.36 = 6.948  -> billed 6.97
        30.8 x 0.36 = 11.088 -> billed 11.09

    and the tariff's own ``priceDisplay`` reads "0.36 CHF/kWh". Applying
    ``price * (1 + tax/100)`` produced 0.3892, which matches no invoice: it adds
    VAT a second time. ``tax`` is kept for display only.
    """
    if price is None:
        return None
    return round(price, 4)


def _energy_price(elements: list[PriceElement]) -> float | None:
    """Return the energy price from a price-element list.

    ``type`` is not a bare "Energy": the live payload says **"Energy (Grid)"**,
    so an equality test never matched and the price sensor reported unknown.
    An earlier fallback to the live transaction's ``pricePerUnitEnergy`` (also
    0.36) hid this completely -- the number looked right for the wrong reason.
    Match by prefix, and prefer the grid element when several are present.
    """
    energy = [
        el
        for el in elements
        if (el.type or "").strip().lower().startswith("energy")
    ]
    for el in energy:
        if "grid" in (el.type or "").lower():
            return _gross(el.price, el.tax)
    if energy:
        return _gross(energy[0].price, energy[0].tax)
    return None


def _energy_element(elements: list[PriceElement]) -> PriceElement | None:
    """Pick the element that carries the per-kWh price, mirroring _energy_price."""
    energy = [
        el
        for el in elements
        if (el.type or "").strip().lower().startswith("energy")
    ]
    for el in energy:
        if "grid" in (el.type or "").lower():
            return el
    return energy[0] if energy else None


def _first_present(node: dict[str, Any], *keys: str) -> Any:
    """Return the first key that is present and not None.

    The tariff payload is inconsistent about date keys: the published schema
    types ``validFrom``/``validTo`` as unix integers, while some responses carry
    preformatted ``DD.MM.YYYY`` strings. Callers handle both, so this only
    normalises "absent" to None instead of inventing a value.
    """
    for key in keys:
        value = node.get(key)
        if value is not None:
            return value
    return None


def _parse_tariff(raw: dict[str, Any]) -> Tariff | None:
    """Parse the tariff payload.

    Top level is the tariff in force now; ``upcoming`` is the next one. The
    published spec puts price elements under ``tariffs``; tolerate a bare
    ``priceElements`` as well.
    """
    if not isinstance(raw, dict):
        return None

    def elements_of(node: Any) -> list[PriceElement]:
        if not isinstance(node, dict):
            return []
        costs = node.get("tariffs") or node.get("tarrifs") or node
        raw_elements = costs.get("priceElements") or []
        return [
            _parse_price_element(el)
            for el in raw_elements
            if isinstance(el, dict)
        ]

    current_elements = elements_of(raw)
    upcoming_raw = raw.get("upcoming")
    upcoming_elements = elements_of(upcoming_raw)

    # Currency lives on the nested ``tariffs`` object in the live payload; the
    # top-level ``currency`` is present too, but on some responses only the
    # nested one carries a value. Fall back in that order.
    nested = raw.get("tariffs") or raw.get("tarrifs") or {}
    currency = raw.get("currency")
    if not currency and isinstance(nested, dict):
        currency = nested.get("currency") or (upcoming_raw or {}).get("currency") \
            if isinstance(upcoming_raw, dict) else nested.get("currency")

    # ``upcoming`` is present-but-null on a live account whose tariff has no
    # successor, so "no upcoming" is the ordinary state, not a parse failure.
    return Tariff(
        current_price=raw.get("currentPrice") or (
            nested.get("currentPrice") if isinstance(nested, dict) else None
        ),
        currency=currency,
        valid_from=raw.get("validFrom"),
        valid_to=raw.get("validTo"),
        price_elements=current_elements,
        upcoming_valid_from=_first_present(
            (upcoming_raw or {}) if isinstance(upcoming_raw, dict) else {},
            "validFrom",
        ),
        upcoming_valid_to=_first_present(
            (upcoming_raw or {}) if isinstance(upcoming_raw, dict) else {},
            "validTo",
        ),
        upcoming_energy_price=_energy_price(upcoming_elements),
    )


def _parse_live(raw: dict[str, Any]) -> LiveTransaction:
    power = raw.get("power")
    try:
        power_w = float(power) if power not in (None, "") else None
    except (TypeError, ValueError):
        power_w = None
    return LiveTransaction(
        transaction_id=raw.get("transactionId"),
        charger_id=raw.get("chargerId") or raw.get("assetDeviceId"),
        socket_id=raw.get("socketId"),
        socket_name=raw.get("socketName"),
        start=raw.get("start"),
        energy_kwh=raw.get("consumptionKWH"),
        power_w=power_w,
        cost=raw.get("costNet"),
        currency=raw.get("currency"),
        raw=raw,
    )
