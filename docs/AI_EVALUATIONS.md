# AI evaluations — context, provenance and abstention

The Multi-Brain AI lane (`/api/ai/evaluate`) aggregates per-role verdicts into
one consensus decision. This page documents what that decision is allowed to
claim, because a `BUY`/`SELL` badge is only meaningful when it was produced
from current, timestamped evidence (issue #432).

## The rule

**No current evidence, no executable recommendation.** The server builds the
evaluation context itself; the client no longer supplies it.

Two failure tiers, because "no market data" and "no risk limits" are different
problems:

| Tier | Condition | Behaviour |
|---|---|---|
| Blocking | The candle series is absent, stale, or has no timestamp | No role is queried, no provider cost is incurred, the answer is `NEUTRAL` with confidence `0.0`, `abstained: true` and the reasons |
| Degraded | Candles are usable but the portfolio snapshot and/or the risk limits are absent or stale | Roles are queried for information, but the consensus is clamped to `NEUTRAL`, confidence `0.0`, `abstained: true` |

Either way an executable action (`BUY`, `SELL`, `VETO`) requires all three
inputs to be current.

## Request

`POST /api/ai/evaluate`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `symbol` | string | required | Display symbol (`BTC/USD`); normalized to the store key (`BTCUSD`) |
| `timeframe` | string | `1h` | Candle timeframe |
| `exchange` | string | `bitfinex` | Exchange the market data is read from |
| `roles` | string[] | all active | Roles to query |
| `riskLimits` | object | — | Risk limits. Configuration, so no timestamp is required; **there is no authoritative server-side source for these yet**, so a request without them cannot be executable |
| `positions` | object[] | — | Caller-supplied open positions for the strategist's hard risk check (issue #520); not provenance evidence |
| `proposedTrade` | object | — | Caller-supplied proposed trade (`size`, `entry_price`, `stop_loss`) checked against the strategist's hard risk limits (issue #520) |
| `buildContext` | bool | `true` | Assemble the context server-side. `false` restores the pre-#432 pass-through contract and reports `context: null` |
| `maxContextAgeS` | number | `3600` | Freshness budget applied to every input; server-capped at `604800` (7 days), so a caller cannot widen the window until old data counts as fresh |

With `buildContext: true` (the default) the supplied `candles`, `indicators`
and `portfolio` fields are ignored: the authoritative sources win. That is
enforced, not merely documented — client indicators are dropped before the
roles are called, because there is no authoritative indicator source to
replace them with and an unrecorded, client-supplied input would undermine
the provenance the snapshot promises.

`positions` and `proposedTrade` are the caller's trade proposal rather than
context evidence: they are forwarded to the strategist's hard risk checks in
both context modes and are never part of the versioned snapshot, so they do not
affect `context` provenance or executability.

The numeric fields the strategist reads (`quantity`, `avg_entry_price`,
`unrealized_pnl`, `notional` on a position; `size`, `entry_price`, `stop_loss`
on the trade) must be finite numbers when present; a malformed value is rejected
with `422` before dispatch, so a bad payload cannot crash the strategist role
and let the remaining roles approve a trade without its veto.

## Where the context comes from

| Input | Source | Timestamp |
|---|---|---|
| `candles` | `candles` table, last 200 **closed** rows for `(exchange, symbol, timeframe)`, oldest first | `close_time` of the last candle |
| `portfolio` | newest `portfolio_snapshots` row (account-wide since migration 005, issue #511) | `timestamp` |
| `risk_limits` | the request body (configuration) | none, by design |

The `portfolio` payload is mapped from the snapshot row onto the role contract:
`total_equity`, `available_balance` (the snapshot's `cash_balance`), `position_value`,
`unrealized_pnl`, `realized_pnl`, `total_pnl` and `quote_currency`. The strategist
reads `total_equity` and `available_balance` for its hard risk-limit check; before
issue #517 the loader emitted the old `total_value`/`cash_balance` names and the
role saw zero equity.

An input counts as provided only when it carries a value. A mapping whose
entries are all `null` is missing evidence, not a limit: without that rule
`riskLimits: {"max_order_notional": null}` would leave the snapshot
`executableReady` with no risk limit behind it. `0` is a real limit (it
blocks every order) and still counts. A limit must also be a finite number:
`"not configured"`, `NaN`, `Infinity` and booleans are configuration-shaped
values that cannot gate an order, so they are treated as missing too.

Finally, a cap only counts under a name the risk layer actually reads
(`RISK_LIMIT_KEYS` in `core/ai/context.py`, taken from `RiskLimits` /
`ExposureLimits`, the automation rules and the strategist's veto check). A
numeric value is not a limit by itself — `{"max_order_notional": null,
"version": 2}` would otherwise satisfy the gate on a schema version.

"The last 200 closed rows" is enforced in the query on `close_time`, not assumed
from the write path: the candle store persists whatever it is handed, so the
still-forming bar can be present. It is not evidence yet, and selecting it would
either mark the whole series stale (its close time lies ahead) or — inside the
60 s clock-skew tolerance — let an unfinished bar support an executable verdict.
The bound is applied before the `LIMIT`, so a caller still gets a full window.

A read failure in either table is treated as missing evidence, never as an
excuse to guess: it is logged and the evaluation abstains.

## What gets persisted

`ai_decisions` has no free-form metadata column and adding one would be a
migration, so the payload is appended to the decision's `reasoning` after a
`Context snapshot:` marker, serialized as JSON with sorted keys — readable in an
incident, parseable by a script. This happens on **both** persistence paths: an
abstention and a completed evaluation.

The payload has two halves. `snapshot` is the provenance metadata (version,
timestamps, ages, missing and stale inputs, `executableReady`). `evidence` is the
data that was actually evaluated: the risk limits and the portfolio in full, and
a summary of the candle window (`count`, first/last close time, last close).
Metadata alone answers "how old and how complete", never "which cap" — and the
limits arrive only in the request, so a cap that moved from 500 to 100000 is
otherwise unrecoverable after the fact. The series is summarized rather than
stored bar by bar: 200 bars would bloat the row without making the audit more
precise.

Without it an abstention row would say only "no market data", and the reasons
that matter for an audit — which inputs were checked, how old they were, what
was missing — would exist only for as long as the HTTP response was kept. With
`buildContext: false` there is no snapshot, so nothing is recorded.

## Response additions

| Field | Meaning |
|---|---|
| `context` | The snapshot the decision was built from, or `null` when assembly was disabled |
| `abstained` | `true` when the consensus is not executable |
| `abstainReasons` | Why it is not executable, one line per unusable input |
| `roleFailures` | Roles that errored, with provider and model |

The snapshot itself carries the provenance:

```json
{
  "version": 2,
  "builtAt": "2026-11-24T11:00:00+00:00",
  "maxAgeSeconds": 3600,
  "marketSymbol": "BTCUSD",
  "exchange": "bitfinex",
  "dataAgeSeconds": 42.5,
  "canRun": true,
  "executableReady": false,
  "missing": ["risk_limits"],
  "stale": [],
  "inputs": [
    {
      "name": "candles",
      "provided": true,
      "required": true,
      "usable": true,
      "asOf": "2026-11-24T10:59:00+00:00",
      "ageSeconds": 60.0,
      "missingReason": null
    }
  ]
}
```

The snapshot keys are camelCase, like the rest of the `/api/ai` contract: it
is served as plain JSON, so FastAPI's alias serialization does not reach
inside it and the keys are fixed where the payload is built
(`core/ai/context.py`). `dataAgeSeconds` is the age of the **oldest usable**
input, so one stale input cannot hide behind a fresh one.

## Dashboard

`AiEvaluationPanel` renders three things beyond the verdicts:

- an **ABSTAINED — not executable** notice with the server's reasons whenever
  `abstained` is true;
- a **context provenance strip** (snapshot version, exchange/market symbol,
  oldest input age, per-input usability with age) under the consensus card;
- a **role failures** list, so a role that timed out is visible instead of
  silently missing from the verdict count.

## Tests

`tests/test_ai_evaluation_context.py` pins the guarantees:

- the pure classifier in `core/ai/context.py` (fresh / missing / stale /
  undated / future-dated inputs, configuration without a timestamp);
- empty or stale market data → `NEUTRAL`, `abstained`, and **no provider call**;
- missing risk limits → roles run, consensus clamped to `NEUTRAL`;
- complete context → the provider's `BUY` survives;
- the server snapshot, not the request body, feeds the pipeline;
- `buildContext: false` keeps the legacy contract;
- failed roles are reported in `roleFailures`.

## Known gaps

Indicators have no authoritative server-side source yet either, and the
`core/indicators/` calculators are not wired into the context assembly. With
`buildContext: true` no indicators reach the roles at all; deriving them from
the authoritative candle series is the follow-up that lets them count as
evidence.

Risk limits have no authoritative server-side source yet (`RiskLimits` in
`core/risk/limits.py` is never instantiated outside a request body). Until
that exists, a request that omits `riskLimits` can never be executable — by
design, rather than by inventing a source.
