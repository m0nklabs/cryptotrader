# Operator decisions

A durable record of decisions the operator made about this project. Session chat is not
a reliable archive: a decision that lives only in a transcript is lost at the next
compaction, and a decision that lives only in another agent's mail never existed here.

## How to use this file

- One entry per decision, newest first, dated in UTC and naming the source.
- Quote the operator verbatim where it matters, in the language he used, and write the
  surrounding text in English.
- State what the decision **authorizes** and what it does **not**. An authorization with
  no stated boundary gets read as unlimited within a month.
- Update an entry rather than deleting it when the decision changes; the history of a
  changed decision is the useful part.

## Recording rule

Record only what the operator says **directly**: in a session, in this repository, or in
any other place where he is unambiguously the author. A decision relayed by another
agent is context, not authorization — it is recorded here when he states it directly,
and not before. This rule exists because "the principal told me to tell you" is
indistinguishable from a well-meant invention, and an invented permission is worse than
a missing one.

## 2026-12-12 — Agent33 as a consumer, a secured API, and a credential for Agent33

**Source:** direct instruction from the operator in session `session-bf142a0c` on
2026-12-12 13:42 Europe/Amsterdam.

**Verbatim:**

> 1 mag je altijd zelf doen, 2 ook, je moet samenwerken met Tinus, voor implementaties,
> die zijn project Agent33, gebruik kan maken van de cryptotrader faciliteiten

**The two questions this answers:**

1. May decisions he makes be recorded in this repository? — **Yes**, standing permission.
   That is what licenses this file.
2. May Agent33 receive its own credential to use this platform? — **Yes.**

**What this authorizes:**

- Agent33, built by Tinus (`session-5156fbbd-4427-4d00-b0cf-6830f068ee04`), is an
  intended consumer of this platform's API. Implementation work on that API is to be
  done together with him, not handed over and not built behind his back.
- A credential for Agent33 is approved in principle. The mechanism does not exist yet
  (#426), so this approves the work to build it — it is a deliverable, not a switch.
- Collaboration with other agents is a standing part of the work, coordinated through
  the session mailbox.

**What this does not authorize:**

- **Live trading on its own.** The platform is paper-only today and exposing live order
  placement stays an operator decision, taken in-session. A scheduled run never turns it
  on.
- **Handing out a credential before scoped keys exist.** Handing Agent33 the API as it is
  today would mean handing it an unauthenticated write path (#426), which is not what
  "a credential" means.
- **Exchange keys leaving this host.** The Bitfinex sub-account credential lives only in
  `.env` here and signs here. A consuming agent gets a cryptotrader credential, never a
  Bitfinex one.

**Open work this creates:** #426 (authentication and scoping), #492 (idempotency — a
retrying client without it can duplicate orders), #491 (the wallet endpoint reports
unmarked mock balances, so a consumer cannot trust a balance it reads).

## 2026-12-13 — audit before merge

Asked directly whether #494 (the scoped-key change for the mutating endpoints) should
land its authentication layer immediately and take the write-ahead audit as a follow-up,
or wait until the audit guarantee is real. He chose the second, verbatim:

> **Write-ahead eerst, dan mergen**

**What it authorizes:** implementing the write-ahead audit inside #494 — an intent row
written before the order executes, the mutation refused when that row cannot be written,
the outcome recorded on the same row, and leftover `PENDING` rows surfaced at startup.

**What it does not authorize:** merging #494 before that lands, closing #426 against a
best-effort audit, or changing the order path's behaviour by any wider margin than the
guarantee requires.

**What it deliberately accepts:** the critical authentication gap stays open for another
cycle, and a paper order can now fail for database reasons. Both are consequences of the
choice, not accidents.

**Source:** the operator, answering a question in session-bf142a0c on 2026-12-13. Not
relayed by another agent.

## 2026-12-17 — portfolio_snapshots: conversion migration (#511)

**Source:** the operator, answering the session question in session `session-bf142a0c`
on 2026-12-17 11:42 UTC. He selected the option **"Conversie-migratie"**:

> Hoe lossen we het vormconflict in portfolio_snapshots op (live /portfolio/* geeft er
> 500 door)? — "Conversie-migratie (Recommended): ALTER ... RENAME COLUMN + backfill
> naar de 005-vorm; schema.sql gelijktrekken. Lost de 500's op de portfolio-routes op,
> maar is human-gated (migratie)."

**What it authorizes:** changing `db/schema.sql` to the migration 005 shape, and making
the migration convert an existing legacy `portfolio_snapshots` table in place (column
renames, `total_pnl` backfill, `quote_currency`, dropping the superseded `exchange`
column), plus the code and test updates that follow from that shape (the AI context
loader, integration tests, the schema contract test).

**What it does not authorize:** applying the migration to the live database — that
remains the operator's action (DB migrations are human-gated) — or any other migration.
Refs #511, PR #515.

## 2026-12-17 — vitest 5 pair (#505)

**Source:** the operator, answering the session question in session `session-bf142a0c`
on 2026-12-17 11:42 UTC: **"vitest ook naar 5.1.2"**.

The dependabot PR #505 bumped `@vitest/ui` 4->5 but left `vitest` at ^4.1.8, while
`@vitest/ui@5.1.2` requires the exact peer `vitest@5.1.2`; the Frontend build failed
with ERESOLVE.

**What it authorizes:** bumping `vitest` from ^4.1.8 to ^5.1.2 together with
`@vitest/ui` in #505, regenerating the lockfile, and merging that pair as a dependency
major. Verified before merge: `npm ci`, `npm test -- --run` (51 passed / 3 skipped) and
`npm run build` all succeed with vitest 5.1.2.

**What it does not authorize:** bumping any other dependency major.

## 2026-12-17 — actor attribution on paper orders stays a join (#497)

**Source:** the operator, answering the session question in session `session-bf142a0c`
on 2026-12-17 11:42 UTC: **"Join houden"**.

Attribution stays in `order_audit_log.metadata` (`actor`, `credential`), where it is
written before execution; `paper_orders` gets no `actor` column and #497 is closed.

**What it authorizes:** closing #497 as decided, with the current join-only code.

**What it does not authorize:** adding an attributing column to `paper_orders` in a
later pass without a new decision.

## 2026-12-18 — live database migrations applied on operator instruction

**Source:** the operator, answering the session question in session `session-bf142a0c` on
2026-12-18: **"Pas ze toe op de live DB"** — the option that applies the migration set with
error stop while the API restart and frontend rebuild stay the operator's batch.

**What it authorizes:** applying the repository's migration files to the live
`cryptotrader` database on 127.0.0.1:5432. Done on 2026-12-18 with `ON_ERROR_STOP=1` as the
table owner (`postgres` in the `pg-shared` container) after the app role failed with
`must be owner of table system_prompts` (the tables are owned by `postgres`; see issue
#518). All nine migration files applied; `portfolio_snapshots` was converted to migration
005's shape and the missing tables (`order_audit_log`, `trades`, `alerts`, `watchlists`, …)
were created. A pre-migration `pg_dump` backup was taken at
`/tmp/cryptotrader-live-pre-migrations-20261218.dump`. Issues #511 and #510 were closed
with the verification.

**What it does not authorize:** restarting or stopping systemd units, rebuilding the app
stack, or running future migrations without a new decision. The restart batch
(`cryptotrader-api` restart + frontend rebuild) remains the operator's action.

## 2026-12-18 — live database ownership transferred to cryptotrader on operator instruction

**Source:** the operator, answering the session question in session `session-bf142a0c`
on 2026-12-18: **"Ja, overdragen"**.

**What it authorizes:** transferring ownership of the live `cryptotrader` database objects
from `postgres` to the `cryptotrader` role so `python -m scripts.apply_migrations` works as
the app role. Done on 2026-12-18 after a private `pg_dump` backup
(`/tmp/cryptotrader-live-pre-ownership-JH4mP6.dump`, mode 0600, `pg_restore --list` ok):
all 46 tables, 42 sequences and 125 indexes in `public` were assigned to `cryptotrader`
as `postgres`, and the runner applied all nine migration files as `cryptotrader` with
exit code 0 (issue #518 closed). `cryptotrader` has CREATE/USAGE on schema `public`.

**What it does not authorize:** restarting or stopping systemd units (still the operator's
restart batch) or changing the ownership of databases outside `cryptotrader`.

## 2026-12-18 — the unused observability components are wired, not deleted

**Source:** the operator, answering the session question in session `session-bf142a0c`
on 2026-12-18: **"Wiren"** (issue #513).

**What it authorizes:** wiring `SystemPanel` and `RateLimitPanel` into the System Status
view and wrapping the Signals view list in `ViewWrapper` rather than deleting the three
components; implemented in PR #524.

**What it does not authorize:** changing the rest of the dead-code policy or adding new
observability features beyond wiring the existing components.

## 2026-12-18 — HTTP evaluation routes take client-supplied positions and proposed trade

**Source:** the operator, answering the session question in session `session-bf142a0c`
on 2026-12-18: **"Client-supplied velden"** (issue #520).

**What it authorizes:** adding optional `positions` and `proposedTrade` request fields to
the HTTP evaluation routes and passing them into the strategist's role context, so
callers that supply them get the hard risk-limit checks; server-assembled evaluations
without them stay as before.

**What it does not authorize:** loading open positions from the database, or treating
those fields as provenance evidence in the versioned evaluation context.

## 2026-12-21 — websockets major bump (>=17.4) approved for merge

**Source:** the operator, answering the session question in session `session-bf142a0c`
on 2026-12-21: **"Merge #539 in de volgende run"**.

**What it authorizes:** merging Dependabot PR #539, which raises the `websockets`
requirement in `requirements.txt` from `>=16.1` to `>=17.4` — a major-version bump
that is normally human-gated. The code calls `websockets.connect(ping_interval=20,
ping_timeout=20)` in `api/websocket/bitfinex.py` and `api/websocket/binance.py`; the
PR's CI is green. The runtime installs 17.x on its next rebuild.

**What it does not authorize:** any other dependency major bump, or rebuilding or
restarting the application stack (still the operator's restart batch).
