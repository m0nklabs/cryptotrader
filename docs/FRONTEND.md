# Frontend (dashboard skeleton)

This repo includes a minimal frontend skeleton under `frontend/`.

## Goals

- Sticky header + sticky footer
- Panel-based dashboard layout
- Minimalistic UI with small font sizes
- Dark mode (toggle in header)
- Everything expandable/collapsible (panels)

## Run locally

From repo root:

- `cd frontend`
- `npm install`
- `npm run dev`

Open:

- `http://localhost:5176/`

If you run the dev server on a machine in your LAN, you can also open it via that machine's IP address.
Example (if your machine IP is `192.168.1.6`):

- `http://192.168.1.6:5176/`

## Dark mode

The dashboard includes a simple theme toggle in the header.
Theme state is stored in `localStorage` under the key `theme` and applied by toggling the `dark` class on the document root.

## Build

- `cd frontend`
- `npm run build`
- `npm run preview`

Note: the dashboard uses relative paths and is proxied by Vite to the FastAPI backend.

## Chart zoom (mouse wheel)

The candlestick chart supports mouse-wheel zoom:

- Scroll up: zoom in (fewer candles)
- Scroll down: zoom out (more candles)

This adjusts the candle window size fetched from `/api/candles`.

Candles are also streamed in near real-time via Server-Sent Events (SSE) on `/candles/stream`.

Live prices are streamed via WebSocket on `/ws/prices`.

Note: Candle WebSocket streaming is currently enabled for Bitfinex only (`CANDLE_WS_SUPPORT`). Other exchanges rely on polling for chart candles, while live price updates still use `/ws/prices`.

## Chart timeframe

The chart supports selecting the candle timeframe (e.g. `1m`, `5m`, `1h`) via the timeframe dropdown in the Chart panel header.

## Chart alert markers

The dashboard Chart view and the dashboard Chart panel render `ChartWithAlerts.tsx`,
which wraps `CandlestickChart.tsx` and passes the symbol's alerts from `useAlerts`.
`frontend/src/lib/alertMarkers.ts` turns every **enabled, triggered** alert for the
chart symbol into a marker snapped forward to the first candle at or after
`triggered_at` (or the last candle when the trigger is newer than the data):
`price_above`, `rsi_overbought` and `macd_cross_down` draw an arrow down above the bar
(red), the other conditions an arrow up below the bar (green), labelled with the
condition and threshold. Disabled, untriggered or other-symbol alerts have no
marker; an alert-fetch failure only drops the markers and never hides the chart.
Both chart surfaces map candle timestamps to seconds before passing them
(`Math.floor(t / 1000)`), which the marker snapping relies on; the Chart view now
does this too (#544).

Note: for “deep history” backfills, `1m` can be limited depending on the exchange/symbol. In that case, ingest a higher timeframe (e.g. `1h`, `4h`, `1d`) and select it in the UI.

## Observability: view error boundaries

The dashboard ships two React error boundaries, so a rendering bug degrades one
region of the UI instead of blanking the whole page.

| Boundary | Where | Catches | What the operator sees |
|---|---|---|---|
| Per-view boundary | `<main>` in `frontend/src/App.tsx`, keyed on `activeView` | A render error inside the currently selected view | Inline panel: "This view failed to render", the view id, the error message and a "Retry this view" button. Sidebar, header and footer stay usable. |
| App-shell boundary | `frontend/src/main.tsx`, around `<QueryClientProvider><App /></QueryClientProvider>` | A render error in the shell itself (sidebar, header, providers) | Full-page "The dashboard failed to start" panel with the error message plus "Try again" and "Reload page". |

Both fallbacks are styled with the FLIP tokens from `frontend/src/index.css`
(`--panel`, `--line`, `--danger`, `--muted`, …), so they follow the light/dark
theme. Keep it that way: no literal colours in fallback UI.

### Behaviour notes

- The per-view boundary carries `key={activeView}`. Switching views remounts it
  and clears a latched error, so one broken view cannot pin the dashboard in an
  error state. Do not remove that key.
- "Retry this view" resets the boundary state in place and re-renders the same
  view; if the cause is still present the fallback comes straight back.
- Both boundaries log to the browser console (`[ErrorBoundary]`, error plus
  component stack) — the first place to look when an operator reports a screen
  that used to work.
- These boundaries catch render and lifecycle errors. Async failures (a rejected
  fetch, an unreachable backend) are handled per view; aligning those onto
  `StatefulPanel`/`ViewWrapper` is item 2 of issue #170. Fourteen panels are migrated:
  `TradeHistory.tsx` renders both of its tables through `StatefulPanel`,
  `PortfolioDashboard.tsx` renders its open-positions table the same way,
  `Watchlist.tsx` renders its sidebar list, detail pane and items table through it,
  `OpportunityExplorer.tsx` renders its table with `filterPredicate` so a filter
  that matches nothing is distinct from an empty dataset, and `AlertManager.tsx`
  renders its alert list through `StatefulPanel`, with an empty message that
  separates an empty filter result from an empty alert list. `ArbitragePanel.tsx`
  renders its spread table through `StatefulPanel` as well, and
  `OpportunityScore.tsx` renders its score card, sparkline and breakdown through it,
  with a distinct empty message (`No signal available for <symbol>`). `AiConfigPanel.tsx`
  renders its Providers, Agent Roles and Prompts sections through `StatefulPanel`, with
  fetch errors shown instead of an empty list. `AiEvaluationPanel.tsx` renders the
  evaluation result, loading and error states through `StatefulPanel`; the form stays
  outside and its submit button reads `Retry` after a failed evaluation.
  `CoinDossier.tsx` renders its loading, error, empty and list states through
  `StatefulPanel`, with the empty state's queue button kept via `renderEmpty`; a failed
  latest fetch with no dossiers replaces the empty state, while an action error keeps
  the empty state and its queue button, or the loaded list, visible alongside the
  banner. `RateLimitPanel.tsx` renders its loading, error and empty states through
  `StatefulPanel` inside the card, with the refresh button available in every state
  and the real error message shown. `SystemPanel.tsx` renders its loading, error and
  empty states through `StatefulPanel` inside the card, with the header and status
  icon kept outside and the real error message shown. `CorrelationMatrix.tsx` renders
  its loading, error and empty states through `StatefulPanel`, with the lookback
  controls kept inside the loaded view. `MultiTimeframeView.tsx` renders its loading,
  error and empty states through `StatefulPanel` below the preset selector; loading now
  shows while candles are fetched, an all-charts failure surfaces an error, a partial
  failure shows a per-chart error placeholder beside the remaining charts, and stale
  responses from an earlier preset or symbol are ignored. In each, loading,
  empty, filtered-empty, backend-unavailable and error have one implementation, and
  a failed fetch no longer reads as an empty history, a flat book, an empty
  watchlist, an empty alert list, no spreads, a missing opportunity signal or
  no providers/roles, an idle evaluation trigger, no dossiers when the fetch failed or
  no rate limits, health data, correlation data or multi-timeframe charts when the
  fetch failed. `App.tsx`'s own view states — the
  dashboard Wallet card, the dashboard Chart panel and the Market Watch, Wallet and
  Opportunities views — also render through `StatefulPanel`. Keep
  panel controls outside the panel when
  hiding them would strand the operator (the Opportunity Explorer filter buttons and
  the Alerts filter inputs are the examples). The remaining ad-hoc copies are action
  states (form submit errors and buttons in OrderForm, BacktestRunner and
  ForecastPanel) and ForecastPanel's contextual status/error lines; migrate any new
  panel-state copy the same way, one component per change.

### Wired observability components

The previously unused observability components are wired (issue #513):

- `SystemPanel.tsx` and `RateLimitPanel.tsx` render in the System Status view
  (`VIEW_IDS.SYSTEM_STATUS`) as a two-column grid. `SystemPanel` reads
  `/system/health` through `useHealthCheck`; `RateLimitPanel` shows the exchange
  rate limits and `useRateLimit` now fetches the proxied `/api/ratelimit/status`.
- `ViewWrapper.tsx` wraps the Signals view list (`SignalList.tsx`), combining
  `ErrorBoundary`, `StatefulPanel` and `BackendUnavailable`: a render error in
  the list is caught by the wrapper's boundary instead of escaping to the view,
  and the list shows its fetch error and `No active signals - markets are neutral`
  through the shared state.

### Adding a new view under the boundary

Add the view id to `VIEW_IDS` in `frontend/src/nav.ts`, then render it inside the
existing boundary block in `App.tsx` — do not add another wrapper:

```tsx
{activeView === VIEW_IDS.MY_VIEW && <MyView />}
```

Nothing else is required: the surrounding `<ErrorBoundary key={activeView}>`
already covers it. Add a separate boundary only for an independent subtree that
should fail on its own (for example a chart canvas inside a panel); reuse
`ErrorBoundary` from `frontend/src/components/ErrorBoundary.tsx` with a local
fallback in that case.

## Run as a service (systemd --user)

This repo includes a user-level systemd unit:

- `systemd/cryptotrader-frontend.service`

Install + start:

- `systemctl --user link /home/flip/cryptotrader/systemd/cryptotrader-frontend.service`
- `systemctl --user daemon-reload`
- `systemctl --user enable --now cryptotrader-frontend.service`

Status / logs:

- `systemctl --user status cryptotrader-frontend.service`
- `journalctl --user -u cryptotrader-frontend.service -f`

The service serves the built UI via `npm run preview` on port 5176.

### Dashboard API (DB-backed candles)

To render charts from our Postgres `candles` table, run the FastAPI backend:

- Command: `python -m api.main` (binds to `127.0.0.1:8000`)

The frontend proxies:

- `/api/*` → FastAPI (with `/api` prefix stripped)
- `/candles/*`, `/market-watch`, `/gaps`, `/arbitrage/*`, `/dossier/*`, `/export/*`, etc. → FastAPI
- `/ws/*` → FastAPI (WebSocket)

Frontend API clients use the `const API_BASE = '/api'` convention, the alerts client
included (`/api/alerts/...`). `/alerts` without the prefix is not in the proxy list and
falls through to the SPA fallback, which answers 200 text/html instead of JSON.

If you need to proxy to a self-signed HTTPS backend in local development, set `VITE_DISABLE_SSL_VERIFY=true` before running the dev server.

### Legacy dashboard API (optional)

This repo also contains a legacy DB-backed helper API used in older iterations:

- Script: `python scripts/api_server.py` (binds to `127.0.0.1:8787`)
- Systemd unit: `systemd/cryptotrader-dashboard-api.service`

Install + start:

- `systemctl --user link /home/flip/cryptotrader/systemd/cryptotrader-dashboard-api.service`
- `systemctl --user daemon-reload`
- `systemctl --user enable --now cryptotrader-dashboard-api.service`

The unit loads `DATABASE_URL` from `/home/flip/cryptotrader/.env` (see `.env.example`).
