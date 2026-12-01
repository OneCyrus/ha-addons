# Enotea API notes (as used by this integration)

Base URL: `https://backoffice.mygrid.services/api`
Auth: `Authorization: Bearer <jwt>` from `POST /auth/login`

These endpoints and payloads were derived from the shipped app
(`Enotea` 1.9.6 / Enotea 1.9.6) and the vendor's published OpenAPI specs. Where the
two disagree, **the app is right** — it is what actually runs.

## Login

```
POST /auth/login
{"email": "...", "password": "..."}

-> 200 {"success": true, "token": "<jwt>"}
-> 200 {"success": false, "error": "login failed"}
-> 200 {"success": false, "error": "login not activated yet"}
```

**The endpoint returns HTTP 200 even on failure.** A status-code check alone will
treat a wrong password as success. Always inspect the body.

There is no refresh token. On a 401 the integration re-logs in once.

## Reads used here

| Endpoint | Returns |
|---|---|
| `GET /chargers` | charger list, each with `deviceId`, `activeConnection`, `powerActiveImport`, `locationInfo`, and a `sockets[]` array |
| `GET /transactions/live` | in-progress sessions (`transactionId`, `chargerId`, `consumptionKWH`) |
| `GET /users/me` | `billingEnabled`, `balance`, `paymentMethodMandatory` |
| `GET /chargers/{id}/tariff` | price elements; drives the price sensor |
| `GET /transactions/history` | completed sessions; drives the total-energy sensor |

Not used, but present: `/transactions/history`, `/transactions/export`,
`/transactions/insights/daily`, `/transactions/insights/monthly`,
`/zev/live`, `/zev/history/{hour,day,week,month,year}`, `/invoices`,
`/rfids`, `/payment-methods`, `/payment-methods/payrexx/gateway`.

## Commands — all via one endpoint

```
POST /commands
```

Three `type` values exist. These are the complete set; there is no reset, unlock,
reserve, or remote-start alias.

### Start / stop

```json
{"type": "START_CHARGING", "chargerId": "<deviceId>", "socketId": "<socketId as string>"}
{"type": "STOP_CHARGING",  "chargerId": "<deviceId>", "socketId": "<socketId as string>"}
```

- `chargerId` is the charger's **`deviceId`** (e.g. `zpr211487`), **not** the numeric
  `id` (e.g. `16`).
- `socketId` is a **string**, because the app calls `.toString()` on it before sending.

### Cable lock

```json
{"type": "SET_CABLE_LOCK", "chargerId": "<deviceId>", "value": true}
```

Note the asymmetry: `value` is a **boolean** and there is **no `socketId`** — this
command is charger-scoped.

## Status vocabulary

Complete, from the app's `label_*` constants:

```
Available · Charging · Preparing · Finishing
SuspendedCAR · SuspendedCHARGER
Offline · Unavailable · Error · Unknown
```

`Occupied` also exists but is a **UI-layer overlay** derived on top of socket status,
not an API value. Do not treat it as a state.

## Error codes worth handling

| Code | Meaning |
|---|---|
| `NO_PAYMENT_METHOD` | start refused: no card on the account |
| `RFID_ALREADY_USED` | charging key already added |
| `CARD_ALREADY_EXISTS` | NFC card collision |

## Spec bugs the app proves

| Published spec says | Reality |
|---|---|
| `GET /users/me/address/home` | `GET /users/me/addresses/home` (plural) |
| `GET /transactions` | `GET /transactions/history` |
| Stripe only | also `POST /payment-methods/payrexx/gateway` |

## Unverified

- Whether the server requires `socketId` as a string or also accepts a number. The
  app sends a string; this integration matches the app.
- Response shapes for `/transactions/history` and the insights/zev endpoints — the
  app reshapes them client-side, so the raw JSON differs from what it displays.


## Tariff response shape (important)

The endpoint returns **two** tariffs, and the app renders them as a
Current / Upcoming toggle (`prices:current`, `prices:upcoming` i18n keys):

```json
{
  "currentPrice": 0.52,
  "currency": "CHF",

  "tariffs": {
    "currency": "CHF",
    "priceElements": [
      {"type": "Energy",  "price": 0.48, "priceUnit": "/kWh",     "tax": 8.1},
      {"type": "Session", "price": 1.5,  "priceUnit": "/Session", "tax": 8.1}
    ]
  },

  "upcoming": {
    "tariffs": {
      "priceElements": [
        {"type": "Energy", "price": 0.52, "priceUnit": "/kWh", "tax": 8.1}
      ]
    },
    "validFrom": "01.01.2027",
    "validTo": "31.12.2027"
  }
}
```

- **Top level = the tariff in force now.** This is what the price sensor reports.
- **`upcoming` = the successor tariff**, effective from its `validFrom`. It is
  not the current price — showing it as such would display next year's rate today.

Bytecode evidence: the prices screen builds a two-option switch with values
`current` and `upcoming`, then renders `data.upcoming.tariffs.priceElements` when
`upcoming` is selected and the top-level elements otherwise.

The published OpenAPI spec documents `tariffs` but **omits `upcoming` entirely**.

`tax` is a **percentage**, so gross = `price * (1 + tax / 100)`.
