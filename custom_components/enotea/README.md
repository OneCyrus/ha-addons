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
| `sensor.*_price_per_kwh` | monetary | Energy price per kWh, VAT included — the rate your invoices are actually billed at. Attributes carry the session fee, the validity window and the full price-element breakdown. |
| `sensor.*_total_energy` | energy | The charger's lifetime meter, the same number the app shows as the meter counter readout. Updates with every poll; no extra request. |
| `binary_sensor.*_charging` | battery charging | On while the socket is actively charging. |
| `binary_sensor.*_cable_connected` | plug | On while a vehicle is connected. |
| `button.*_start_charging` | button | Only available when the socket is startable — the same moments the app offers Start. |
| `button.*_stop_charging` | button | Only available while a session can be stopped. |
| `switch.*_cable_lock` | switch | Locks the cable to the charger. See caveat below. |

## How this compares to the app

The integration uses the same account and the same API as the Enotea app, so the
two numbers always agree. Where the app shows something, you get an entity for
it:

| In the Enotea app | Here |
|---|---|
| Socket status ("Available", "Charging", …) | `sensor.*_state` |
| Plugged in / charging indicators | `binary_sensor.*_cable_connected`, `binary_sensor.*_charging` |
| Current power and session energy | `sensor.*_power`, `sensor.*_session_energy` |
| Meter counter (e.g. `7182.1 kWh`) | `sensor.*_total_energy` |
| Price per kWh | `sensor.*_price_per_kwh` |
| Start / Stop buttons | `button.*_start_charging`, `button.*_stop_charging` |
| Cable lock | `switch.*_cable_lock` |

Two things work differently by design:

- **Everything is a Home Assistant entity**, so it can be graphed, kept in the
  recorder, and used in automations — the app shows the present, this keeps the
  history.
- **The meter counter is a proper energy sensor**, so it works with the Energy
  dashboard and `TOTAL_INCREASING` statistics.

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
- **`Preparing` is not charging.** It is what the socket reports once a car is
  plugged in and before the session begins — the app calls this
  *"waiting for release"* and offers a Start button. `Finishing` is the mirror
  image at the end of a session, and also still lets you start again.
- `SuspendedCAR` means the *car* paused the charge (battery full, car-side timer).
  `SuspendedCHARGER` means the *charger* paused it (load management, schedule).
  These are different causes and are deliberately not collapsed.
- `Unavailable` (connected but not offered for use) is not the same as `Offline`
  (no connection at all).
- A charger that lost its connection can keep reporting a stale status. The
  integration treats a status older than 60 s on a disconnected charger as
  `Offline` regardless. Entities also go unavailable when `activeConnection` is false.

## Buttons appear when the app would show them

The integration uses the app's own per-state button mapping, so the two never
disagree:

| Socket state | App label | Start | Stop |
|---|---|---|---|
| `Preparing` | Warte auf Freigabe | **yes** | — |
| `Finishing` | Beenden | **yes** | — |
| `Charging` | Lädt | — | **yes** |
| `SuspendedCAR` | Warte auf Fahrzeug | — | **yes** |
| `SuspendedCHARGER` | Warte auf Ladegerät | — | **yes** |
| `Available` | Kein Fahrzeug verbunden | — | — |

Read it by whether a session is open:

- **Session open** — `Charging`, `SuspendedCAR`, `SuspendedCHARGER`. Energy may
  be flowing, or the car or charger may have paused it, but the session has not
  ended. The app offers **Stop** ("Ladevorgang beenden"), and so does this.
- **Socket free** — `Preparing` (car plugged in, waiting for release) and
  `Finishing` (winding down). The app offers **Start**, and so does this.
- **Nothing plugged in** — `Available`. Neither button.

The suspended states matter: a paused charge is still a running session. Stopping
it is exactly what you want when the car has paused itself and you want to end
the session or release the cable.

If a button is greyed out, that action is genuinely not possible in the current
state — it is not a fault.

## Charging can be refused for billing reasons

If the account has no payment method, the server rejects a start with
`NO_PAYMENT_METHOD` **even when the socket reads `Available`**. The integration
surfaces that as a specific message rather than a generic failure:

> Enotea refused the command: no payment method on the account. Add a card in the
> Enotea app first.

## How fresh the data is

Charging state, power and meter readings refresh **every 30 seconds**. That is
the same source the app reads; the app itself refreshes every 15 seconds, and
this integration stays a little slower to be considerate on a shared production
API.

Everything else moves on the schedule it actually changes on:

| What | Refresh |
|---|---|
| Socket state, meter counter | 30 s |
| Live session, power, session energy | 30 s |
| Account balance and payment method | every 15 min |
| Tariff and price | hourly |
| Session history | every 6 h |

Charging state and power are never slower than the app; a charge started or
stopped in the app shows up here within half a minute, and the reverse is true.
Only the account balance and the tariff are allowed to lag, because they change
so rarely that a faster refresh would not tell you anything new.

A charge started or stopped in the app typically shows up here within half a
minute, and the reverse is true.

## Caveats
- **Cable lock has no read endpoint.** The switch tracks what it last wrote and
  restores across restarts, but it will not notice a lock set from the mobile app.
- **Commands take up to 15 s** to be reflected in state. That is the app's own
  budget; the entity refreshes after the command and settles on the next poll.
  Because polling is every 30 s, a command's effect can take one poll to appear.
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
