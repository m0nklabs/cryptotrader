# Changelog

## 2026-12-21
### Triggered alert markers on the candlestick chart (#170)
- `frontend/src/components/ChartWithAlerts.tsx` wraps `CandlestickChart.tsx` with
  `useAlerts({ symbol })` and is used by the dashboard Chart panel and the Chart view.
- `frontend/src/lib/alertMarkers.ts` maps enabled, triggered alerts for the symbol to
  chart markers (snapped forward to the first candle at or after `triggered_at`, or
  the last candle), with arrows above/below the bar labelled by condition and
  threshold. Disabled, untriggered or other-symbol alerts produce no marker, and an
  alert-fetch failure only drops the markers. `CandlestickChart.tsx` accepts an
  optional `alerts` prop and renders the markers with lightweight-charts
  `createSeriesMarkers`.
- The Chart view maps candle timestamps to seconds (`Math.floor(t / 1000)`) like the
  dashboard panel (#544); it previously passed millisecond values, which put every
  marker on the earliest visible candle.
- New `alertMarkers.test.ts` (6), `ChartWithAlerts.test.tsx` (2) and
  `CandlestickChart.test.tsx` (3, lightweight-charts mocked, marker effect and
  height-recreation path); App test for the Chart view candle time mapping. Full
  suite 141 passed, 0 skipped; `npm run build` rc=0.

## 2026-12-20
### Alerts API client uses the /api prefix (#534)
- `frontend/src/api/alerts.ts` now builds every URL from `const API_BASE = '/api'`
  (`/api/alerts/...`), matching the other API clients and the Vite `/api` proxy.
  Previously `/alerts/...` was not in the proxy list and fell through to the SPA
  fallback as 200 text/html, so `response.json()` failed and AlertManager could not
  load alerts in the built dashboard.
- New `alertsApi.test.ts` asserts every URL and method; `App.test.tsx` loads the
  Alerts view through the real hook and checks a `/api/alerts/` request.

### CorrelationMatrix and MultiTimeframeView states go through StatefulPanel (#170)
- `frontend/src/components/CorrelationMatrix.tsx` renders its loading, error and empty
  states through `StatefulPanel`; the minimum/maximum symbol guards stay outside and
  the lookback controls stay inside the loaded view.
- `frontend/src/components/MultiTimeframeView.tsx` renders its loading, error and
  empty states through `StatefulPanel` below the preset selector; loading now shows
  while candles are fetched, an all-charts fetch failure surfaces an error with the
  first failure's message, a partial failure renders a per-chart error placeholder
  beside the remaining charts, and stale responses from an earlier preset or symbol
  no longer overwrite newer state.
- New `CorrelationMatrix.test.tsx` covers the symbol guards, loading, error, empty
  states, matrix rendering and the lookback change. `MultiTimeframeView.test.tsx` is no
  longer skipped (SyncedChart stubbed) and covers charts, loading, the all-failed error,
  partial failure plus the empty state, the preset switch and stale-fetch handling.

### App view states go through StatefulPanel (#170)
- `frontend/src/App.tsx` renders the dashboard Wallet card, the dashboard Chart panel
  and the Market Watch, Wallet and Opportunities views through `StatefulPanel`, so
  their loading, error and empty states share one implementation; loading now uses the
  shared panel spinner and the existing empty/error texts are kept.
- `App.test.tsx` covers the wallet card and view (data, empty, error, pending), the
  chart panel (empty, error, pending, data), opportunities (data, empty, error) and
  market watch (data, empty, error).

### SystemPanel states go through StatefulPanel (#170)
- `frontend/src/components/SystemPanel.tsx` renders its loading, error and empty
  states through `StatefulPanel`; the card header and status icon stay outside the
  panel and the fetch error message is shown instead of a generic string.
- `SystemPanel.test.tsx` covers the empty state, a payload without `overall` and the
  real error message.

## 2026-12-19
### RateLimitPanel states go through StatefulPanel (#170)
- `frontend/src/components/RateLimitPanel.tsx` renders its loading, error and empty
  states through `StatefulPanel`; the refresh button stays visible in every state and
  the fetch error message is shown instead of a generic string.
- `RateLimitPanel.test.tsx` covers the loading state, the error message and the
  refresh action on error.

### CoinDossier states go through StatefulPanel (#170)
- `frontend/src/components/CoinDossier.tsx` renders its loading, error, empty and list
  states through `StatefulPanel`; a failed latest fetch with no entries now shows the
  error instead of the `No Dossiers Yet` empty state, the empty state keeps its Queue
  All Dossiers button through `renderEmpty`, and an action error keeps the empty state
  or the loaded list visible alongside the banner.
- New test `frontend/src/__tests__/CoinDossier.test.tsx` covers the loading, load-error,
  load-error recovery, empty, list, empty-state action error, loaded-list action error
  and failed-refetch states.

## 2026-12-18
### AiEvaluationPanel states go through StatefulPanel (#170)
- `frontend/src/components/AiEvaluationPanel.tsx` renders its loading, error, idle and
  decision states through `StatefulPanel`, with an explicit idle message; the submit
  button reads `Retry` after a failed evaluation.
- New test `frontend/src/__tests__/AiEvaluationPanel.test.tsx` covers the idle, pending,
  error and decision states.

### HTTP evaluation routes accept positions and a proposed trade (#520)
- `EvaluationRequest` gained optional `positions` and `proposedTrade` fields;
  `POST /api/ai/evaluate` and `/api/ai/evaluate/single` forward them to the strategist's
  role context in both context modes, so its hard max-positions, exposure and per-trade
  risk checks can fire for callers that supply them.
- Numeric position/trade fields must be finite numbers when present; malformed values
  return `422` before dispatch instead of crashing the strategist role (fail-open risk).
- `LLMRouter.evaluate_opportunity` adds `positions`/`proposed_trade` to the role context
  only when supplied. `docs/AI_EVALUATIONS.md` documents the fields; tests cover the
  route pass-through and the router context.

### AiConfigPanel states go through StatefulPanel (#170)
- `frontend/src/components/AiConfigPanel.tsx` renders its Providers, Agent Roles and
  Prompts sections through `StatefulPanel`; a failed fetch now shows the error instead
  of reading as `No providers configured` / `No roles configured`, and the prompts
  section shows an empty message when a selected role has no prompt versions.
- New test `frontend/src/__tests__/AiConfigPanel.test.tsx` covers loaded, empty and
  error states and the selected-role prompts.

### SystemPanel, RateLimitPanel and ViewWrapper wired into the dashboard (#513)
- The System Status view now renders `SystemPanel` (health) and `RateLimitPanel`
  (exchange rate limits) instead of an inline key/value summary; `useRateLimit`
  calls the proxied `/api/ratelimit/status`.
- The Signals view list moved to `SignalList.tsx` and renders through `ViewWrapper`
  (ErrorBoundary + StatefulPanel + BackendUnavailable): a render error in the list
  is caught by the wrapper's boundary instead of escaping to the view, and the
  error and empty states share one implementation.
- New tests: `SystemPanel.test.tsx`, `RateLimitPanel.test.tsx` and
  `ViewWrapper.test.tsx` (11 tests).

### Migration runner explains ownership failures; live procedure documented (#518)
- `scripts/apply_migrations.py` prints an actionable hint when a migration fails on table
  or sequence ownership (the live `cryptotrader` role is not the owner of the existing
  objects), pointing at the procedure in `docs/OPERATIONS.md`.
- `docs/OPERATIONS.md` gained a "Database migrations" section: backup first, apply as the
  `postgres` owner in the `pg-shared` container with `ON_ERROR_STOP=1`, and verify the app
  role's access afterwards. The procedure writes the backup to a private `mktemp` file
  and gates on a successful `pg_dump` plus
  `pg_restore --list` validation, runs each file with `--single-transaction`, and
  distinguishes the live `pg-shared:5432` database from the compose
  `cryptotrader-postgres:50432` references elsewhere in the document.

### OpportunityScore states go through StatefulPanel (#170)
- `frontend/src/components/OpportunityScore.tsx` now renders its signal through
  `StatefulPanel` instead of its own loading, error and empty blocks; a missing
  signal shows `No signal available for <symbol>` and a failed fetch shows the
  shared error state.
- New test `frontend/src/__tests__/OpportunityScore.test.tsx` covers the rendered
  signal, the empty state and the fetch error.

### AI portfolio context uses the keys the strategist reads (#517)
- `api/routes/ai.py:_load_portfolio_context` now returns `total_equity` and
  `available_balance` (mapped from the snapshot's `cash_balance`) plus
  `position_value`, `unrealized_pnl`, `realized_pnl`, `total_pnl` and
  `quote_currency`. The strategist role reads `total_equity`/`available_balance`;
  before this it saw zeros, so the per-trade and exposure risk-limit checks
  could not fire.
- AI evaluation tests now mock the real payload shape, and
  `tests/test_ai_portfolio_context.py` feeds the loaded payload through
  `format_portfolio_state` into the strategist's risk check.

## 2026-12-17
### Portfolio snapshots use one shape in schema.sql and migration 005 (#511)
- `db/schema.sql` now defines `portfolio_snapshots` with migration 005's columns
  (`timestamp`, `total_equity`, `position_value`, `total_pnl`, `quote_currency`)
  instead of the legacy `exchange`, `total_value`, `positions_value`,
  `snapshot_time` shape.
- Migration `005_portfolio.sql` converts an existing legacy table in place:
  renames the columns, backfills `total_pnl` from unrealized + realized P&L,
  drops the legacy `exchange` column and creates the `timestamp` index. The
  numeric columns keep the legacy `DECIMAL(30, 10)` precision so conversion can
  never overflow or round an existing value. Running
  the migration on a database initialized from the old schema now works instead
  of failing on the missing `timestamp` column.
- The AI evaluation context loader reads the new columns (newest snapshot,
  account-wide); the `/portfolio/*` read and write routes no longer hit the
  column mismatch.
- Integration tests run psql with `ON_ERROR_STOP=1` so a failed schema or
  migration statement can no longer pass silently, and cover the legacy-table
  conversion. `tests/test_schema.py` asserts schema.sql and migration 005 agree
  on the portfolio_snapshots columns.

## 2026-12-16
### Arbitrage panel uses the shared state wrapper (issue #170, item 2)
- `ArbitragePanel.tsx` renders its spread table through `StatefulPanel` instead
  of its own loading and error returns. The heading stays visible in every state,
  a failed fetch now shows the real error message instead of a static line, and
  an empty result keeps the "No cross-exchange spreads above threshold." message.
- Covered by `frontend/src/__tests__/ArbitragePanel.test.tsx` (populated, empty
  and failed fetch); `docs/FRONTEND.md` lists the migrated panels.

### Alerts list uses the shared state wrapper (issue #170, item 2)
- `AlertManager.tsx` renders its alert list through `StatefulPanel` instead of
  hand-rolled loading, error and empty branches. A failed fetch now shows the real
  error instead of a generic line, and an empty result with a filter active says
  "No alerts match the current filter" instead of inviting the operator to create
  their first alert.
- The filter inputs and the create control stay outside the state wrapper, so a
  filter that matches nothing never hides them.
- Covered by `frontend/src/__tests__/AlertManager.test.tsx` (populated, empty,
  filtered-empty and failed fetch); `docs/FRONTEND.md` lists the migrated panels.

## 2026-12-15
### Orders can be retried without duplicating (#492)
- `POST /orders` accepts an optional `client_order_id`. A repeat with the same id from
  the same client and with the same request returns `200` with the **original order**
  instead of placing a second one, so a client that timed out can safely retry. The same
  id with a different body is refused with `409 idempotency_conflict` rather than
  silently returning the first order.
- The scope is per client, so two credentials may pick the same id without colliding,
  and an order without a `client_order_id` behaves exactly as before.
- The registry is process-local, matching the paper executor: after a restart neither
  knows the order, so there is nothing to replay. Making it survive a restart means
  making the order state durable first — see `docs/ORDER_IDEMPOTENCY.md`.

## 2026-12-14
### CI jobs are bounded (#499)
- Every job in `.github/workflows/ci.yml` declares `timeout-minutes` (backend and
  frontend 20, autofix 15). A job that wedges now fails at that point instead of
  holding the merge gate open indefinitely; the suite itself finishes in under a
  minute, so the ceiling only catches something genuinely stuck.
- This does not explain the *other* half of #499 — a run that never dispatches any
  jobs at all, which happens before this file is read — and that stays with the
  runner pool.

## 2026-12-13
### Inbound requests are throttled (#496)
- `api/ratelimit.py` puts a token bucket in front of every route: `600` reads and
  `60` writes per minute per identity by default, with an explicit burst allowance.
  Before this, nothing limited inbound requests on a socket bound to `0.0.0.0`, so a
  looping client could fill `paper_orders` without ever being refused.
- Refusals are `429` with `Retry-After` and the same structured body as the
  authentication refusals: `{"error": "rate_limited", "retryable": true}`.
- Identity is the **client address**, not the presented credential: an unvalidated key
  prefix is caller-controlled, so rotating fake keys would buy a fresh bucket per
  request. `X-Forwarded-For` is read only when the request comes from the local proxy.
  `/health`, `/healthz`, `/ws` and the documentation paths are never throttled.
- Bucket state is bounded: identities that are silent for 60 s **and** fully
  replenished expire, and the map is capped at 10 000, so rotating addresses cannot
  grow memory without limit. Expiry runs on a timer rather than per request, so a
  flood cannot make every other caller pay for the sweep.
- Behind the local proxy the **last** forwarded hop is used, because the proxy appends
  it; the first entry is caller-supplied and rotating it would buy a fresh bucket.
- Settings are validated: a non-numeric, non-finite, non-positive or sub-one value is
  ignored in favour of the default with a warning, so a typo in `.env` cannot turn a
  refusal into a 500 or silently switch the limit off.
- Settings, the refusal contract and the limitations (in-memory, per-process) are in
  `docs/RATE_LIMITING.md`. The test suite runs with throttling off so a long run does
  not refuse its own requests.

## 2026-12-12
### The wallet card tells the truth about its source (#491)
- `GET /wallet/balances` now returns `"source": "mock" | "bitfinex"` next to
  `wallets`. Without a Bitfinex key it answers with three fabricated rows
  (10000 USD / 0.5 BTC / 2 ETH) that were indistinguishable from a funded
  account.
- The dashboard wallet panel is enabled again — it had been hardcoded off with
  "Wallet service not yet deployed", which stopped being true when the endpoint
  landed — and it labels mock rows as `MOCK, not real money`.
- Existing consumers keep working: `wallets` is unchanged, `source` is additive.

### Mutating API endpoints require a scoped key (#426)
- `POST /orders`, `DELETE /orders/{order_id}` and `POST /positions/{symbol}/close`
  now require `Authorization: Bearer <key>` with the `paper:write` scope. Requests
  from this host are trusted without one, because the dashboard reaches the API
  through the Vite proxy and holds no credential of its own.
- A loopback socket is not sufficient on its own: the proxy listens on `0.0.0.0`
  and forwards from `127.0.0.1`, so a LAN client would otherwise borrow its address.
  The proxy now sends `X-Forwarded-For` (`xfwd: true`) and a request is trusted only
  when the forwarded chain is local too. **Consequence:** the dashboard can place and
  cancel orders from the host, but not from a browser on another machine, until it
  has a session of its own.
- Keys are stored as SHA-256 hashes in `CRYPTOTRADER_API_KEYS`, so a leaked `.env`
  yields no usable credential. Issue one with
  `.venv/bin/python -m api.auth generate <name> "paper:write"`.
- Refusals are structured and non-retryable: `auth_required` (401),
  `invalid_key` (401), `scope_missing` (403), each with `retryable: false`.
- Documented in `docs/API_AUTH.md`, including the residual risk: a compromised
  local process can still write, reads remain open, and there is no inbound rate
  limit or idempotency yet.
- A browser request from an origin other than the configured dashboard is refused
  even from loopback: an HTML form on any page can POST to `127.0.0.1` without a
  bearer header. `CRYPTOTRADER_DASHBOARD_ORIGINS` lists what is trusted, and the whole
  origin is compared, not its port.
- Successful mutations are attributed **write-ahead**: the actor and the requested
  order are written to `order_audit_log` before the order executes, the outcome is
  filled in on the same row afterwards, and a mutation whose record cannot be written
  is refused with `503 audit_unavailable`. A paper order can therefore now fail for
  database reasons, which it previously could not — the operator decided the record
  comes first (`docs/OPERATOR_DECISIONS.md`).
- Rows left `PENDING` by a crash are logged at ERROR on startup with their actor and
  order id, and left for reconciliation rather than guessed at.
- A refused mutation is recorded as `REFUSED` on the same row, so the trail
  distinguishes "asked and denied" from "never asked".
- Covered by `tests/test_api_auth.py`: HTTP-level checks on all three routes from a
  non-loopback client (401 without a credential, 403 with a read-only one), so a
  no-op guard cannot pass by accident.
### Bitfinex wallet reads work with real API keys
- `BitfinexClient.get_wallets()` signed an empty request body while sending `{}`,
  so Bitfinex rejected the call with HTTP 500 `["error",10100,"apikey: invalid"]`.
  That reads as a bad key and hid the real cause; it stayed invisible because the
  wallet card falls back to mock balances when no credentials are configured, and
  because the existing test mocked `requests.post` and never compared the
  signature with the body.
- The signature now covers the body that is sent, and
  `tests/test_bitfinex_client_auth.py` recomputes the signature from the posted
  body so this cannot regress silently. Verified end-to-end against a real
  sub-account key: `GET /wallet/balances` reports the exchange wallet it holds.
### Opportunity Explorer separates "no data" from "filter matches nothing" (issue #170, item 2)
- `OpportunityExplorer.tsx` renders its table through `StatefulPanel` and uses the
  `filterPredicate`/`filteredEmptyMessage` pair, so the two empty cases are no
  longer the same message: an empty dataset says "No opportunities found", while a
  BUY/SELL filter that matches nothing says which filter matched nothing.
- Loading and error states also moved into the table area instead of replacing the
  whole widget, so the ALL/BUY/SELL controls stay reachable when a filter empties
  the table. Previously the early returns hid them, which was a dead end.
- Covered by `frontend/src/__tests__/OpportunityExplorer.test.tsx` (populated,
  empty, filtered-empty and failed fetch); `docs/FRONTEND.md` lists the migrated
  panels.

## 2026-12-11
### Watchlists use the shared state wrapper (issue #170, item 2)
- `Watchlist.tsx` renders its sidebar list, its detail pane and its items table
  through `StatefulPanel` instead of hand-rolled branches. The detail pane's
  `isLoading` value was already fetched but never used, so a slow detail request
  showed "Select a watchlist or create a new one".
- A failed watchlists fetch used to render an empty sidebar with no message,
  which reads as "you have no watchlists" and hides the outage. Both the list and
  the detail request now surface their error.
- Covered by `frontend/src/__tests__/Watchlist.test.tsx` (populated, empty, failed
  list and failed detail); `docs/FRONTEND.md` lists the migrated panels.

## 2026-12-10
### Portfolio open positions use the shared state wrapper (issue #170, item 2)
- `PortfolioDashboard.tsx` renders its open-positions table through `StatefulPanel`
  instead of a hand-rolled loading/empty pair, the same way Trade History now does.
- A failed positions fetch used to render "No open positions", which reads as a flat
  book and hides the outage; it now shows the error, and an unreachable backend is
  reported as unavailable rather than empty.
- Covered by `frontend/src/__tests__/PortfolioDashboard.test.tsx` (populated, empty
  and failed-fetch states); `docs/FRONTEND.md` lists both migrated panels and the
  pattern for the rest.

## 2026-12-09
### Trade History panels use the shared state wrapper (issue #170, item 2)
- `TradeHistory.tsx` now renders its two tables (executed trades and the order
  audit log) inside `StatefulPanel` instead of re-implementing the loading and
  empty branches inline. Loading, empty, backend-unavailable and error states now
  have one implementation per panel.
- The operator-visible difference: a failed fetch used to render "No trades found",
  which is indistinguishable from a healthy account with no history. It now shows
  the error, and an unreachable backend reports as unavailable rather than empty.
- Covered by `frontend/src/__tests__/TradeHistory.test.tsx` (populated, empty and
  failed-fetch states); `docs/FRONTEND.md` records the migration and the remaining
  work. The other components still carry their own copies — one per change.

## 2026-12-08
### Realtime stream translates Bitfinex symbols per market (issue #473)
- `api/websocket/bitfinex.py` no longer prefixes `t` blindly. It now reuses
  `core.market_data.bitfinex_symbols.normalize_bitfinex_symbol`, so a subscription to
  `AVAXUSD` goes out as `tAVAX:USD`, which is the only identifier Bitfinex accepts for
  that market on the stream. The concatenated shape answers with an error event, which
  PR #477 made visible but did not fix.
- The published price messages keep the internal, concatenated identity (`AVAXUSD`),
  taken from the requested set rather than by stripping the exchange prefix, so the
  candle identity is unchanged and a colon market cannot leak `AVAX:USD` into the feed.
- An acknowledgement for a symbol that was never requested is logged at `WARNING` and
  still published in its trailing form, instead of being tracked silently as a foreign
  symbol.
- Covered by `tests/test_websocket_clients.py`; documented in `docs/WEBSOCKET.md`.

## 2026-11-27
### Dashboard view error boundaries (issue #170)
- Each dashboard view now renders inside its own `ErrorBoundary`
  (`frontend/src/App.tsx`), keyed on the active view id: a render error in one
  view degrades to an inline "This view failed to render" panel with a
  "Retry this view" button instead of blanking the whole dashboard. Switching
  views remounts the boundary and clears the latched error.
- New `frontend/src/components/ViewErrorFallback.tsx` renders that panel from
  the FLIP CSS tokens, so it follows light/dark mode without hardcoded colours.
- New last-resort boundary in `frontend/src/main.tsx` around the app shell:
  if the shell itself throws, the operator gets a full-page "The dashboard
  failed to start" panel with the error message plus "Try again" and
  "Reload page".
- Tests: `frontend/src/__tests__/ErrorBoundary.test.tsx` covers fallback
  rendering, recovery after retry, and the view-key reset. Per-view
  `StatefulPanel`/`ViewWrapper` adoption remains item 2 of the epic.
- Docs: `docs/FRONTEND.md` gains an "Observability: view error boundaries"
  section.

## 2026-11-26
### Rejected Bitfinex subscriptions are no longer silent (issue #473)
- `api/websocket/bitfinex.py` discarded every `{"event": "error", ...}` frame, so a symbol the
  exchange refuses to stream produced no log line, no status change and no price — a
  misconfigured market looked exactly like a healthy, quiet subscription. Bitfinex rejects the
  concatenated identifiers used by three markets (`tAVAXUSD`, `tDOGEUSD`, `tLINKUSD`) with
  `code=10300, msg=symbol: invalid`, which is what made this invisible rather than loud.
- The rejection is now logged at `ERROR` level with the exchange's code and message plus the set
  of requested symbols — the frame carries no symbol and replies cannot be paired to sends
  without racing live frames, so that set is the only honest correlation. The connection also
  publishes `status: "error"` on `/ws/prices`, a state the dashboard already renders but that no
  server path ever emitted before.
- Regression test `test_bitfinex_rejected_subscription_is_surfaced` drives the real message loop
  and asserts both the log record and the status event.
- Not covered here: the symbol *translation* part of #473 needs
  `core.market_data.bitfinex_symbols.normalize_bitfinex_symbol`, which ships with #472 and does
  not exist on `master` yet.

## 2026-11-24
### AI evaluations: server-side context and fail-closed abstention (issue #432)
- `POST /api/ai/evaluate` now assembles the evaluation context itself instead
  of trusting the client: the last 200 closed candles for the symbol from the
  candle store, the newest portfolio snapshot for the exchange, and the risk
  limits from the request. The dashboard previously sent only a symbol and a
  timeframe, so role output could look actionable without any market
  structure, holdings, exposure or risk limits.
- Nothing evaluated without evidence: an absent, stale or undated candle
  series means no role is queried, no provider cost is incurred and the answer
  is `NEUTRAL` with `abstained: true` and the reasons. A usable series with a
  missing or stale portfolio/risk limits still queries the roles but clamps
  the consensus to `NEUTRAL`. `BUY`/`SELL` now always carries timestamped
  evidence.
- The response gains `context` (version, per-input timestamps, ages, missing
  and stale inputs, `executableReady`), `abstained`, `abstainReasons` and
  `roleFailures`, so a decision can be audited after the fact. The snapshot
  uses the same camelCase keys as the rest of the JSON contract.
- New request fields `exchange`, `buildContext` (default `true`) and
  `maxContextAgeS` (default `3600`, server-capped at 7 days so a caller
  cannot widen the window until old data counts as fresh); `buildContext:
  false` restores the pass-through contract and reports `context: null`.
- Client-supplied `indicators` are ignored when the server assembles the
  context: there is no authoritative indicator source to replace them, and an
  unrecorded client input would contradict the provenance the snapshot claims.
- The AI evaluation panel shows the abstention reasons, the provenance strip
  and the failed roles.
- An input is only "provided" if it carries a value: a mapping whose entries
  are all `null` (`riskLimits: {"max_order_notional": null}`) counts as
  missing evidence, so it cannot make a consensus executable. Zero is a
  real limit and still counts.
- Documented in `docs/AI_EVALUATIONS.md`; covered by
  `tests/test_ai_evaluation_context.py`.
- Only **closed** candles are read: the candle write path persists whatever it
  is handed, so the context query bounds on `close_time`. Selecting the forming
  bar would either mark the series stale (its close time lies ahead) or, inside
  the clock-skew tolerance, let an unfinished bar support an executable verdict.
- The context snapshot is persisted together with the decision (embedded in
  `reasoning`, because `ai_decisions` has no metadata column and adding one is a
  migration), so an abstention can be audited afterwards instead of existing
  only in the HTTP response.
- The persisted payload carries the values that were evaluated, not only the
  provenance: the risk limits and portfolio in full and a candle-window
  summary. Metadata alone could not say which cap supported a verdict.
- A risk limit only counts as supplied when it is a finite number; `"not
  configured"`, `NaN`, `Infinity` and booleans are treated as missing, so they
  cannot make a consensus executable.
- It also has to be one of the cap names the risk layer reads, so a stray
  numeric key cannot stand in for a limit.

## 2026-11-23
### Paper order fill contract, single-order GET and a working orders panel (issue #163)
- `GET /orders`, `GET /orders/{order_id}` (new) and the `POST /orders`
  response now share one row contract: `mode` (`paper`), `requested_qty`,
  `filled_qty`, `remaining_qty`, `fill_ratio`, `avg_fill_price`, `fees`,
  `slippage_bps`, `created_at` and `filled_at`. The old `qty` / `fill_price`
  aliases are gone; every caller was updated in the same change.
- Two values are normalized by the API so a row cannot contradict itself: a
  resting limit order no longer reports its requested quantity as filled, and
  a `MISSED` order reports `avg_fill_price: null` instead of a price for a
  fill that never happened.
- The `status` filter accepts every executor state (`PENDING`, `FILLED`,
  `CANCELLED`, `PARTIAL`, `MISSED`); `PARTIAL` and `MISSED` orders were
  previously unfilterable.
- New `GET /orders/{order_id}` returns one order and answers an unknown id with
  the structured `{"error": "not_found", "message": ...}` 404 shape.
- Frontend: `listOrders()` reads `${API_BASE}/orders` with optional `symbol`
  and `status` parameters, so the orders panel finally shows placed orders.
  The dead `WALLETS_SERVICE_ENABLED` / `localhost:8101` stub is removed, and
  `OrdersTable` renders provenance, the fill fields and distinct colours for
  `PARTIAL` (`--info`) and `MISSED` (`--danger`).
- Documented in `docs/ORDER_STATUS_CONTRACT.md`; covered by
  `tests/test_api_paper_trading.py` (`TestOrderFillContract`).

## 2026-11-22
### Backtest equity is marked to market (issue #431)
- `BacktestEngine` now revalues the open position on every candle instead of
  carrying flat cash equity until a trade closes: total return, final equity,
  max drawdown, volatility and Sharpe are computed from marked equity, so an
  intra-trade excursion or a still-open position is no longer invisible.
- `BacktestResult` gains `realized_pnl`, `unrealized_pnl`, `open_position`
  (side/size/entry/mark/unrealized) and `end_of_run_policy`;
  `total_pnl == realized_pnl + unrealized_pnl` for every run.
- New `end_of_run_policy` (`mark_to_market` default, or `force_close`, which
  liquidates at the last close and appends the liquidation to `trades`); an
  unknown value is rejected with `ValueError`.
- Walk-forward folds inherit the marked basis: a position carried out of the
  warmup still marks only its in-window move, and `oos_decay`
  (`test_return / train_return`) is asserted as the sign-carrying ratio it is
  rather than as a non-negative value. Documented in `docs/BACKTESTING.md`.

## 2026-11-20
### Bitfinex symbol translation for colon-separated markets (issue #469)
- `core/market_data/bitfinex_symbols.py` translates internal symbols to the
  candles API symbol instead of blindly prefixing `t`. Bitfinex serves some
  markets only colon-separated (`tAVAX:USD`, `tDOGE:USD`, `tLINK:USD`) and
  answers the concatenated shape with an empty list, which made those series
  impossible to bootstrap: all nine `bitfinex-backfill@{AVAX,DOGE,LINK}USD-{1h,4h,1d}`
  instances failed every tick with `No existing candles found to resume from`.
- The split comes from the exchange's published pair list
  (`/v2/conf/pub:list:pair:exchange`); concatenated markets and already-valid
  API symbols keep their existing shape, and the stored candle identity is
  unchanged (`AVAXUSD` in the database).
- `bitfinex_backfill` and `bitfinex_gap_repair` now share that translation
  instead of carrying a copy each; regression tests cover all 23 configured
  symbols plus colon, prefixed and legacy forms.

## 2026-11-10
### CI coverage reporting (issue #470)
- `codecov.yml` at the repo root makes `codecov/patch` and `codecov/project` informational and
  ignores `docs/`, `tests/`, `scripts/`, `frontend/` and Markdown, so a diff that contains no
  coverable lines (documentation-only, frontend-only) no longer reports a red check.
- The upload step in `.github/workflows/ci.yml` pins `codecov/codecov-action` to a commit SHA
  (v7.1.1, `303a32d7`) instead of the mutable `v7` tag, so the uploader cannot change under CI
  unannounced. That SHA is the one `v7` already resolved to, so the pin is reproducibility only.
- The unit-test job measures `db`, `cex` and `strategies` in addition to `core` and `api` — the
  packages the test suite actually imports.
- The `frontend` job stays a separate job. Its steps were folded into the backend job by a bad
  edit during this work and restored; a frontend regression must not depend on the backend
  having passed first.
- Resolved blocker: the repository was deactivated in Codecov ("This repository has been
  deactivated" on `app.codecov.io/github/m0nklabs/cryptotrader`), so uploads were accepted but
  no status was posted. It is active again — `codecov/patch` reported from the `codecov` app on
  the head of PR #472 (2026-11-20), so the upload now surfaces as a real check.

## 2026-09-07
### On-demand model hosting with idle-unload (forecasting lane)
- The always-on API process no longer has to keep the TimesFM model resident:
  with `TIMESFM_IDLE_UNLOAD` (seconds, `0` = disabled) a daemon watchdog drops
  the model after that many seconds without a successful forecast, and the
  next forecast/status request transparently reloads it (~2-7 s on CPU).
  Motivation: the idle process held ~1468 MiB of GPU 0 around the clock while
  competing with ComfyUI/Frigate/CI on the shared GPU pool.
- `TimesFMService.unload()` (idempotent, thread-safe, clears the load-failure
  cooldown), last-use tracking (`load()` stamps it, every successful
  `forecast()` refreshes it; the `load()` fast path does not, so status polls
  never keep an idle model resident), and a single per-service watchdog
  polling every `min(30 s, ttl/4)`.
- `GET /forecast/status` now also reports `idle_seconds` (seconds since last
  use; `null` while unloaded) and `idle_unload_seconds` (configured TTL).
- New env knob `TIMESFM_IDLE_UNLOAD` (default `0`); recommended deployment
  value `900` (15 min). Documented in `.env.example` and `docs/FORECASTING.md`.

### Wallet endpoint on the main API (issue #452)
- Add `GET /wallet/balances` to the main API (`api/routes/wallet.py`): the
  dashboard wallet card works through the vite `/api` proxy again. Same
  contract as the legacy helper (`{"wallets": [{type, currency, balance,
  available}]}`, mock balances in paper-trading mode, real Bitfinex balances
  with credentials), upstream failures surface as HTTP 502.
- The legacy helper on :8787 keeps serving the same endpoint.

## 2026-09-06
### TimesFM 3.0 backend (new default)
- Add TimesFM 3.0 support to the forecasting lane behind the existing
  `TimesFMService` interface: `timesfm3.TimesFM3Evaluator` with one
  `predict_batch(..., return_quantiles=True, use_symmetric_averaging=False, make_positive=True)`
  call per forecast; 3.0 quantiles are 9 columns (`p10=0`, `p50=4`, `p90=8`)
  vs 2.5's 10 columns (`p10=1`, `p50=5`, `p90=9`), both surfacing identical
  p10/p50/p90 API contracts.
- New env knob `TIMESFM_BACKEND` (`auto` | `timesfm2_5` | `timesfm3`, default
  `auto`; explicit value wins, `auto` derives the backend from the model id).
- Flip the default `TIMESFM_MODEL_ID` to `google/timesfm-3.0-pytorch`; its
  weights carry `timesfm-non-commercial-license-v1.0` (non-commercial only) —
  deliberate operator choice for this personal self-hosted deployment;
  Apache-2.0 2.5 stays selectable via `TIMESFM_MODEL_ID`/`TIMESFM_BACKEND`.
- Preload/lifecycle paths are backend-agnostic; unit tests cover both backends
  with stubs (39 passing). New docs page `docs/FORECASTING.md`.

## 2026-06-15
### Removed
- Remove orphan CI/ops tooling `scripts/merge_routing.py` and its tracked state file `.merge-routing-state.json` (issue #384).
  The script used the `gh` CLI to label and `--admin` squash-merge Dependabot / GitHub-Actions PRs, and had no consumer in CI workflows, systemd units, Docker compose, the `Makefile`, any Python module, or any tracked test.
  Tracked git history is preserved (plain `git rm`, no rewrite). The five follow-up hermes branches (`issue-44bda50e-merge-routing-dedup`, `issue-748187c0-merge-routing-deprecation`, `issue-t_3b25ebe8-routing-timeout`, `issue-t_c9b7857d-merge-routing-missing-pr`, and the original PR #378) remain for traceability.

## 2026-06-01
### Frontend Dependencies
- Restore PR #320 by rebumping `frontend` `react-dom` from `^19.2.4` to `^19.2.6` and revalidate the dependency update with the frontend Vitest suite and production build.

### Paper Execution PR Repair
- Capture the last PR #325 local drift by keeping the execution API route unmounted in `api.main` and finalizing the shared execution-risk dataclasses in `core.ai.types`.
- Isolate walk-forward strategy instances per phase, reject non-positive orchestrator position sizes before execution, allow zero-priced backtest exits, remove hardcoded disposable Postgres ports from integration tests, and tighten the related regression tests/docs.
- Simplify backtest position-size state to a single scalar `Decimal`, keep strategy-comparison resets type-stable, and sample representative RSI windows in lookahead tests to avoid quadratic CI work.
- Compare risk-limit position caps against quote-currency notional value, normalize paper-execution gate lookups against public string gate names, and add regression coverage for notional risk-limit rejection.

## 2026-05-31
### Walk-Forward Validation Fix
- Fix a post-merge regression in `core/strategy_eval/walk_forward.py` where warmup equity used `Decimal + float`, causing `TypeError` and breaking strict OOS walk-forward tests.
- Keep warmup-equity denominator computation in float space and remove stale unused locals from the fold setup path.

## 2026-05-28
### Paper Trading Hardening
- Store orchestrator position exposure as quote-currency market value after fills so position-size checks compare against the configured quote-denominated limits.
- Add causal timestamps to paper limit orders and market price updates so orders created after a price update cannot be filled by that earlier price.
- Keep pending limit orders without a fill price until `update_market_price()` fills them, and add lookahead-bias regression tests for order-book and paper-executor fills.

### Devcontainer
- Add the generated devcontainer feature lockfile to pin resolved Docker-in-Docker and Node devcontainer feature versions.

### Frontend Build Repair
- Fix the portfolio positions React Query call so the optional symbol argument is not mistaken for the query context under React Query v5.
- Add explicit leveraged-position result narrowing in the risk calculator so TypeScript can safely render effective size and margin requirements.

### Workflow Hardening
- Route `/agent` issue-comment parsing through a `COMMENT_BODY` environment variable in `.github/workflows/custom-agent.yml` so untrusted comment text is no longer interpolated directly into the shell script.

### Roadmap Audit
- Rewrite `docs/ROADMAP_V2.md` around the current implemented codebase, replacing stale skeleton/planned claims with a realistic P0-P3 roadmap.
- Update `docs/TODO.md`, `docs/FEATURES.md`, and `docs/ARCHITECTURE.md` to stop referencing closed umbrella issues as active backlog and to separate implemented local features from unproven production/live-trading maturity.

## 2026-05-25
### Guardian Status Probe Hardening
- Collapse `check_guardian()` to a single authenticated `/v1/models` request per `/research/llm/status` probe instead of issuing separate availability and model-list calls from the same endpoint.
- Keep the no-key short-circuit path intact so cryptotrader still avoids unauthenticated Guardian polling when `GUARDIAN_API_KEY` is absent.

## 2026-05-25
### Research Script Cleanup
- Add ad-hoc Bitfinex market research scripts at the repo root and align them with the current `cex.bitfinex.api.bitfinex_client_v2.BitfinexClient` surface so they lint and compile cleanly before being committed.
- Keep the archived public-safe MARK1 agent snapshot under `scratch/copilot-agent-archive/` for reference alongside the repo-local agent centralization work.

## 2026-05-25
### Copilot Agent Centralization
- Remove repo-local `.github/agents/` copies (`MARK1`, `monks`, `spock`, `trader`) and point the repo documentation at the canonical agents in `/home/flip/github-copilot-config/.github/agents/`.
- Move the support repos under `related-repos/`, ignore that parent directory in the main repo, and treat `market-data` plus `wallets-data` as cryptotrader-owned sibling repos instead of loose home-root projects.

## 2026-06-02
### Shared Postgres Defaults
- Pivot the Docker/Postgres defaults back to a single shared database for `cryptotrader_copilot` and `../cryptotrader_hermes`, using host port `50432`, shared storage at `/home/flip/postgres_data/shared`, and the same default database name.
- Update the env templates and Docker-facing docs to describe the shared DB container plus the requirement to keep non-DB host ports separated by workspace.

### Dual-Stack App Port Matrix
- Parameterize the backend, frontend, and legacy helper around a Copilot 50k-range default (`50000`, `50176`, `50787`) with documented Hermes 51k-range overrides (`51000`, `51176`, `51787`).
- Add compose wiring, startup-script defaults, and dedicated systemd templates for Copilot and Hermes stacks while keeping `INGESTION_PORT` reserved for a future standalone market-data daemon.

### Systemd Runtime Repair
- Fix the Copilot and Hermes system-scope unit templates so they can access repo working directories under `/home/flip` instead of failing at `CHDIR`.
- Document the runtime prerequisites for those units: a repo-local `.venv` plus installed frontend `node_modules` before enabling the services.

## 2026-02-05
### Multi-Brain AI Architecture (Epic 3 — #205)
- Add `core/ai/` module skeleton — Role-Based Mixture of Agents architecture
- Add provider adapters: DeepSeek (R1/V3.2), OpenAI (o3-mini), xAI (Grok 4), Ollama (local)
- Add agent roles: Screener, Tactical, Fundamental, Strategist with domain-specific prompts
- Add `LLMRouter` for parallel role dispatch with usage tracking
- Add `ConsensusEngine` with weighted voting and hard VETO support
- Add `PromptRegistry` with versioning and default system prompts (from research doc 08)
- Add frontend skeleton: `AiConfigPanel.tsx`, `aiStore.ts`, `api/ai.ts` (12 TypeScript types + 6 API functions)
- Add DB migration `001_ai_tables.sql`: `system_prompts`, `ai_role_configs`, `ai_usage_log`, `ai_decisions`
- Add AI provider env vars to `.env.example` (DEEPSEEK, OPENAI, XAI, GOOGLE, OLLAMA)
- Update `docs/ARCHITECTURE.md` with AI pipeline step and module reference
- Update `docs/ROADMAP_V2.md` — Epic 3 upgraded to 🟠 High with full architecture breakdown
- Research basis: m0nklabs/market-data PR #14 (8 benchmark docs)

## 2026-02-02
### Frontend Improvements
- Add Market Watch view with live price updates, 24h change %, RSI, and EMA trend indicators
- Enhance Signals view with color-coded signal cards showing RSI, MACD, and EMA crossover signals
- Improve Opportunities view with detailed signal breakdowns and clickable symbols
- Add `useMemo` for chart candle sorting to fix lightweight-charts assertion errors
- Disable wallet service calls (port 8101 not deployed) to prevent NetworkErrors
- Add Paper Trading as separate nav section with dedicated Orders and Positions views
- Improve OrdersTable to support both paper trading and exchange order formats

### Backend API
- Add `/market-watch` endpoint returning prices, 24h stats, RSI, and EMA trends for all symbols
- Enhance `/signals` endpoint to scan all symbols with multi-indicator scoring (RSI, EMA, MACD)
- Add `/research/{symbol}` endpoint for comprehensive technical analysis with LLM integration
- Add `/research/llm/status` endpoint to check Ollama availability
- Fix `/gaps/summary` SQL to use correct column names (`open_time` vs `open_time_ms`)

### New Core Modules
- Add `core/signals/reasoning.py` - Technical analysis engine with rule-based recommendations
- Add `core/signals/llm.py` - Ollama integration for natural language trading explanations

### Configuration & Documentation
- Add port management section to `.github/copilot-instructions.md`
- Document systemd services for frontend (user) and market-data (system)
- Add debug and test scripts in `scripts/`

## 2025-12-21
- Add `scripts/bitfinex_candles_smoke.py` to validate Bitfinex public candle downloads without a DB.
- Add minimal frontend dashboard skeleton under `frontend/` (sticky header/footer, panel layout, small fonts, dark mode, collapsible panels) and document it.
- Add a minimal settings popup in the header (cogwheel button) for dashboard controls.
- Update frontend dashboard skeleton to use an MT4/5-inspired dock layout while keeping panels collapsible.
- Add `docs/OPERATIONS.md` runbook for ports + systemd service management.
- Make the frontend dev server listen on all interfaces so it can be opened via LAN IP (e.g. `http://192.168.1.6:5176/`).
- Add a user-level systemd service for the frontend (`systemd/cryptotrader-frontend.service`) serving the built UI on port 5176.
- Add `--resume` workflow for candle backfill and gap repair to avoid manual start/end micromanagement.
- Add Bitfinex candle gap detect/repair job (`python -m core.market_data.bitfinex_gap_repair`) and implement `CandleGapStore` in Postgres.
- Add Bitfinex historical candle backfill runner (`python -m core.market_data.bitfinex_backfill`) that writes to Postgres and logs job/run tracking.
- Implement PostgreSQL `PostgresStores` methods for candles and market-data job tracking (jobs/runs) using SQLAlchemy text queries.
- Add PostgreSQL storage skeleton (`core.storage.postgres`) with a single `PostgresStores` aggregator and `PostgresConfig` (structure only; no DB calls yet).
- Add `core.storage` no-op store stubs implementing persistence Protocols (raise NotImplementedError) to ease delegation without choosing a DB backend yet.
- Expand persistence boundary Protocols to cover new v2 DB tables (jobs/runs, gaps, portfolio snapshots, orders/fills, fee schedules) and export them via `core.persistence`.
- Expand v2 skeleton to be more complete (DB schema, core types, automation/risk/portfolio scaffolding).
- Add DB skeleton (`db/schema.sql`) and init helper (`python -m db.init_db`).
- Extend DB schema with opportunities, execution audit trail, and audit events; add persistence interface skeleton.
- Document concrete PostgreSQL-style tables for candles + indicator weights/signals; fix indicator DB write paths and remove stray research doc references.
- Add workspace VS Code setting to disable terminal GPU acceleration to prevent terminal crashes.
- Consolidate canonical docs to a minimal set under `docs/` and keep `docs/extract/` as an archive of imported historical notes.
- Treat `docs/*` as the authoritative spec set for delegation (do not require local-only `research/*`).
- Add initial `core/` module skeleton for delegated implementation (market data, fees, signals, execution; paper by default).
- Ignore `research/` in `.gitignore` and move canonical requirements into `docs/` (add `docs/TODO.md` and expand `docs/ARCHITECTURE.md`).
- Add `docs/ORCHESTRATION.md` and switch delegation references to `docs/*` (update issue #1 accordingly).
- Pivot project focus toward trading opportunities, technical analysis, and API autotrading (v2 direction).
- Add Copilot agent config at `.github/agents/monks.agent.md` and align repo to the `.github/agents` naming.
- Add `.gitignore` + `.env.example` to prevent committing secrets.
- Vendor in core TA module (`shared/technical_indicators.py`) and Bitfinex REST client (`cex/bitfinex/api/bitfinex_client_v2.py`) from the prior platform for the v2 foundation.
- Add `requirements.txt` and `.venv`-based local setup.
