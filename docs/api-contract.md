# Frontend ↔ backend contract · v1 (demo)

This is the contract between `frontend/consola-demo.html` and the backend in `backend/`. Both sides build against it. **Any change to an endpoint or message must update this file in the same PR.**

v1 is the demo phase: there is no trained ML model. The `model` block keeps its shape, but its numbers come from a fixed, transparent heuristic score (`version: "heuristica-v0"`). All data is synthetic.

## Conventions
- **Runtime config.** The console reads an optional `frontend/config.js` that sets `window.QUANTIA_CONFIG = { apiBase: "https://…/", wsUrl: "wss://…" }`. The hosting stack generates it at deploy time; it is not committed. If it is missing, empty or the backend is unreachable, the console runs on its in-page simulator. While on the simulator with an `apiBase` set, it calls `GET /v1/health` every 10 s and returns to the backend as soon as it answers.
- **Base URL.** Every path below is relative to `apiBase` (for example `apiBase + "v1/transactions"`). `apiBase` always ends with `/`.
- **Auth.** None in the demo (public API with stage throttling). CORS allows any origin, including `file://` (`Origin: null`); no credentials.
- **JSON.** Request and response bodies are JSON (`Content-Type: application/json`). Numbers are numbers, booleans are booleans.
- **Times.** ISO-8601 with the Panama offset, for example `2026-12-16T09:12:44-05:00`. "Today" means the calendar day in America/Panama (UTC−5, no DST).
- **Money.** USD as a number with up to 2 decimals (`amount_usd`).
- **Errors.** Non-2xx responses carry `{ "error": { "code": "not_found", "message": "Transacción no encontrada" } }`. Codes: `bad_request` (400), `not_found` (404), `conflict` (409), `throttled` (429), `internal` (500). Messages are in Spanish and safe to show.
- **IDs.** Transactions: `tx_<yyyymmdd>_<6 hex>`. Rules: integers. Customers `c_####` (600 synthetic customers, plus `c_0601`, the fixed cardholder of the console's card payments, which the simulator never uses), merchants `m_<slug>`.

### Console → contract names
The console prototype uses short internal names. The contract uses these names instead:

| Console | Contract |
|---|---|
| `t.amt` | `transaction.amount_usd` |
| `t.c.n`, `t.c.card` | `transaction.customer.name`, `transaction.customer.card_last4` |
| `t.m` | `transaction.merchant.name` |
| `t.ch` | `transaction.channel` |
| `t.city` | `transaction.city` |
| `t.f.dist` / rule var `dist` | `dist_km` |
| rule var `amt` | `amount_usd` |
| rule var `trusted` | `trusted_merchant` |
| rule var `ch` | `channel` |
| `r.ml` | `decision.model.fraud_probability` |
| `r.dec` `A` / `V` / `R` | `decision.decision` `APPROVE` / `REVIEW` / `BLOCK` |
| `r.by` | `decision.decided_by` |
| rule `act` `R` / `V` / `N` | `action` `BLOCK` / `REVIEW` / `ALERT` |
| rule `st` `on` / `test` / `off` | `state` `ACTIVE` / `TEST` / `OFF` |
| rule op `>` `≥` `<` `es` | op `>` `>=` `<` `=` |
| boolean value `sí` / `no` | `true` / `false` |
| `e.st` `pend` / `ok` / `fraud` | `case.status` `open` + `case.resolution` `APPROVED_MANUALLY` / `CONFIRMED_FRAUD` |
| sensitivity `c` / `b` / `e` | `conservative` / `balanced` / `strict` |
| module `ml`, `ia`, `cas`, `rep`, `kpi` | `ml`, `ai_explanation`, `cases`, `regulatory_reports`, `kpis` |
| scenario `amount`, `hotel`, `apple`, `test`, `travel`, `mule` | pattern `monto_fuera_de_rango`, `hotel_varias_tarjetas`, `apple_varias_tarjetas`, `prueba_de_tarjeta`, `viaje_imposible`, `transferencia_cuenta_nueva` |

## Health
`GET /v1/health` → `200`
```json
{ "ok": true, "version": "v1-demo", "time": "2026-12-16T09:12:44-05:00" }
```
The console calls this at startup to decide between backend and in-page simulator, and every 10 s while on the simulator to return to the backend.

## Decision (synchronous)
`POST /v1/decisions` — called **before** authorization. The caller sends only the raw transaction; the engine derives the features from its profiles and 10-minute counters.

Request:
```json
{
  "transaction_id": "tx_20261216_a1b2c3",
  "timestamp": "2026-12-16T09:12:44-05:00",
  "channel": "Visa",
  "amount_usd": 4956.00,
  "city": "Ciudad de Panamá",
  "device_id": "dev_ab12",
  "device_model": "iPhone 13",
  "customer": { "id": "c_042", "name": "Luis Moreno", "card_last4": "9815" },
  "merchant": { "id": "m_farmacia_la_salud", "name": "Farmacia La Salud" },
  "destination_account": null
}
```
- `channel`: `Visa | Mastercard | Transferencia`.
- `transaction_id` and `timestamp` are optional; the server fills them in when absent.
- `destination_account` is a string for transfers (`"0412-889911"`), otherwise `null`.
- Unknown customers and merchants are accepted; they start with an empty profile (everything is "new").

Response `200`: the **decision object**.
```json
{
  "transaction_id": "tx_20261216_a1b2c3",
  "decision": "BLOCK",
  "decided_by": "both",
  "latency_ms": 84,
  "policy_version": 7,
  "sensitivity": "balanced",
  "thresholds": { "block": 0.70, "review": 0.45 },
  "model": {
    "version": "heuristica-v0",
    "fraud_probability": 0.93,
    "proposal": "BLOCK",
    "contributions": [
      { "feature": "amt_merch", "label": "Monto frente a lo normal del comercio", "value": 82.6, "normal": 1.0, "contribution": 3.0 },
      { "feature": "amt_ratio", "label": "Monto frente a lo normal del cliente", "value": 22.5, "normal": 1.0, "contribution": 2.0 },
      { "feature": "cards_ratio", "label": "Tarjetas distintas en el comercio", "value": 0.5, "normal": 1.0, "contribution": -0.1 },
      { "feature": "merch_new", "label": "Comercio nuevo para el cliente", "value": false, "normal": false, "contribution": -0.15 },
      { "feature": "dev_new", "label": "Dispositivo nuevo", "value": false, "normal": false, "contribution": -0.1 },
      { "feature": "dist_km", "label": "Distancia desde la transacción anterior", "value": 3.2, "normal": 15, "contribution": 0.0 },
      { "feature": "vel10", "label": "Transacciones del cliente en 10 min", "value": 1, "normal": 2, "contribution": 0.0 },
      { "feature": "small10", "label": "Cobros menores a USD 2 en 10 min", "value": 0, "normal": 0, "contribution": 0.0 },
      { "feature": "dest_new", "label": "Cuenta destino nueva", "value": false, "normal": false, "contribution": 0.0 }
    ]
  },
  "rules_hit": [
    { "rule_id": 6, "name": "Monto muy alto para el comercio", "state": "ACTIVE", "action": "BLOCK", "applied": true },
    { "rule_id": 5, "name": "Transferencia alta a cuenta nueva", "state": "TEST", "action": "BLOCK", "applied": false }
  ],
  "trusted_merchant": false
}
```
- `decision`: `APPROVE | REVIEW | BLOCK`. `decided_by`: `model | rule | both | null` (`null` when approved).
- **Policy:** the model proposes from `fraud_probability` and the thresholds (`>= block` → BLOCK, `>= review` → REVIEW). Each rule in `ACTIVE` with action `BLOCK` or `REVIEW` proposes its action. **The strictest proposal wins.** Rules in `TEST` only log (`applied: false`); `ALERT` never changes the decision (`applied: false`, still listed).
- `model` is `null` when the `ml` module is off; then only rules decide and `thresholds`/`sensitivity` are informational.
- `contributions` always lists the nine features in this order. `contribution` > 0 raises risk, < 0 lowers it. `normal` is the reference the feature is compared with (ratios: `1.0`; counts and distances: the usual level; booleans: `false`).
- `trusted_merchant: true` means the merchant is on the trusted list: the model does not count the "several cards" signal for it.
- `policy_version` is the version of the published configuration (rules + policy + modules) the decision used.

## Transaction item (feed, detail, WebSocket)
`GET /v1/transactions`, `GET /v1/transactions/{id}`, `POST /v1/sim/inject`, `POST /v1/cases/{id}/resolution` and the `decision` / `case_resolved` WebSocket messages all use this **item** shape:
```json
{
  "transaction_id": "tx_20261216_a1b2c3",
  "timestamp": "2026-12-16T09:12:44-05:00",
  "synthetic": true,
  "source": "stream",
  "injected_pattern": null,
  "transaction": {
    "transaction_id": "tx_20261216_a1b2c3",
    "timestamp": "2026-12-16T09:12:44-05:00",
    "channel": "Visa",
    "amount_usd": 4956.00,
    "city": "Ciudad de Panamá",
    "device_id": "dev_ab12",
    "device_model": "iPhone 13",
    "customer": { "id": "c_042", "name": "Luis Moreno", "card_last4": "9815" },
    "merchant": { "id": "m_farmacia_la_salud", "name": "Farmacia La Salud" },
    "destination_account": null
  },
  "decision": { "...": "the decision object above" },
  "features": {
    "amount_usd": 4956.0,
    "amt_merch": 82.6,
    "amt_ratio": 22.5,
    "cards10": 1,
    "cards_ratio": 0.5,
    "vel10": 1,
    "small10": 0,
    "dist_km": 3.2,
    "merch_new": false,
    "dev_new": false,
    "dest_new": false,
    "trusted_merchant": false,
    "channel": "Visa"
  },
  "profile": {
    "customer_home_city": "Ciudad de Panamá",
    "customer_usual_device": "iPhone 13",
    "customer_normal_max_usd": 220.0,
    "merchant_normal_max_usd": 60.0,
    "merchant_normal_cards_10m": 2,
    "previous_city": "Ciudad de Panamá",
    "previous_minutes_ago": 25
  },
  "comparison": [
    { "feature": "amt_merch", "label": "Monto, frente al comercio", "value": "USD 4,956.00", "normal": "Hasta USD 60.00 en Farmacia La Salud", "high": true },
    { "feature": "amt_ratio", "label": "Monto, frente al cliente", "value": "USD 4,956.00", "normal": "Hasta USD 220.00", "high": true },
    { "feature": "cards_ratio", "label": "Tarjetas distintas en el comercio, 10 min", "value": "1", "normal": "2", "high": false },
    { "feature": "vel10", "label": "Transacciones del cliente, 10 min", "value": "1", "normal": "1 a 2", "high": false },
    { "feature": "merch_new", "label": "Comercio", "value": "Ya conocido", "normal": "Comercios habituales", "high": false },
    { "feature": "dev_new", "label": "Dispositivo", "value": "iPhone 13", "normal": "iPhone 13", "high": false },
    { "feature": "dist_km", "label": "Ubicación", "value": "Ciudad de Panamá", "normal": "Ciudad de Panamá", "high": false }
  ],
  "case": { "status": "open", "resolution": null, "reason": null, "note": null, "analyst": null, "resolved_at": null },
  "explanation_status": "pending"
}
```
- `source`: `stream` (simulator stream), `inject` (presenter injection) or `api` (direct `POST /v1/decisions`, which the console's card payment uses).
- `injected_pattern`: the pattern id for injected transactions (including the legitimate Apple pattern), otherwise `null`. It is the hidden ground truth for the demo; **do not show it in the UI**.
- `features`: the values rules are evaluated on (all rule fields, see Rules). Always present, even with `ml` off. `cards10` counts distinct cards at the merchant in the last 10 minutes including this one; for transfers it counts distinct cards sending to the same destination account. `cards_ratio` is `cards10` divided by the merchant's normal level (`profile.merchant_normal_cards_10m`).
- `comparison`: rows ready to render in "Esta transacción frente a lo normal", in this order. `high: true` marks a value outside the normal range (pink in the console). The `small10` and `dest_new` rows are added only when they are non-zero/true.
- `case.status`: `none` (approved and never resolved), `open` (REVIEW or BLOCK awaiting the analyst), `resolved`. `resolution`: `APPROVED_MANUALLY | CONFIRMED_FRAUD | null`.
- `explanation_status`: `pending | ready | disabled` (see Explanation). Approved transactions are `ready` immediately (template text).

## Feed
- `GET /v1/transactions?limit=100` → `{ "items": [ item, … ] }`, newest first. `limit` defaults to 100, max 200. Optional `before=<timestamp>` for the next page.
- `GET /v1/transactions/{transaction_id}` → `item`, or `404`.

The live feed is the WebSocket below; the console can call `GET /v1/transactions` once on load (and after a reconnect) to fill the table.

## Simulator control
The simulator is **idle unless started**. When running it streams synthetic transactions through the real decision path at `rate_per_min`, and stops by itself at `stops_at`.

Simulator status object (all four endpoints return it, and so does the `sim_status` WebSocket message):
```json
{ "running": true, "auto_fraud": false, "rate_per_min": 40, "stops_at": "2026-12-16T09:32:44-05:00", "started_at": "2026-12-16T09:12:44-05:00", "generated": 120 }
```
`stops_at` and `started_at` are `null` when stopped. `generated` counts transactions since the last start.

- `GET /v1/sim` → status.
- `POST /v1/sim/start` body `{ "minutes": 20, "auto_fraud": false, "rate_per_min": 40 }` (all optional; `minutes` default 20, max 60; `rate_per_min` default 40, range 1–60; `auto_fraud` default `false`) → status. Starting while running updates the settings and extends `stops_at`.
- `POST /v1/sim/stop` → status. Idempotent.
- `POST /v1/sim/inject` body `{ "pattern": "hotel_varias_tarjetas" }` → `{ "pattern": "hotel_varias_tarjetas", "items": [ item, … ] }`. Works **even while the stream is stopped**. Multi-transaction patterns are sent about 0.7 s apart, so the call takes up to ~4 s; each item is also pushed as a `decision` message as it is decided.

Patterns (`auto_fraud` picks one of the first five every 25–45 streamed transactions):

| Pattern id | What is sent | Intended decision |
|---|---|---|
| `monto_fuera_de_rango` | 1 card payment at Farmacia La Salud for ~USD 4,800–5,200 | BLOCK |
| `hotel_varias_tarjetas` | 4 cards charged by Hotel Brisa Marina (unknown, new to each customer) within a minute | 1st–2nd APPROVE or REVIEW, **BLOCK from the 3rd card** |
| `prueba_de_tarjeta` | 5 charges under USD 2 on one card at Tienda Online XZ, new device | BLOCK by the 4th charge |
| `viaje_imposible` | A Panama City customer pays in Bogotá (~760 km) minutes after a local payment, new device | BLOCK |
| `transferencia_cuenta_nueva` | A ~USD 2,400 transfer to an account the customer never used, new device | BLOCK (model) or REVIEW |
| `apple_varias_tarjetas` | 4 cards charged by Apple within a minute (trusted, normal level 12 cards/10 min) | APPROVE (legitimate counterpart) |

## Explanation (async)
`GET /v1/transactions/{transaction_id}/explanation` → `200`
```json
{
  "transaction_id": "tx_20261216_a1b2c3",
  "status": "ready",
  "text": "Esta transacción se bloqueó como posible fraude porque Farmacia La Salud normalmente recibe pagos de hasta USD 60 y esta fue por USD 4,956, unas 83 veces más.\n\nAdemás, el cliente suele gastar hasta USD 220 por transacción.",
  "next_step": "Contactar al cliente por un canal conocido. Si no reconoce el cobro, mantener el bloqueo y reemitir la tarjeta.",
  "source": "ia",
  "status_line": null,
  "generated_at": "2026-12-16T09:12:47-05:00",
  "model_id": "us.anthropic.claude-haiku-5-5"
}
```
- `status`: `pending` (being written; usually ready in 2–8 s, then an `explanation_ready` message arrives), `ready`, or `disabled` (the `ai_explanation` module is off; `text` is `null`).
- `source`: `ia` (written by the language model) or `plantilla` (deterministic Spanish template from the same data). When the model is unavailable the case flow falls back to the template and `status_line` says so in plain Spanish, for example `"Explicación generada con plantilla: el servicio de IA no respondió."`. Approved transactions get the template right away.
- `text` paragraphs are separated by a blank line (`\n\n`). The text uses **only** the decision data: feature values, their normal reference, contributions and rules hit. No other numbers.
- `model_id` is internal; do not show it in the UI.

## Cases
- `GET /v1/cases?status=open|resolved|all&limit=100` (default `open`) →
```json
{
  "items": [ item, … ],
  "summary": { "open": 3, "blocked_today": 5, "in_review_today": 2, "resolved_today": 4, "labels_total": 41 }
}
```
  Items are transactions whose decision is REVIEW or BLOCK, plus any transaction that was resolved (an approved one marked as fraud). Newest first. `labels_total` counts analyst decisions stored for future retraining (the console's "Decisiones que reentrenan el modelo").
- `POST /v1/cases/{transaction_id}/resolution`
```json
{ "resolution": "APPROVED_MANUALLY", "reason": "El cliente confirmó la compra", "note": "llamada 10:42", "analyst": "Analista Riesgo" }
```
  → `200` with the updated item. `resolution` is `APPROVED_MANUALLY | CONFIRMED_FRAUD`. `reason` is required for `APPROVED_MANUALLY` (console options: "El cliente confirmó la compra", "Comercio verificado", "Falsa alarma del modelo o de la regla", "Otro"). `note` and `analyst` are optional. `409 conflict` if already resolved; `404` if unknown. The backend stores the label and an audit-log entry and pushes `case_resolved`.

## Rules
Rule object:
```json
{
  "id": 6,
  "name": "Monto muy alto para el comercio",
  "conditions": [ { "field": "amt_merch", "op": ">", "value": 5 } ],
  "action": "REVIEW",
  "state": "ACTIVE",
  "origin": "manual",
  "updated_by": "Admin Riesgo",
  "updated_at": "2026-12-16T09:20:01-05:00",
  "test_30d": { "matched": 41, "fraud": 12, "legit": 29 },
  "hits_today": 3
}
```
- `action`: `BLOCK | REVIEW | ALERT`. `state`: `ACTIVE | TEST | OFF`. `origin`: `seed | manual | suggested`. All conditions must hold (AND).
- Fields and their value types:

| Field | Type | Ops | Console label |
|---|---|---|---|
| `amount_usd` | number | `>` `>=` `<` | Monto (USD) |
| `amt_merch` | number | `>` `>=` `<` | Monto frente a lo normal del comercio (veces) |
| `amt_ratio` | number | `>` `>=` `<` | Monto frente a lo normal del cliente (veces) |
| `cards10` | number | `>` `>=` `<` | Tarjetas distintas en el comercio en 10 min |
| `cards_ratio` | number | `>` `>=` `<` | Tarjetas distintas en el comercio frente a lo normal (veces) |
| `vel10` | number | `>` `>=` `<` | Transacciones del cliente en 10 min |
| `small10` | number | `>` `>=` `<` | Cobros menores a USD 2 en 10 min |
| `dist_km` | number | `>` `>=` `<` | Distancia desde la transacción anterior (km) |
| `merch_new` | boolean | `=` | Comercio nuevo para el cliente |
| `dev_new` | boolean | `=` | Dispositivo nuevo |
| `dest_new` | boolean | `=` | Cuenta destino nueva |
| `trusted_merchant` | boolean | `=` | Comercio de confianza |
| `channel` | string (`Visa`/`Mastercard`/`Transferencia`) | `=` | Canal |

Endpoints:
- `GET /v1/rules` →
```json
{ "rules": [ rule, … ], "policy_version": 7, "changelog": [ { "at": "2026-12-16T09:20:01-05:00", "who": "Admin Riesgo", "what": "creó «Monto muy alto para el comercio» (activa)" } ] }
```
  `changelog` is newest first (max 50 entries) and covers rules, sensitivity, trusted merchants and modules.
- `POST /v1/rules` body `{ "name", "conditions", "action", "state", "origin"?, "updated_by"? }` → `201` rule. Default `state` is `TEST`, default `origin` `manual`.
- `PUT /v1/rules/{id}` body: any subset of `{ "name", "conditions", "action", "state", "updated_by" }` → `200` rule. This is how the console changes a rule's state or action.
- `DELETE /v1/rules/{id}` → `204`.
- `POST /v1/rules/test` body `{ "conditions": [ … ] }` → `{ "matched": 41, "fraud": 12, "legit": 29, "sample_size": 4520, "fraud_total": 76 }` over a precomputed synthetic 30-day sample.
- `POST /v1/rules/suggestions` (no body) →
```json
{
  "suggestion": {
    "name": "Comercio y dispositivo nuevos con monto alto",
    "conditions": [ { "field": "merch_new", "op": "=", "value": true }, { "field": "dev_new", "op": "=", "value": true }, { "field": "amt_ratio", "op": ">", "value": 1.4 } ],
    "action": "REVIEW",
    "rationale": "El modelo encontró fraudes que hoy no cubre ninguna regla: comercio nuevo, dispositivo nuevo y monto mayor a 1,4 veces lo normal del cliente.",
    "test_30d": { "matched": 18, "fraud": 9, "legit": 9 }
  }
}
```
  `suggestion` is `null` when an equivalent rule already exists. The suggestion is **not** created; the admin accepts it with `POST /v1/rules` and `"origin": "suggested", "state": "TEST"`.
- Every change is published as a new configuration version and applies to the **next** decision (within a few seconds). It is logged in `changelog` and pushed as `config_changed`.

Seed rules (ids 1–5, as in the console prototype). Rule 1 adds `cards_ratio > 2`: a busy supermarket always sees several cards in 10 minutes, so the rule fires only when the merchant is well above its own normal level (the unknown hotel), never for Apple or a supermarket a customer visits for the first time.

| id | name | conditions | action | state |
|---|---|---|---|---|
| 1 | Comercio desconocido cobra a varias tarjetas | `merch_new = true`, `cards10 >= 3`, `cards_ratio > 2`, `trusted_merchant = false` | BLOCK | ACTIVE |
| 2 | Viaje imposible | `dist_km > 500` | BLOCK | ACTIVE |
| 3 | Prueba de tarjeta | `small10 >= 4` | BLOCK | ACTIVE |
| 4 | Dispositivo nuevo y monto alto para el cliente | `dev_new = true`, `amt_ratio > 2` | REVIEW | ACTIVE |
| 5 | Transferencia alta a cuenta nueva | `channel = Transferencia`, `amount_usd > 1000`, `dest_new = true` | BLOCK | TEST |

## Policy
- `GET /v1/policy` →
```json
{
  "sensitivity": "balanced",
  "thresholds": {
    "conservative": { "block": 0.85, "review": 0.60 },
    "balanced": { "block": 0.70, "review": 0.45 },
    "strict": { "block": 0.55, "review": 0.30 }
  },
  "trusted_merchants": ["Apple", "Amazon", "Netflix", "Uber"],
  "policy_version": 7
}
```
- `PUT /v1/policy` body: any subset of `{ "sensitivity", "trusted_merchants", "updated_by" }` → `200` same shape. Thresholds are fixed and read-only. Trusted merchants are merchant **names**.

## Modules
- `GET /v1/modules` → `{ "base": true, "ml": true, "ai_explanation": true, "cases": true, "regulatory_reports": false, "kpis": true, "policy_version": 7 }`
- `PUT /v1/modules` body: any subset of `{ "ml", "ai_explanation", "cases", "regulatory_reports", "kpis", "updated_by" }` → `200` same shape. `base` is always `true`.
- Effects in the backend: `ml: false` → `decision.model` is `null` and only rules decide. `ai_explanation: false` → new explanations are `disabled` (no language-model call). `cases: false` → resolution still works but the console hides it. `regulatory_reports` and `kpis` only change what the console shows.

## KPIs
`GET /v1/kpis?window=today` →
```json
{
  "window": "today",
  "transactions": 312,
  "approved": 298,
  "blocked": 9,
  "in_review": 2,
  "open_cases": 4,
  "fraud_avoided_usd": 14250.40,
  "legit_affected": 1,
  "intercepted_pct": 92,
  "by_hour": [ { "hour": 9, "transactions": 120, "blocked": 3 } ],
  "background": { "transactions": 1540, "blocked": 3, "fraud_avoided_usd": 1960.0, "by_hour": [ { "hour": 0, "transactions": 12, "blocked": 0 } ] }
}
```
- Counts cover only transactions the backend decided today. `fraud_avoided_usd` sums BLOCK amounts not later approved manually, plus amounts confirmed as fraud. `legit_affected` counts manual approvals today (blocked or reviewed, then found legitimate). `intercepted_pct` comes from the 30-day sample with the current configuration.
- The simulator is only on during the demo, so `background` gives a deterministic synthetic curve for the earlier hours of today (the console's "already mid-day" feel). The console may add it to the live numbers; it is synthetic and labelled as such.

`GET /v1/kpis?window=30d` → evaluated over the synthetic 30-day sample with the **current** rules, sensitivity and modules (this is the Reglas tab summary):
```json
{ "window": "30d", "transactions": 4520, "fraud_total": 76, "intercepted": 70, "intercepted_pct": 92, "fraud_avoided_usd": 41210.0, "legit_affected": 31, "legit_total": 4444 }
```

## WebSocket
Connect to `wsUrl` (no query string, no subscribe message). The server pushes JSON messages:
```json
{ "type": "decision", "data": { … } }
```

| `type` | `data` |
|---|---|
| `decision` | a transaction **item** (same shape as `GET /v1/transactions`) |
| `explanation_ready` | the explanation object (same shape as `GET /v1/transactions/{id}/explanation`) |
| `case_resolved` | the updated transaction **item** |
| `sim_status` | the simulator status object |
| `config_changed` | `{ "kind": "rules" \| "policy" \| "modules", "policy_version": 8, "rules": […] }` with the new `rules` list, `policy` object or `modules` object under the key named by `kind` |

- Messages arrive in decision order but delivery is best effort; on reconnect, call `GET /v1/transactions` to resync.
- API Gateway closes idle connections after 10 minutes and any connection after 2 hours. The console should reconnect with backoff, and may send any small message (for example `{"action":"ping"}`) every few minutes to stay connected; the server ignores it.
