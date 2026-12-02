"""Enumerate the devices and entities the integration creates for a given payload.

This imports the real platform modules with Home Assistant stubbed out, runs their
``async_setup_entry`` against a fixture account, and prints exactly what would be
registered. It is the authoritative answer to "what does this create?" -- it reads
the code rather than a doc that can drift.

Run:  python3 tests/list_entities.py
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components"))


# --------------------------------------------------------------------- stubbing
def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


def _enum(**members):
    return type("E", (), members)


_ha = _stub("homeassistant")
_ha.__path__ = []
_stub("homeassistant.config_entries", ConfigEntry=object)

_stub(
    "homeassistant.const",
    CONF_EMAIL="email",
    CONF_PASSWORD="password",
    UnitOfEnergy=_enum(KILO_WATT_HOUR="kWh"),
    UnitOfPower=_enum(KILO_WATT="kW"),
    Platform=_enum(SENSOR="sensor", BINARY_SENSOR="binary_sensor", BUTTON="button", SWITCH="switch"),
)


class _Base:
    """Stand-in for Entity, absorbing _attr_* assignments."""

    _attr_has_entity_name = False

    def __class_getitem__(cls, item):
        # HA's coordinator/entity classes are generic.
        return cls

    def __init__(self, *a, **kw):
        # Real CoordinatorEntity stores the coordinator; entity code relies on it.
        if a:
            self.coordinator = a[0]

    def __init_subclass__(cls, **kw):
        super().__init_subclass__()


_stub("homeassistant.helpers")
_stub("homeassistant.helpers.device_registry", DeviceInfo=dict)
_stub(
    "homeassistant.helpers.update_coordinator",
    CoordinatorEntity=_Base,
    DataUpdateCoordinator=_Base,
    UpdateFailed=type("UpdateFailed", (Exception,), {}),
)
_stub("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_stub("homeassistant.exceptions", HomeAssistantError=type("HomeAssistantError", (Exception,), {}))

_enum_members = _enum(
    ENUM="enum",
    POWER="power",
    ENERGY="energy",
    BATTERY_CHARGING="battery_charging",
    PLUG="plug",
    DATE="date",
)
_stub("homeassistant.components")
_stub(
    "homeassistant.components.sensor",
    SensorDeviceClass=_enum_members,
    SensorEntity=_Base,
    SensorStateClass=_enum(MEASUREMENT="measurement", TOTAL_INCREASING="total_increasing"),
)
_stub(
    "homeassistant.components.binary_sensor",
    BinarySensorDeviceClass=_enum_members,
    BinarySensorEntity=_Base,
)
_stub("homeassistant.components.button", ButtonEntity=_Base)
_stub("homeassistant.components.switch", SwitchEntity=_Base)

if "aiohttp" not in sys.modules:
    aio = _stub("aiohttp")
    aio.ClientError = type("ClientError", (Exception,), {})
    aio.ClientTimeout = lambda **kw: None
    aio.ClientSession = lambda **kw: None

# ------------------------------------------------------------------ module load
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
api_mod = _load("api")
_load("entity")          # needs coordinator
coo = _load("coordinator")
sensor_mod = _load("sensor")
binary_mod = _load("binary_sensor")
button_mod = _load("button")
switch_mod = _load("switch")


# --------------------------------------------------------------------- fixture
def build_data():
    A = api_mod
    chargers = [
        A.Charger(
            id=16,
            device_id="zpr211487",
            name="Garage",
            status="Charging",
            active_connection=True,
            power_active_import=7400,
            meter_value=7182105.317318603,
            meter_value_relative=17871.317318603396,
            manufacturer="Zaptec",
            model="ZAPTEC PRO",
            serial_number="ZPR211487",
            firmware_version="4.5.2.9",
            address="Musterstrasse 1 8000 Zürich",
            sockets=[
                A.Socket(
                    socket_id=1, name="LP1", status="Charging",
                    status_report=9_999_999_999, max_power=11000,
                    type="Type2 (AC)", outlet="socket",
                )
            ],
        ),
        A.Charger(
            id=38,
            device_id="33B01K10V",
            name="Carport",
            status="Offline",
            active_connection=False,
            power_active_import=None,
            sockets=[
                A.Socket(socket_id=1, name="1", status="Available", status_report=1, max_power=22000),
                A.Socket(socket_id=2, name="2", status="Available", status_report=1, max_power=22000),
            ],
        ),
    ]
    live = [
        A.LiveTransaction(
            transaction_id="1364184033", charger_id="zpr211487",
            socket_id=1, socket_name="LP1", start="2026-12-02T18:23:46",
            energy_kwh=17.9, power_w=11.4, cost=6.43, currency="CHF",
        )
    ]
    return coo.EnoteaData(
        chargers=chargers,
        live=live,
        user=A.UserInfo(email="me@example.ch", billing_enabled=True, balance=12.4),
    )


class FakeCoordinator:
    def __init__(self, data):
        self.data = data
        self.client = None

    async def async_request_refresh(self):
        return None


class FakeEntry:
    def __init__(self, coordinator):
        self.runtime_data = coordinator


async def main() -> int:
    data = build_data()
    coord = FakeCoordinator(data)
    entry = FakeEntry(coord)
    collected: list[object] = []

    def add(entities, update_before_add=False):
        collected.extend(entities)

    for mod, label in (
        (sensor_mod, "sensor"),
        (binary_mod, "binary_sensor"),
        (button_mod, "button"),
        (switch_mod, "switch"),
    ):
        await mod.async_setup_entry(None, entry, add)

    # ---- devices
    devices: dict[str, dict] = {}
    for ent in collected:
        info = ent.device_info
        ident = next(iter(info["identifiers"]))[1]
        devices.setdefault(ident, info)

    print("=" * 78)
    print(f"DEVICES ({len(devices)})")
    print("=" * 78)
    for ident, info in devices.items():
        print(f"\n  device_id: {ident}")
        print(f"    name:         {info.get('name')}")
        print(f"    manufacturer: {info.get('manufacturer')}")
        print(f"    model:        {info.get('model')}")
        print(f"    serial:       {info.get('serial_number')}")
        print(f"    sw_version:   {info.get('sw_version')}")
        print(f"    area:         {info.get('suggested_area')}")

    # ---- entities grouped by platform
    print()
    print("=" * 78)
    print(f"ENTITIES ({len(collected)})")
    print("=" * 78)
    by_platform: dict[str, list] = {}
    for ent in collected:
        plat = type(ent).__module__.rsplit(".", 1)[-1]
        by_platform.setdefault(plat, []).append(ent)

    for plat, ents in by_platform.items():
        print(f"\n  [{plat}]  ({len(ents)})")
        for ent in ents:
            uid = getattr(ent, "_attr_unique_id", "?")
            key = getattr(ent, "_attr_translation_key", None)
            dc = getattr(ent, "_attr_device_class", None)
            unit = getattr(ent, "_attr_native_unit_of_measurement", None)
            extra = ""
            if dc:
                extra += f" device_class={dc}"
            if unit:
                extra += f" unit={unit}"
            if hasattr(ent, "_requires_state"):
                extra += f" available_when={sorted(ent._requires_state)}"
            print(f"    - {uid}")
            print(f"        translation_key={key}{extra}")

    # ---- summary counts per device
    print()
    print("=" * 78)
    print("PER-DEVICE COUNTS")
    print("=" * 78)
    for ident in devices:
        n = sum(
            1
            for e in collected
            if next(iter(e.device_info["identifiers"]))[1] == ident
        )
        print(f"  {ident}: {n} entities")

    print()
    print("=" * 78)
    print("ACTIONS (services/buttons)")
    print("=" * 78)
    print("  No custom services are registered.")
    print("  Control is exposed as pressable button entities:")
    for ent in collected:
        if "button" in type(ent).__module__:
            state = getattr(ent, "_requires_state", None)
            gate = f" only when socket state in {sorted(state)}" if state else ""
            print(f"    button.press -> {ent._attr_unique_id}{gate}")
    for ent in collected:
        if "switch" in type(ent).__module__:
            print(f"    switch.turn_on/off -> {ent._attr_unique_id}")

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
