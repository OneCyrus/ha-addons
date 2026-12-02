"""Smoke tests for the enotea client against a mocked HTTP layer.

Run with:  python3 tests/smoke_test.py
No Home Assistant install required; this exercises api.py and coordinator helpers
by stubbing aiohttp.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components"))

# ---- stub aiohttp so api.py imports without the real dependency -------------
if "aiohttp" not in sys.modules:
    aio = types.ModuleType("aiohttp")

    class ClientError(Exception):
        pass

    class ClientTimeout:
        def __init__(self, total=None):
            self.total = total

    class ClientSession:
        def __init__(self, *a, **kw):
            self.closed = False

        async def close(self):
            self.closed = True

    aio.ClientError = ClientError
    aio.ClientTimeout = ClientTimeout
    aio.ClientSession = ClientSession
    sys.modules["aiohttp"] = aio

# ---- stub the Home Assistant modules api.py / const.py touch ---------------
def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod


_ha = types.ModuleType("homeassistant")
sys.modules.setdefault("homeassistant", _ha)

FIXTURES = {
    "/auth/login": {"success": True, "token": "test.jwt.token"},
    "/chargers": [
        {
            "id": 16,
            "deviceId": "zpr211487",
            "name": "Schwaresterstr. 7 - PP 05",
            "status": "Charging",
            "chargerStatus": "Charging",
            "activeConnection": True,
            "powerActiveImport": 7400,
            "manufacturer": "Zaptec",
            "chargerModel": "ZAPTEC PRO",
            "serialNumber": "ZPR211487",
            "firmwareVersion": "4.5.2.9",
            "meterValue": 7182105.317318603,
            "meterValueRelative": 17871.317318603396,
            "lastStartMeter": 7164234.0,
            "locationInfo": {
                "streetAddress": "Schwaresterstrasse",
                "streetNumber": "7d",
                "postalNumber": "5604",
                "city": "Hendschiken",
            },
            "sockets": [
                {
                    "socketId": 1,
                    "name": "LP1",
                    "status": "Charging",
                    "lastReportedStatus": "Preparing",
                    "statusReport": 1726423141,
                    "maxPower": 11000,
                    "type": "Type2 (AC)",
                    "outlet": "socket",
                }
            ],
        },
        {
            "id": 38,
            "deviceId": "33B01K10V",
            "name": "Defa Demo",
            "status": "Available",
            "activeConnection": False,
            "sockets": [
                {
                    "socketId": 101,
                    "name": "1",
                    "status": "Available",
                    "statusReport": 1,  # very old
                    "maxPower": 22000,
                }
            ],
        },
    ],
    "/transactions/live": [
        {
            # Real shape: socketId is an INT, there is no "socket" name field.
            "id": 73343,
            "socket": 1481,
            "socketId": 1,
            "start": "2026-12-02T18:23:46",
            "consumptionKWH": 17.9,
            "pricePerUnitEnergy": 0.36,
            "power": "11.4",
            "currency": "CHF",
            "costNet": 6.43,
            "transactionId": "1531674544",
            "chargerId": "zpr211487",
            "assetDeviceId": "zpr211487",
        }
    ],
    "/chargers/16/tariff": {
        "currentPrice": 0.52,
        "currency": "CHF",
        "tariffs": {
            "currency": "CHF",
            "priceElements": [
                {"type": "Energy", "price": 0.48, "priceUnit": "/kWh", "tax": 8.1},
                {"type": "Session", "price": 1.5, "priceUnit": "/Session", "tax": 8.1},
            ],
        },
        "upcoming": {
            "tariffs": {
                "currency": "CHF",
                "priceElements": [
                    {"type": "Energy", "price": 0.52, "priceUnit": "/kWh", "tax": 8.1},
                ],
            },
            "validFrom": "01.01.2027",
            "validTo": "31.12.2027",
        },
    },
    "/transactions/history": [
        {"transactionId": "1", "chargerId": "zpr211487", "consumptionKWH": 10.5, "costNet": 5.4, "currency": "CHF", "start": "01.11.2026 10:00", "pricePerUnitEnergy": 0.36},
        {"transactionId": "2", "chargerId": "zpr211487", "consumptionKWH": 4.5, "costNet": 2.3, "currency": "CHF", "start": "02.11.2026 10:00"},
        {"transactionId": "3", "chargerId": "33B01K10V", "consumptionKWH": 3.0, "costNet": 1.5, "currency": "CHF", "start": "03.11.2026 10:00"},
    ],
    "/users/me": {
        "email": "me@example.ch",
        "billingEnabled": True,
        "balance": 12.4,
        "paymentMethodMandatory": False,
        "firstname": "Me",
        "lastname": "Example",
    },
}

POSTED: list[tuple[str, dict]] = []
REQUESTED: list[str] = []


class FakeResponse:
    def __init__(self, status: int, payload):
        self.status = status
        self._payload = payload

    async def text(self):
        return json.dumps(self._payload) if not isinstance(self._payload, str) else self._payload

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    closed = False

    def request(self, method, url, headers=None, json=None, params=None):
        REQUESTED.append(url)
        path = url.split("/api", 1)[-1]
        if method == "POST":
            if path == "/auth/login":
                return FakeResponse(200, FIXTURES["/auth/login"])
            POSTED.append((path, json))
            if path == "/commands" and json and json.get("type") == "START_CHARGING":
                if json.get("chargerId") == "noPayment":
                    return FakeResponse(200, {"success": False, "error": "NO_PAYMENT_METHOD"})
                return FakeResponse(200, {"success": True})
            return FakeResponse(200, {"success": True})
        if path in FIXTURES:
            return FakeResponse(200, FIXTURES[path])
        # tariff is keyed by numeric id in the fixture; serve it for any id so the
        # test can assert which URL was used.
        if path.endswith("/tariff"):
            for key, value in FIXTURES.items():
                if key.endswith("/tariff"):
                    return FakeResponse(200, value)
        return FakeResponse(404, {"error": "not found"})

    def post(self, url, json=None, headers=None):
        return self.request("POST", url, headers=headers, json=json)

    async def close(self):
        self.closed = True


def check_base_url() -> None:
    """The API host must never be rewritten by a rename.

    A blind mygrid->enotea rename once produced "backoffice.enotea.services",
    which does not exist, and the integration failed with cannot_connect at
    setup. Pin the host explicitly.
    """
    src = (ROOT / "custom_components" / "enotea" / "const.py").read_text()
    ns: dict = {}
    for line in src.splitlines():
        if line.startswith("DEFAULT_BASE_URL"):
            exec(line, ns)  # noqa: S102 - test-only, our own constant
            break
    url = ns.get("DEFAULT_BASE_URL")
    assert url is not None, "DEFAULT_BASE_URL not found"
    assert url == "https://backoffice.mygrid.services/api", url
    assert "enotea.services" not in url, f"renamed host leaked into the URL: {url}"


async def main() -> int:
    import importlib.util

    def load(name):
        spec = importlib.util.spec_from_file_location(
            f"enotea.{name}", ROOT / "custom_components" / "enotea" / f"{name}.py"
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"enotea.{name}"] = mod
        spec.loader.exec_module(mod)
        return mod

    # const and api import as ``from .const import ...``; give them a parent
    pkg = types.ModuleType("enotea")
    pkg.__path__ = [str(ROOT / "custom_components" / "enotea")]
    sys.modules["enotea"] = pkg
    const_mod = load("const")
    sys.modules["enotea.const"] = const_mod
    api_mod = load("api")
    EnoteaClient = api_mod.EnoteaClient
    EnoteaCommandError = api_mod.EnoteaCommandError
    EnoteaAuthError = api_mod.EnoteaAuthError
    Charger = api_mod.Charger
    STATUS_OFFLINE = const_mod.STATUS_OFFLINE

    client = EnoteaClient("me@example.ch", "secret", session=FakeSession())
    await client.async_login()
    assert client._token == "test.jwt.token", "token not stored"

    chargers = await client.async_get_chargers()
    assert len(chargers) == 2
    c = chargers[0]
    assert c.device_id == "zpr211487"
    assert c.name == "Schwaresterstr. 7 - PP 05"
    assert c.address == "Schwaresterstrasse 7d 5604 Hendschiken", c.address
    assert len(c.sockets) == 1
    s = c.sockets[0]
    assert s.socket_id == 1 and s.status == "Charging" and s.max_power == 11000

    live = await client.async_get_live_transactions()
    assert len(live) == 1 and live[0].energy_kwh == 17.9, live

    user = await client.async_get_user_me()
    assert user.billing_enabled is True and user.balance == 12.4

    # --- regressions found against the real API payloads ---
    # live socket is an int; session-energy matching must use socketId
    assert live[0].socket_id == 1, live[0].socket_id
    assert isinstance(live[0].socket_id, int), type(live[0].socket_id)
    assert live[0].energy_kwh == 17.9
    assert live[0].power_w == 11.4

    # meter is the lifetime counter, not a history sum
    assert c.meter_value_relative == 17871.317318603396, c.meter_value_relative

    # --- unit regression: the meter counters are WATT-hours, sensors report kWh ---
    # Asserting the raw field above is what let the 1000x bug through. Assert the
    # number that actually reaches the sensor instead.
    from enotea.const import WH_PER_KWH

    assert WH_PER_KWH == 1000.0
    # 7182105.3 Wh is the app's 7182.1 kWh absolute counter
    assert round(c.meter_value / WH_PER_KWH, 1) == 7182.1, c.meter_value / WH_PER_KWH
    # meterValueRelative is the counter since the session started, also Wh:
    # 17871.3 Wh -> 17.87 kWh, which is the live transaction's consumptionKWH (17.9)
    session_kwh = round(c.meter_value_relative / WH_PER_KWH, 3)
    assert session_kwh == 17.871, session_kwh
    assert abs(session_kwh - 17.9) < 0.05, session_kwh
    # and it is exactly meterValue minus lastStartMeter, so no mixed units
    assert abs((c.meter_value - c.last_start_meter) - c.meter_value_relative) < 1e-6

    # tariff is requested by deviceId, never the numeric id (which 404s live)
    await client.async_get_charger_tariff("zpr211487")
    tariff_calls = [u for u in REQUESTED if "/tariff" in u]
    assert tariff_calls, "tariff never requested"
    assert "zpr211487" in tariff_calls[-1], tariff_calls[-1]
    assert "/chargers/16/tariff" not in "".join(tariff_calls), tariff_calls


    # tariff: top level is the CURRENT tariff, "upcoming" is the next one
    tariff = await client.async_get_charger_tariff(16)
    assert tariff is not None
    # current: 2 elements, energy 0.48 * 1.081
    assert len(tariff.price_elements) == 2, len(tariff.price_elements)
    assert tariff.energy_price_per_kwh == 0.5189, tariff.energy_price_per_kwh
    assert tariff.session_fee == 1.6215, tariff.session_fee
    assert tariff.currency == "CHF"
    # upcoming: a DIFFERENT price, not the current one
    assert tariff.upcoming_energy_price == 0.5621, tariff.upcoming_energy_price
    assert tariff.upcoming_valid_from == "01.01.2027"
    assert tariff.upcoming_valid_to == "31.12.2027"

    # the date sensor must turn that into a real date
    # sensor.py needs the HA sensor/binary stubs; test the helper directly
    from datetime import date as _date

    _src = (ROOT / "custom_components" / "enotea" / "sensor.py").read_text()
    _fn = _src[_src.index("def _parse_api_date"):]
    _fn = _fn[:_fn.index("\n\n\n")]
    _ns: dict = {"datetime": __import__("datetime").datetime, "date": _date,
                 "_API_DATE_FORMATS": ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y")}
    exec(_fn, _ns)  # noqa: S102 - test-only, our own source
    _parse_api_date = _ns["_parse_api_date"]

    assert _parse_api_date("01.01.2027") == _date(2027, 1, 1)
    assert _parse_api_date("2027-01-01") == _date(2027, 1, 1)
    assert _parse_api_date(None) is None
    assert _parse_api_date("") is None
    assert _parse_api_date("not a date") is None
    assert _parse_api_date(" 31.12.2027 ") == _date(2027, 12, 31)

    # history: totals per charger
    hist = await client.async_get_transaction_history()
    assert len(hist) == 3, len(hist)
    totals = {}
    for tx in hist:
        totals[tx.charger_id] = totals.get(tx.charger_id, 0.0) + (tx.energy_kwh or 0)
    assert totals["zpr211487"] == 15.0, totals
    assert totals["33B01K10V"] == 3.0, totals

    # history rows carry the billing rate, used as the price fallback when the
    # tariff endpoint is unavailable (it 404s for this account)
    assert hist[0].price_per_unit_energy == 0.36, hist[0].price_per_unit_energy

    # start command: deviceId + string socketId
    await client.async_start_charging(c, s)
    path, body = POSTED[-1]
    assert path == "/commands"
    assert body == {
        "type": "START_CHARGING",
        "chargerId": "zpr211487",
        "socketId": "1",
    }, body
    assert isinstance(body["socketId"], str), "socketId must be a string"

    # stop command
    await client.async_stop_charging(c, s)
    assert POSTED[-1][1]["type"] == "STOP_CHARGING"

    # cable lock: boolean value, no socketId
    await client.async_set_cable_lock(c, True)
    _, lock_body = POSTED[-1]
    assert lock_body == {
        "type": "SET_CABLE_LOCK",
        "chargerId": "zpr211487",
        "value": True,
    }, lock_body
    assert "socketId" not in lock_body

    # payment refusal surfaces distinctly
    fake = Charger(
        id=1, device_id="noPayment", name="x", status="Available", active_connection=True
    )
    try:
        await client.async_start_charging(fake, s)
    except EnoteaCommandError as err:
        assert err.is_payment_problem, "payment error not detected"
    else:
        raise AssertionError("expected EnoteaCommandError")

    # effective_status: stale + disconnected -> Offline
    # (replicating coordinator.effective_status, which needs a live HA install)
    from datetime import UTC, datetime

    def effective_status(charger, socket_status, status_report):
        if not charger.active_connection:
            if status_report is None:
                return STATUS_OFFLINE
            if datetime.now(UTC).timestamp() - status_report > 60:
                return STATUS_OFFLINE
        return socket_status

    offline = chargers[1]
    os_ = offline.sockets[0]
    assert (
        effective_status(offline, os_.status, os_.status_report) == STATUS_OFFLINE
    ), "stale disconnected socket should read Offline"

    connected_ok = effective_status(c, s.status, s.status_report)
    assert connected_ok == "Charging", connected_ok

    # auth failure path
    class FailAuth(FakeSession):
        def request(self, method, url, headers=None, json=None, params=None):
            return FakeResponse(200, {"success": False, "error": "login failed"})

        def post(self, url, json=None, headers=None):
            return FakeResponse(200, {"success": False, "error": "login failed"})

    bad = EnoteaClient("a@b.ch", "wrong", session=FailAuth())
    try:
        await bad.async_login()
    except EnoteaAuthError as err:
        assert "login failed" in str(err).lower(), err
    else:
        raise AssertionError("bad credentials should raise")

    check_base_url()

    print("ALL SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
