"""Coordinator tests: the numbers that actually reach the sensors.

Run with: python3 tests/coordinator_test.py

The smoke test asserted raw payload fields, which is how the 1000x meter-unit
bug shipped: ``meterValueRelative`` was read as kWh when it is watt-hours. A
test that only checks a field's presence or raw value cannot catch a unit
error. This file drives the coordinator and asserts the converted result.

Every fixture here is a captured real payload, not an invented shape.
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components"))

# ---------------------------------------------------------------- stub modules
def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


class _FakeCoordinator:
    """Minimal DataUpdateCoordinator stand-in; we only need attribute storage."""

    def __init__(self, hass=None, logger=None, **kwargs):
        self.hass = hass
        self.logger = logger
        self.data = None
        self.update_interval = kwargs.get("update_interval")

    def __class_getitem__(cls, item):
        # real DataUpdateCoordinator is generic over its data type
        return cls


_ha = _stub("homeassistant")
_ha.__path__ = []
_stub(
    "homeassistant.config_entries",
    ConfigEntry=object,
    ConfigFlow=type("ConfigFlow", (), {}),
    ConfigFlowResult=dict,
)
_stub("homeassistant.const", CONF_EMAIL="email", CONF_PASSWORD="password")
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_stub(
    "homeassistant.helpers.update_coordinator",
    DataUpdateCoordinator=_FakeCoordinator,
    UpdateFailed=type("UpdateFailed", (Exception,), {}),
)
_stub(
    "homeassistant.helpers",
    update_coordinator=sys.modules["homeassistant.helpers.update_coordinator"],
)

# aiohttp stub for api.py
if "aiohttp" not in sys.modules:
    aio = _stub("aiohttp")
    aio.ClientError = type("ClientError", (Exception,), {})
    aio.ClientTimeout = lambda **kw: None
    aio.ClientSession = lambda **kw: None

# package for relative imports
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

# Captured live payload. Do not "clean up" these numbers.
CHARGER = {
    "sockets": [
        {
            "id": 1481,
            "asset": 1904,
            "socketId": 1,
            "name": "CP1",
            "type": "Type2 (AC)",
            "outlet": "socket",
            "powerType": "3 phase AC",
            "maxPower": 22000,
            "maxVoltage": 400,
            "maxAmperage": 32,
            "operational": True,
            "status": "Charging",
            "lastReportedStatus": "Charging",
            "statusReport": 1796232229,
            "creationDate": 1790844516,
            "format": "SOCKET",
        }
    ],
    "id": 1904,
    "name": "IMMO302 CPV Pilatusstrasse 12 4663 Aarburg PRK 63-0",
    "type": "Charger",
    "deviceId": "ECJBP9ST",
    "serial": "ECJBP9ST",
    "meterValue": 7182105.317318603,
    "meterValueRelative": 17871.317318603396,
    "lastStartMeter": 7164234.0,
    "powerActiveImport": 11442.0,
    "lockCablePermanently": "off",
    "status": "Charging",
}


class _FakeClient:
    def __init__(self):
        self.commands = []

    async def async_get_chargers(self):
        return [api_mod._parse_charger(CHARGER)]

    async def async_get_live_transactions(self):
        return []

    async def async_get_user_me(self):
        return None

    async def async_get_charger_tariff(self, device_id):
        return None

    async def async_get_transaction_history(self, max_pages=1):
        return []


async def main() -> int:
    coordinator = coord_mod.EnoteaCoordinator.__new__(coord_mod.EnoteaCoordinator)
    coordinator.client = _FakeClient()
    coordinator.data = None
    coordinator.update_interval = None

    chargers = await coordinator.client.async_get_chargers()
    lifetime = await coordinator._async_load_lifetime_energy(chargers)

    # --- the unit regression -------------------------------------------------
    # meterValue 7182105.3 Wh is the app's absolute counter: 7182.1 kWh
    # meterValueRelative 17871.3 Wh is since session start: 17.87 kWh
    # The sensor reports meterValueRelative, so it must read 17.871, NOT 17871.317
    got = lifetime["ECJBP9ST"]
    print(f"lifetime_energy(ECJBP9ST) = {got} kWh")
    assert got == 17.871, f"expected 17.871 kWh (Wh/1000), got {got}"
    assert got < 100, f"{got} looks like raw watt-hours, not kWh"

    # cross-check against the live transaction's consumptionKWH (17.9)
    assert abs(got - 17.9) < 0.05, got

    # --- units are self-consistent ------------------------------------------
    # meterValue - lastStartMeter == meterValueRelative, so both are the same unit
    ch = chargers[0]
    delta = ch.meter_value - ch.last_start_meter
    assert abs(delta - ch.meter_value_relative) < 1e-6, (delta, ch.meter_value_relative)
    print(f"meterValue - lastStartMeter = {delta:,.3f} == meterValueRelative")

    print("\nALL COORDINATOR TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
