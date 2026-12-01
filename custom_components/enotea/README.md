# Enotea — Home Assistant integration

Unofficial Home Assistant integration for **Enotea / mygrid** EV charging
(`backoffice.mygrid.services`).

Poll through the official app API with your own account — no partner key, no
cloud subscription beyond the one you already have.

## What you get

Per charging station (`device`), and per socket:

| Entity | Type | Notes |
|---|---|---|
| `sensor.*_state` | enum sensor | **The authoritative per-socket state.** Attributes include the raw status, previous status, and the timestamp of the report. |
| `sensor.*_status` | enum sensor | Charger-level rollup. On a multi-socket unit this can differ from a socket's own state. |
| `sensor.*_session_energy` | energy | kWh delivered by the running session. `unknown` when idle. |
| `sensor.*_power` | power | Live draw in kW (from `powerActiveImport`, reported in watts). |
| `sensor.*_max_power` | power | Rated socket capacity. |
| `sensor.*_upcoming_price_per_kwh` | monetary | The **next** tariff's price, so you can graph and act on it before it takes effect. `unknown` when no successor is announced. |
| `sensor.*_upcoming_valid_from` | date | Date the next tariff starts. Parsed to a real date for automations. |
| `sensor.*_price_per_kwh` | monetary | **Current** energy price incl. VAT. Attributes carry the session fee, the validity window, the full price-element breakdown, and the announced **upcoming** tariff (`upcoming_energy_price`, `upcoming_valid_from`). |
| `sensor.*_total_energy` | energy | Lifetime kWh summed from session history. Refreshed every 6 h. |
| `binary_sensor.*_charging` | battery charging | On while the socket is actively charging. |
| `binary_sensor.*_cable_connected` | plug | On while a vehicle is connected. |
| `button.*_start_charging` | button | Only available when the socket is startable. |
| `button.*_stop_charging` | button | Only available while a session can be stopped. |
| `switch.*_cable_lock` | switch | Locks the cable to the charger. See caveat below. |

## Installation

### HACS (recommended)

1. HACS → Integrations → ⋮ → **Custom repositories**
2. Add `https://github.com/OneCyrus/ha-addons` with category **Integration**
3. Install **Enotea**, restart Home Assistant
4. Settings → Devices & Services → **Add Integration** → search *Enotea*
5. Enter the email and password you use in the Enotea / mygrid app

### Manual

Copy `custom_components/enotea` into your Home Assistant `config/custom_components/`
directory and restart.

## State machine

Ten socket states exist. `sensor.*_state` reports them verbatim:

```
Available · Charging · Preparing · Finishing
SuspendedCAR · SuspendedCHARGER
Offline · Unavailable · Error · Unknown
```

Worth knowing:

- **`Charging` is the only state where power is actually flowing.**
- `SuspendedCAR` means the *car* paused the charge (battery full, car-side timer).
  `SuspendedCHARGER` means the *charger* paused it (load management, schedule).
  These are different causes and are deliberately not collapsed.
- `Unavailable` (connected but not offered for use) is not the same as `Offline`
  (no connection at all).
- A charger that lost its connection can keep reporting a stale status. The
  integration treats a status older than 60 s on a disconnected charger as
  `Offline` regardless. Entities also go unavailable when `activeConnection` is false.

## Entities only appear when they make sense

The start button is only available in `Available`; the stop button only in
`Charging` / `Preparing` / `Suspended*`. This mirrors the app's own
`canStartCharging` / `canStopCharging` guards and stops you firing commands that
would be refused.

## Charging can be refused for billing reasons

If the account has no payment method, the server rejects a start with
`NO_PAYMENT_METHOD` **even when the socket reads `Available`**. The integration
surfaces that as a specific message rather than a generic failure:

> Enotea refused the command: no payment method on the account. Add a card in the
> Enotea app first.

## Caveats

- **Polling**: every 30 s by default. The app itself uses 10–15 s; this is a shared
  production API, so be considerate. Adjust `update_interval` in
  `custom_components/enotea/const.py` if you need it tighter (minimum 15 s).
- **Cable lock has no read endpoint.** The switch tracks what it last wrote and
  restores across restarts, but it will not notice a lock set from the mobile app.
- **Commands take up to 15 s** to be reflected in state. That is the app's own
  budget; the entity refreshes after the command and settles on the next poll.
- **API key not needed**, but the integration is unofficial and the endpoints were
  derived from the shipped app. See `API-NOTES.md`.

## Automation examples

### Notify when a session finishes

```yaml
trigger:
  - platform: state
    entity_id: sensor.garage_lp1_state
    from: Charging
    to: Available
action:
  - service: notify.mobile_app
    data:
      message: >-
        Charging finished. {{ states('sensor.garage_lp1_session_energy') }} kWh.
```

### Start charging when solar production is high

```yaml
trigger:
  - platform: numeric_state
    entity_id: sensor.solar_production
    above: 4000
    for: "00:10:00"
condition:
  - condition: state
    entity_id: binary_sensor.garage_lp1_cable_connected
    state: "on"
  - condition: state
    entity_id: sensor.garage_lp1_state
    state: Available
action:
  - service: button.press
    target:
      entity_id: button.garage_lp1_start_charging
```

### Stop charging at a cost threshold

Track `sensor.*_session_energy` against your tariff, then press
`button.*_stop_charging` when the computed cost crosses your limit.

## Removing

Remove the integration from HACS, then delete the config entry in
Settings → Devices & Services.
