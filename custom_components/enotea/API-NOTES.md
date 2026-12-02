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


## Tariff response shape (from the OpenAPI spec — NOT yet captured live)

> **Read this before trusting the block below.** No live tariff response has
> ever been captured. The dump script requested `/chargers/{numeric id}/tariff`,
> which 404s; the path needs `deviceId`. Every tariff call in the dump returned
> `{"error": "Charger not found"}`, so the values here come from the published
> schema plus the app's bytecode, not from a real payload. The numbers are
> illustrative: do not cite them as verified.
>
> Consequence: "Upcoming price per kWh" and "Upcoming tariff valid from" have
> never been observed populated. They are not proven broken, they are unproven.
> The price sensor showing `0.36` is **not** this endpoint — it is the live
> transaction's `pricePerUnitEnergy`, which carries no tax uplift (0.36 * 1.081
> would be 0.389, and the sensor shows 0.36).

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


## Verified against the live API (2026-12-02)

Everything below was captured from a real account, not inferred. Several earlier
assumptions were wrong.

### `/chargers/{id}/tariff` — use `deviceId`, not the numeric id

```
GET /chargers/1904/tariff        -> 404 {"error": "Charger not found"}
GET /chargers/ECJBP9ST/tariff    -> (works)
```

The numeric `id` (1904) is rejected. The path takes the **`deviceId`**.

### Live transaction socket is an integer

```json
{"transactionId":"1531674544","chargerId":"ECJBP9ST","socketId":1,
 "socket":1481,"socketName":null,"consumptionKWH":17.9,
 "pricePerUnitEnergy":0.36,"power":"11.4","currency":"CHF","costNet":6.43}
```

- `socketId` is the **int** socket number (1)
- `socket` is a *different* internal id (1481) — do not confuse them
- there is **no** socket-name field on this payload
- `power` is a **string in kW** ("11.4"), while `powerActiveImport` on the
  charger is a float in **watts** (11442.0)

### Lifetime energy comes from the meter, not history

```json
{"meterValue": 7182105.317318603,
 "meterValueRelative": 17871.317318603396,
 "lastStartMeter": 7164234.0}
```

**Both meter counters are in watt-hours, not kWh.** Verify before trusting a
field name again — this note previously claimed ``meterValueRelative`` was
already kWh, which made the Total energy sensor read exactly 1000x too high.

- `meterValue` is the absolute meter counter: 7182105.3 Wh = **7182.1 kWh**.
  That is the number the app displays as "Zähler 7182.1 kWh".
- `meterValueRelative` is the counter since the current session started:
  17871.3 Wh = **17.87 kWh**, matching that transaction's `consumptionKWH`
  of 17.9. It is also exactly `meterValue - lastStartMeter`.

Two decimal-plane coincidences made the wrong reading look right: 17871.3 Wh
read as kWh is near the 7182.1 figure's magnitude, and the raw number happened
to be close to the app's *other* counter. The self-consistency check
(`meterValue - lastStartMeter == meterValueRelative`) is what proves they share
a unit.

Summing `/transactions/history` is **not** a substitute for the meter: that
endpoint pages 20 rows at a time and old sessions become unreachable.

### `/transactions/history` is a paginated envelope

```json
{"page":1,"per_page":20,"has_more":true,"data":[...]}
```

Each row carries `pricePerUnitEnergy`, `costNet`, `consumptionKWH`, `socketId`,
`socketName`, `rfidTag`, `organization` and `isInvoiced`.

### `/invoices` totals are in CENTS

```json
{"id":3591,"total":10557,"currency":"CHF","status":"paid"}
```

`10557` is **CHF 105.57**, not CHF 10 557. Divide by 100. (Not yet exposed as an
entity; noted so it is not missed when it is.)

### ZEV history needs different parameters than assumed

| Endpoint | Required params |
|---|---|
| `/zev/history/hour` | `startTimestamp` |
| `/zev/history/day` | `date` |
| `/zev/history/week` | **`startDate` AND `endDate`** |
| `/zev/history/month` | **`year` AND `month`** |
| `/zev/history/year` | `year` |

Asking for week without `endDate` returns `404 {"error": "endDate is required"}`;
month without `month` returns the same for `month`. The error text is reliable.

### `/rfids` and `/payment-methods` return single objects

With one card / one key the response is a bare object, not an array. Normalise
with `@(...)` before iterating.

### Account details worth knowing

- `paymentMethodMandatory: true` and `balance: -45.03` — a negative balance plus a
  mandatory payment method means a start can be refused for billing reasons.
- `type: 1` on `/users/me`, `operator: "Enotea"`.
- Page title in the app is Enotea, but the operator string still says Enotea while
  the backend host is mygrid's.
