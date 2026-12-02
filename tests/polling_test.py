"""Polling cadence tests: which endpoints are hit on each cycle, and how often.

Run with: python3 tests/polling_test.py

Why this exists: the coordinator used to call /chargers, /transactions/live and
/users/me every 30 s -- 8,640 requests a day -- while the app itself never polls
the latter two at all (disassembly of index.android.bundle: no pollingInterval on
any useGetLiveTransactionsQuery or useGetUserMeQuery call site).

Request counts are the assertion. A cadence bug does not throw; it just spends
money and rate limit quietly, so nothing else would catch it.
"""

from __future__ import annotations

import asyncio
import sys
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components"))


def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


class _FakeCoordinator:
    def __init__(self, hass=None, logger=None, **kwargs):
        self.hass = hass
        self.data = None

    def __class_getitem__(cls, item):
        return cls


_ha = _stub("homeassistant")
_ha.__path__ = []
_stub("homeassistant.config_entries", ConfigEntry=object, ConfigFlowResult=dict)
_stub("homeassistant.const", CONF_EMAIL="email", CONF_PASSWORD="password")
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_stub(
    "homeassistant.helpers.update_coordinator",
    DataUpdateCoordinator=_FakeCoordinator,
    UpdateFailed=type("UpdateFailed", (Exception,), {}),
)

if "aiohttp" not in sys.modules:
    aio = _stub("aiohttp")
    aio.ClientError = type("ClientError", (Exception,), {})
    aio.ClientTimeout = lambda **kw: None
    aio.ClientSession = lambda **kw: None

pkg = types.ModuleType("enotea")
pkg.__path__ = [str(ROOT / "custom_components" / "enotea")]
sys.modules["enotea"] = pkg


def _load(name):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        f"enotea.{name}", ROOT / "custom_components" / "enotea" / f"{name}.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"enotea.{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


const_mod = _load("const")
sys.modules["enotea.const"] = const_mod
api_mod = _load("api")
sys.modules["enotea.api"] = api_mod
coord_mod = _load("coordinator")

CHARGER = {
    "id": 1904,
    "deviceId": "ECJBP9ST",
    "name": "Aarburg",
    "type": "Charger",
    "activeConnection": True,
    "meterValue": 7182105.317318603,
    "meterValueRelative": 17871.317318603396,
    "lastStartMeter": 7164234.0,
    "sockets": [{"id": 1481, "socketId": 1, "name": "CP1", "status": "Available"}],
}

LIVE = {
    "transactionId": "1531674544",
    "chargerId": "ECJBP9ST",
    "socketId": 1,
    "consumptionKWH": 17.9,
    "pricePerUnitEnergy": 0.36,
    "power": "11.4",
    "currency": "CHF",
}


class _CountingClient:
    """Counts calls so the test can assert request volume, not just shape."""

    def __init__(self):
        self.calls = {"chargers": 0, "live": 0, "user": 0, "tariff": 0, "history": 0}
        self.live_rows = []

    async def async_get_chargers(self):
        self.calls["chargers"] += 1
        return [api_mod._parse_charger(CHARGER)]

    async def async_get_live_transactions(self):
        self.calls["live"] += 1
        return [api_mod._parse_live(r) for r in self.live_rows]

    async def async_get_user_me(self):
        self.calls["user"] += 1

    async def async_get_charger_tariff(self, device_id):
        self.calls["tariff"] += 1

    async def async_get_transaction_history(self, max_pages=1):
        self.calls["history"] += 1
        return []


class _Clock:
    """Advanceable clock, injected into coordinator.datetime.

    Without this the test loop runs far faster than real time and every TTL
    appears fresh, which would assert nothing. Driving time explicitly is what
    makes "how many calls per N minutes" true rather than accidental.
    """

    def __init__(self):
        self._t = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)

    def advance(self, seconds):
        self._t = self._t + timedelta(seconds=seconds)

    # the coordinator calls datetime.now(UTC)
    def now(self, tz=None):
        return self._t if tz is None else self._t.astimezone(tz)

    @staticmethod
    def fromtimestamp(ts, tz=None):
        return datetime.fromtimestamp(ts, tz)


def _fresh(client: _CountingClient):
    c = coord_mod.EnoteaCoordinator.__new__(coord_mod.EnoteaCoordinator)
    c.client = client
    c.data = None
    c.update_interval = None
    return c


async def main() -> int:
    clock = _Clock()
    coord_mod.datetime = clock  # type: ignore[assignment]

    # ---- 1. /users/me must not be fetched every cycle ------------------------
    client = _CountingClient()
    coord = _fresh(client)

    for _ in range(10):
        await coord._async_load_live_transactions()
        await coord._async_load_user()
        clock.advance(30)  # one coordinator cycle

    print(f"10 cycles: live={client.calls['live']} user={client.calls['user']}")
    assert client.calls["user"] == 1, (
        f"/users/me called {client.calls['user']}x over 10 cycles, expected 1"
    )

    # ---- 2. /transactions/live must follow EVERY cycle, idle or not ----------
    # It is the only source of live power and session energy, so it is never
    # cached away: a session started in the app has to appear within one cycle.
    assert client.calls["live"] == 10, (
        f"live endpoint polled {client.calls['live']}x over 10 cycles; "
        "it must follow every cycle regardless of whether a session is running"
    )
    assert client.calls["user"] == 1, f"/users/me called {client.calls['user']}x, expected 1"

    # ---- 3. an active session behaves identically (no special casing) --------
    client2 = _CountingClient()
    client2.live_rows = [LIVE]
    coord2 = _fresh(client2)
    for _ in range(10):
        await coord2._async_load_live_transactions()
        clock.advance(30)
    print(f"10 cycles, session active: live={client2.calls['live']}")
    assert client2.calls["live"] == 10, client2.calls["live"]

    # ---- 3. the cadence constants say what the docs claim -------------------
    S = const_mod
    assert S.DEFAULT_SCAN_INTERVAL == timedelta(seconds=30), S.DEFAULT_SCAN_INTERVAL
    assert S.USER_INFO_TTL == timedelta(minutes=15), S.USER_INFO_TTL
    assert S.LIVE_SESSION_INTERVAL == S.DEFAULT_SCAN_INTERVAL, (
        "/transactions/live must refresh on the same cycle as /chargers"
    )
    assert S.USER_INFO_TTL > S.LIVE_SESSION_INTERVAL

    # ---- 4. request-volume arithmetic --------------------------------------
    cycles_per_day = int(86400 / S.DEFAULT_SCAN_INTERVAL.total_seconds())
    before = cycles_per_day * 3
    after = cycles_per_day * 2 + int(86400 / S.USER_INFO_TTL.total_seconds())
    print()
    print(f"cycles/day             = {cycles_per_day}")
    print(f"before (3 calls/cycle)  = {before:,} requests/day")
    print(f"after  (2/cycle + /users/me on its TTL) = {after:,} requests/day")
    assert after < before, (before, after)

    print("\nALL POLLING TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
