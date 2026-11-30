"""Async client for the mygrid / Enotea API.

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


class MyGridError(Exception):
    """Base error."""


class MyGridAuthError(MyGridError):
    """Credentials rejected."""


class MyGridConnectionError(MyGridError):
    """Transport or server failure."""


class MyGridCommandError(MyGridError):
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


@dataclass(slots=True)
class LiveTransaction:
    """An in-progress charging session."""

    transaction_id: str | None
    charger_id: str | None
    socket: str | None
    start: str | None
    energy_kwh: float | None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class UserInfo:
    """Account summary, used to pre-check whether charging can be billed."""

    email: str | None = None
    billing_enabled: bool | None = None
    balance: float | None = None
    payment_method_mandatory: bool | None = None
    firstname: str | None = None
    lastname: str | None = None


class MyGridClient:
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
                    raise MyGridAuthError("Authentication rejected")
                if resp.status >= 400:
                    raise MyGridConnectionError(
                        f"HTTP {resp.status} for {path}: {text[:200]}"
                    )
                if not text:
                    return None
                try:
                    payload = await resp.json(content_type=None)
                except ValueError:
                    # Some endpoints answer with HTML on error paths.
                    raise MyGridConnectionError(
                        f"Non-JSON response for {path}: {text[:200]}"
                    ) from None
        except aiohttp.ClientError as err:
            raise MyGridConnectionError(f"Connection error: {err}") from err
        except TimeoutError as err:
            raise MyGridConnectionError("Request timed out") from err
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
                        raise MyGridAuthError(f"Login failed with HTTP {resp.status}")
                    body = await resp.json(content_type=None)
            except aiohttp.ClientError as err:
                raise MyGridConnectionError(f"Connection error: {err}") from err

            if not isinstance(body, dict) or not body.get("success"):
                error = (body or {}).get("error", "login failed")
                raise MyGridAuthError(f"Login failed: {error}")

            token = body.get("token")
            if not token:
                raise MyGridAuthError("Login succeeded but no token was returned")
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
        except MyGridConnectionError:
            # Not present for every account; absence is not an error.
            return []
        return [_parse_live(item) for item in (data or [])]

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

    async def async_get_charger_tariff(self, charger_id: int | str) -> dict[str, Any]:
        """Return the current tariff for a charger."""
        return await self._request("GET", f"/chargers/{charger_id}/tariff") or {}

    # ------------------------------------------------------------------- commands

    async def async_send_command(self, body: dict[str, Any]) -> Any:
        """POST /commands.

        The server rejects a start for billing reasons even when the socket looks
        available, so surface that distinctly rather than as a generic failure.
        """
        try:
            result = await self._request("POST", "/commands", json=body)
        except MyGridConnectionError as err:
            raise MyGridCommandError(str(err)) from err

        if isinstance(result, dict) and result.get("error"):
            raise MyGridCommandError(
                str(result["error"]), code=result.get("error")
            )
        if isinstance(result, dict) and result.get("success") is False:
            raise MyGridCommandError(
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
    )


def _parse_live(raw: dict[str, Any]) -> LiveTransaction:
    return LiveTransaction(
        transaction_id=raw.get("transactionId"),
        charger_id=raw.get("chargerId") or raw.get("assetDeviceId"),
        socket=raw.get("socket") or raw.get("socketName"),
        start=raw.get("start"),
        energy_kwh=raw.get("consumptionKWH"),
        raw=raw,
    )
