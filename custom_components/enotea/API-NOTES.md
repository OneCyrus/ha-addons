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

### Which button each state enables — the app's label table

Do not infer this from the boolean hook. The app ships an explicit
status -> button-label map in every language, and that is what the screen
renders. German:

```
Available          "Ladevorgang starten"
Preparing          "Ladevorgang starten"
Finishing          "Ladevorgang starten"
Unknown            "Ladevorgang starten"
Offline            "Ladevorgang starten"
Unavailable        "Ladevorgang starten"
Charging           "Ladevorgang beenden"
SuspendedCHARGER   "Ladevorgang beenden"
SuspendedCAR       "Ladevorgang beenden"
Error              "Etwas ging schief!"
```

English and French say the same thing per state ("Start Charging" /
"Démarrer la recharge", "Stop Charging" / "Arrêter la recharge").

So the rule is about whether a **session is open**, not about power flow:

- open: `Charging`, `SuspendedCAR`, `SuspendedCHARGER` -> Stop
- socket free: `Preparing`, `Finishing` -> Start
- nothing plugged in: `Available` -> neither

`SuspendedCAR` / `SuspendedCHARGER` mean the car or the charger paused delivery.
The session is still open, so Stop is valid — that is how you end a paused
session or release the cable. This was missed twice:

1. v0.4.x treated `Preparing` as stoppable. It is the opposite: "waiting for
   approval" is the car plugged in and no session started yet.
2. v0.5.1 then treated `SuspendedCAR` as not stoppable, having been read from a
   decompiled boolean rather than this table. The app offers Stop there; HA
   showed neither button.

`Offline` / `Unavailable` carry a Start label, but the entity is unavailable in
those states, so no button is pressable.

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


## Tariff response shape — CAPTURED

Captured live from `GET /chargers/ECJBP9ST/tariff` on 2026-12-02. Actual
response, abbreviated to the parts that matter:

```json
{
  "id": 448,
  "name": "053 - tba energie - 2026 (2)",
  "currency": "CHF",
  "validFrom": "31.12.2025",
  "validTo": "31.12.2026",
  "currentPrice": "0.36",
  "vat": 8.1,
  "tariffs": {
    "tariffId": 448,
    "currency": "CHF",
    "currentPrice": 0.36,
    "priceElements": [{
      "priceElementId": 517,
      "type": "Energy (Grid)",
      "priceUnit": "/kWh",
      "price": 0.36,
      "tax": 8.1,
      "priceDisplay": "0.36 CHF/kWh (Mo-Su)",
      "taxDisplay": "8.1 %",
      "customIntervals": []
    }]
  },
  "upcoming": null
}
```

Four things here are easy to get wrong, and all four were wrong in this file at
some point:

1. **`type` is `"Energy (Grid)"`, not `"Energy"`.** Match by prefix. An equality
   test never matched, so the price came back `None` — and a fallback to the live
   transaction's `pricePerUnitEnergy` (also 0.36) made it look correct. The
   sensor showed the right number for the wrong reason.
2. **`price` is already VAT-inclusive.** Verified against billed sessions:
   `consumptionKWH * 0.36 == totalCostInclVat` on six transactions
   (e.g. 30.8 kWh -> 11.09 CHF). Multiplying by `1 + tax/100` gives 0.3892,
   which matches no invoice. `tax` is informational; it is already contained.
3. **`currentPrice` is a string** (`"0.36"`) at the top level and a number
   (0.36) inside `tariffs`. Parse defensively.
4. **`upcoming` is `null`**, not absent. It is `null` because this tariff has no
   successor, which is the ordinary state — not a parse failure. When a successor
   exists the app renders `data.upcoming.tariffs.priceElements`, per
   `PricesScreen` in the bytecode.

`validFrom`/`validTo` arrive as `DD.MM.YYYY` **strings** here, although the
published schema types them as unix integers. The date parser accepts both.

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

### Lifetime energy: `meterValue`, and only `meterValue`

```json
{"meterValue": 7182105.317318603,
 "meterValueRelative": -381.6826813966036,
 "lastStartMeter": 7182487.0}
```

Both meter fields are **watt-hours**; this integration reports kWh, so divide by
1000.

- `meterValue` = the absolute meter counter. 7182105.3 Wh = **7182.1 kWh**, which
  is exactly the app's "Zähler 7182.1 kWh". This is the lifetime total.
- `meterValueRelative` = `meterValue - lastStartMeter`, i.e. a **per-session
  delta**. It is not a lifetime total.

The second point was wrong in this file twice, in two different ways, and both
were only caught by capturing the API a second time:

1. **Unit** — it was documented as kWh when it is Wh.
2. **Meaning** — it was documented as "kWh since commissioning". The captured
   identity `meterValue - lastStartMeter == meterValueRelative` proves it is a
   session delta. Worse, once a session ends `lastStartMeter` can be **above**
   `meterValue`, so the value goes negative — captured live at `-381.68 Wh`
   immediately after a session finished.

Feeding that to a `TOTAL_INCREASING` energy sensor produced a lifetime total of
**-0.382 kWh**. Two separate wrong values on the same entity, from trusting a
field name over a second measurement.

Summing `/transactions/history` is **not** a substitute for the meter either:
that endpoint pages 20 rows at a time and old sessions become unreachable.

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
