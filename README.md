# Home Assistant — mygrid

This repository holds **two kinds of Home Assistant extension**:

| Kind | Location | Installed via |
|---|---|---|
| **Add-ons** (Supervisor apps) | `garagehq/`, `squid/`, `victoriametrics/` | Add Add-on Repository → this URL |
| **Integration** (Python, HACS) | `custom_components/mygrid/` | HACS → Custom repository → category *Integration* |

Both can be used at the same time; they do not interfere.

## Add-ons

Add this repository URL under **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.

See [`repository.json`](repository.json).

## mygrid integration

Unofficial Home Assistant integration for **mygrid / Enotea** EV charging.

- Charging state per socket, live power, session energy
- Start / stop charging buttons
- Cable lock switch
- Polls the same API the official app uses — no partner key required

Full documentation: [`custom_components/mygrid/README.md`](custom_components/mygrid/README.md)
API notes and provenance: [`custom_components/mygrid/API-NOTES.md`](custom_components/mygrid/API-NOTES.md)

### Installation

1. HACS → Integrations → ⋮ → **Custom repositories**
2. URL: `https://github.com/OneCyrus/ha-addons`, category: **Integration**
3. Install **mygrid**, restart Home Assistant
4. Settings → Devices & Services → **Add Integration** → *mygrid*
5. Sign in with your mygrid / Enotea account

### Status

`0.1.0` — works against the live API but not yet exercised by many users. The
integration has only ever been run against mocked responses; the endpoints it calls
were derived from the shipped Android app and are documented in `API-NOTES.md`.

Issues and pull requests welcome.

## License

Apache-2.0, matching the rest of this repository.
