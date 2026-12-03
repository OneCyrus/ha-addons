"""Button availability tests: which states enable Start / Stop.

Run with: python3 tests/button_test.py

Motivated by a real bug: after pressing Stop, the socket reports "Finishing"
while it winds the session down. Start required "Available" only, so the button
was disabled for that whole window and charging could not be restarted, even
though the app still offered Start.

A state list is easy to get subtly wrong and impossible to review by eye across
eight states, so this asserts the whole truth table.
"""

from __future__ import annotations

import sys
import types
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
_stub("homeassistant.exceptions", HomeAssistantError=type("HAError", (Exception,), {}))
_stub(
    "homeassistant.helpers.update_coordinator",
    DataUpdateCoordinator=_FakeCoordinator,
    UpdateFailed=type("UpdateFailed", (Exception,), {}),
)
_stub(
    "homeassistant.helpers.entity_platform",
    AddEntitiesCallback=object,
)
_stub("homeassistant.helpers.entity", Entity=object)
_stub("homeassistant.helpers.device_registry", DeviceInfo=dict)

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


def main() -> int:
    S = const_mod
    cases = [
        # state,                     start, stop   (from the app's hook)
        (S.STATUS_PREPARING,         True,  False),  # "waiting for release"
        (S.STATUS_FINISHING,         True,  False),  # winding down, socket free
        (S.STATUS_CHARGING,          False, True),   # the only delivering state
        (S.STATUS_AVAILABLE,         False, False),  # idle: the app offers neither
        (S.STATUS_SUSPENDED_CHARGER, False, False),
        (S.STATUS_OFFLINE,           False, False),
        (S.STATUS_UNAVAILABLE,       False, False),
        (S.STATUS_ERROR,             False, False),
        (S.STATUS_UNKNOWN,           False, False),
    ]

    width = max(len(c[0]) for c in cases)
    print(f"  {'state'.ljust(width)}  start   stop")
    failed = []
    for state, want_start, want_stop in cases:
        got_start = state in S.STARTABLE_STATES
        got_stop = state in S.STOPPABLE_STATES
        ok = got_start == want_start and got_stop == want_stop
        print(
            f"  {state.ljust(width)}  "
            f"{got_start!s:5}   {got_stop!s:5}  {'ok' if ok else 'MISMATCH'}"
        )
        if not ok:
            failed.append((state, want_start, got_start, want_stop, got_stop))

    if failed:
        for state, ws, gs, wp, gp in failed:
            print(
                f"\nFAIL {state}: start wanted {ws} got {gs}; "
                f"stop wanted {wp} got {gp}"
            )
        return 1

    # Finishing must never be stoppable: there is nothing to stop, and sending
    # STOP_CHARGING there is what the API rejects.
    assert S.STATUS_FINISHING not in S.STOPPABLE_STATES
    # No state may be both startable and stoppable; that would be incoherent.
    both = S.STARTABLE_STATES & S.STOPPABLE_STATES
    assert not both, f"states both startable and stoppable: {both}"

    print("\nALL BUTTON TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
