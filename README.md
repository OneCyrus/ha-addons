# Home Assistant — mygrid / Enotea

This repository holds **two kinds of Home Assistant extension**:

| Kind | Location | Installed via |
|---|---|---|
| **Add-ons** (Supervisor apps) | `garagehq/`, `squid/`, `victoriametrics/` | Add Add-on Repository → this URL |
| **Integration** (Python, HACS) | `custom_components/enotea/` | HACS → Custom repository → category *Integration* |

Both can be used at the same time; they do not interfere.

## Add-ons

Add this repository URL under **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.

See [`repository.json`](repository.json).

## Enotea integration

Unofficial Home Assistant integration for **Enotea / mygrid** EV charging. Uses
the same account and API as the official Enotea app, so the readings match — no
partner key required.

What you get:

- Socket state, live power and session energy
- The charger's lifetime meter counter, as a proper energy sensor
- Current price per kWh, and the announced upcoming tariff
- Start / stop charging, and the cable lock
- Plugged-in and charging binary sensors

Full documentation, entity list and automation examples:
[`custom_components/enotea/README.md`](custom_components/enotea/README.md)

API notes and provenance:
[`custom_components/enotea/API-NOTES.md`](custom_components/enotea/API-NOTES.md)

### Installation

1. HACS → Integrations → ⋮ → **Custom repositories**
2. URL: `https://github.com/OneCyrus/ha-addons`, category: **Integration**
3. Install **Enotea**, restart Home Assistant
4. Settings → Devices & Services → **Add Integration** → search *Enotea*
5. Sign in with your Enotea / mygrid account

### Upgrading from the old `mygrid` integration

The integration was renamed to **Enotea** to match the app. This is a breaking
rename: the domain changed from `mygrid` to `enotea`, so it appears as a separate
integration.

1. Install **Enotea** as above.
2. Add the integration with the same account.
3. Delete the old **mygrid** config entry and remove the old `custom_components/mygrid`
   directory.

Entity history does not carry across the rename, because the entity IDs change.

### Status

`0.4.3` — developed against a real account and real payloads. Bug reports and
pull requests welcome.

## License

Apache-2.0, matching the rest of this repository.
