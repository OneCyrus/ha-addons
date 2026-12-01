"""Config flow tests: prove login validation happens before an entry is created.

Run with: python3 tests/config_flow_test.py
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


class _Abort(Exception):
    pass


class FakeConfigFlow:
    """Just enough of ConfigFlow to observe what the flow decides."""

    VERSION = 1

    def __init_subclass__(cls, **kwargs):
        # Real HA's ConfigFlow accepts domain=... as a class kwarg.
        super().__init_subclass__()

    def __init__(self):
        self.unique_id = None
        self.aborted = None

    async def async_set_unique_id(self, value):
        self.unique_id = value

    def _abort_if_unique_id_configured(self):
        if self.aborted:
            raise _Abort(self.aborted)

    def async_create_entry(self, title, data):
        return {"type": "create_entry", "title": title, "data": data}

    def async_show_form(self, step_id, data_schema=None, errors=None):
        return {"type": "form", "step_id": step_id, "errors": errors or {}}


class _VolSchema:
    def __init__(self, schema):
        self.schema = schema


vol = _stub("voluptuous", Schema=_VolSchema, Required=lambda k, **kw: k,
            Optional=lambda k, **kw: k)

_ha = _stub("homeassistant")
_ha.__path__ = []
_stub("homeassistant.config_entries", ConfigFlow=FakeConfigFlow,
      ConfigFlowResult=dict)
_stub("homeassistant.const", CONF_EMAIL="email", CONF_PASSWORD="password")

# aiohttp stub for api.py
if "aiohttp" not in sys.modules:
    aio = _stub("aiohttp")
    aio.ClientError = type("ClientError", (Exception,), {})
    aio.ClientTimeout = lambda **kw: None
    aio.ClientSession = lambda **kw: None

# a package for relative imports
pkg = types.ModuleType("mygrid")
pkg.__path__ = [str(ROOT / "custom_components" / "mygrid")]
sys.modules["mygrid"] = pkg


def _load(name):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        f"mygrid.{name}", ROOT / "custom_components" / "mygrid" / f"{name}.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"mygrid.{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


const_mod = _load("const")
sys.modules["mygrid.const"] = const_mod
api_mod = _load("api")
sys.modules["mygrid.api"] = api_mod
flow_mod = _load("config_flow")


async def main() -> int:
    Flow = flow_mod.MyGridConfigFlow

    # 1. no input yet -> shows the form
    flow = Flow()
    result = await flow.async_step_user(None)
    assert result["type"] == "form", result
    assert result["errors"] == {}
    print("ok: renders form with no input")

    # 2. bad credentials -> form again with invalid_auth
    async def deny(self):
        raise api_mod.MyGridAuthError("login failed")

    api_mod.MyGridClient.async_login = deny
    result = await flow.async_step_user(
        {"email": "a@b.ch", "password": "wrong", "base_url": "https://x/api"}
    )
    assert result["type"] == "form", result
    assert result["errors"] == {"base": "invalid_auth"}, result["errors"]
    print("ok: bad credentials -> invalid_auth, no entry created")

    # 3. unreachable API -> cannot_connect
    async def boom(self):
        raise api_mod.MyGridConnectionError("down")

    api_mod.MyGridClient.async_login = boom
    result = await flow.async_step_user(
        {"email": "a@b.ch", "password": "x", "base_url": "https://x/api"}
    )
    assert result["errors"] == {"base": "cannot_connect"}, result["errors"]
    print("ok: unreachable -> cannot_connect")

    # 4. success -> entry created, unique id is the lowercased email
    async def ok(self):
        return None

    async def chargers(self):
        return []

    api_mod.MyGridClient.async_login = ok
    api_mod.MyGridClient.async_get_chargers = chargers
    api_mod.MyGridClient.async_close = ok
    flow = Flow()
    result = await flow.async_step_user(
        {"email": "Me@Example.CH", "password": "pw", "base_url": "https://x/api"}
    )
    assert result["type"] == "create_entry", result
    assert flow.unique_id == "me@example.ch", flow.unique_id
    print(f"ok: success -> entry created, unique_id={flow.unique_id}")

    # 5. duplicate account is rejected
    flow = Flow()
    flow.aborted = "already_configured"
    try:
        await flow.async_step_user(
            {"email": "me@example.ch", "password": "pw", "base_url": "https://x/api"}
        )
    except _Abort as err:
        assert "already_configured" in str(err)
        print("ok: duplicate account aborts with already_configured")
    else:
        raise AssertionError("duplicate should abort")

    print("\nCONFIG FLOW TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
