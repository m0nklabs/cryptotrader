"""Write-ahead order audit.

The authentication layer answers *who* may mutate; this module answers *whether the
mutation happened at all*, durably. It writes the record **before** the order
executes, so a mutation that is accepted always has a row even if the process dies a
line later, and it refuses the mutation when that row cannot be written. Recording
after the fact is not an audit: it loses exactly the events worth having.

The executor is in memory while this table is Postgres, so the two cannot share a
transaction. That gap is what the ``PENDING`` state makes visible: a row still pending
means the mutation was accepted and its outcome was never recorded, and startup says
so out loud instead of pretending the order never existed.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

import asyncpg

from db.crud import trade_history as order_audit_log

logger = logging.getLogger(__name__)

PENDING = "PENDING"
UNKNOWN = "UNKNOWN"

AUDIT_CONNECT_TIMEOUT_SECONDS = 5.0
AUDIT_WRITE_TIMEOUT_SECONDS = 5.0
AUDIT_RETRY_AFTER_SECONDS = 30.0
# A row younger than this is not evidence of a crash, just of a mutation in flight.
REPLAY_GRACE_SECONDS = 60.0

_pool: asyncpg.Pool | None = None
_pool_lock: Any = None
_unavailable_until = 0.0


class AuditUnavailable(RuntimeError):
    """The audit trail cannot record this mutation, so it must not happen."""


def _lock() -> Any:
    """The pool lock, created lazily so the module imports outside an event loop."""
    global _pool_lock
    import asyncio

    if _pool_lock is None:
        _pool_lock = asyncio.Lock()
    return _pool_lock


async def _get_pool() -> asyncpg.Pool:
    """One lazily created pool, serialized and bounded in time."""
    global _pool
    if _pool is not None:
        return _pool
    async with _lock():
        if _pool is None:
            database_url = os.environ.get("DATABASE_URL")
            if not database_url:
                raise RuntimeError("DATABASE_URL is not set")
            _pool = await _timeout(
                asyncpg.create_pool(
                    database_url.replace("+asyncpg", ""),
                    timeout=AUDIT_CONNECT_TIMEOUT_SECONDS,
                ),
                AUDIT_CONNECT_TIMEOUT_SECONDS * 2,
            )
    return _pool


async def close_pool() -> None:
    """Release the pool on shutdown."""
    global _pool
    if _pool is not None:
        pool, _pool = _pool, None
        await pool.close()


async def _timeout(awaitable: Any, seconds: float) -> Any:
    """Await with a ceiling.

    asyncpg waits forever on a database that never answers, and a trading mutation
    must not inherit that.
    """
    import asyncio

    return await asyncio.wait_for(awaitable, timeout=seconds)


def reset_state() -> None:
    """Forget the backoff and the pool (used by tests)."""
    global _unavailable_until
    _unavailable_until = 0.0


async def begin(
    actor: Any,
    *,
    event_type: str,
    symbol: str,
    side: str,
    order_type: str,
    quantity: Any = None,
    limit_price: Any = None,
    order_id: str | None = None,
    intent: dict[str, Any] | None = None,
) -> int:
    """Write the intent row and return its id.

    Raises:
        AuditUnavailable: the row could not be written, so the caller must not mutate.
    """
    global _unavailable_until
    if time.monotonic() < _unavailable_until:
        raise AuditUnavailable("the audit trail is unavailable; the mutation was refused")

    metadata = {
        "actor": getattr(actor, "name", "unknown"),
        "credential": getattr(actor, "credential", "unknown"),
        "state": "intent",
    }
    if intent:
        metadata["intent"] = intent

    async def _write() -> int:
        from datetime import datetime, timezone

        pool = await _get_pool()
        async with pool.acquire() as conn:
            return await order_audit_log.log_order_event(
                conn,
                order_id=order_id or "",
                exchange="paper",
                symbol=symbol,
                side=side,
                order_type=order_type,
                status=PENDING,
                event_type=event_type,
                event_time=datetime.now(timezone.utc),
                quantity=quantity,
                limit_price=limit_price,
                metadata=metadata,
            )

    try:
        return await _timeout(_write(), AUDIT_WRITE_TIMEOUT_SECONDS)
    except Exception as exc:
        _unavailable_until = time.monotonic() + AUDIT_RETRY_AFTER_SECONDS
        logger.exception("audit intent write failed; refusing the mutation")
        raise AuditUnavailable("the audit trail is unavailable; the mutation was refused") from exc


async def complete(log_id: int, *, order: Any, event_type: str | None = None) -> None:
    """Fill in the outcome of an accepted mutation.

    Best effort in the other direction: the order already executed, so a failure here
    must not report the mutation as failed. The row stays ``PENDING`` and startup
    replay surfaces it, which is the honest outcome.
    """
    metadata = {"state": "recorded"}

    async def _update() -> None:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await order_audit_log.update_order_event(
                conn,
                log_id,
                order_id=str(order.order_id),
                status=order.status,
                event_type=event_type,
                filled_quantity=getattr(order, "fill_qty", None),
                avg_fill_price=getattr(order, "fill_price", None),
                metadata=metadata,
            )

    try:
        await _timeout(_update(), AUDIT_WRITE_TIMEOUT_SECONDS)
    except Exception:
        logger.exception(
            "audit outcome write failed for order %s; row %s stays PENDING",
            getattr(order, "order_id", "?"),
            log_id,
        )


async def abandon(log_id: int, reason: str) -> None:
    """Record that the mutation was refused before it could execute."""
    metadata = {"state": "refused", "reason": reason}

    async def _update() -> None:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await order_audit_log.update_order_event(
                conn,
                log_id,
                status=UNKNOWN,
                event_type="REFUSED",
                metadata=metadata,
            )

    try:
        await _timeout(_update(), AUDIT_WRITE_TIMEOUT_SECONDS)
    except Exception:
        logger.exception("audit refusal write failed for row %s", log_id)


REPLAY_INTERVAL_SECONDS = 300.0
REPLAY_PAGE_SIZE = 200

# Carried between bounded sweeps: without it every sweep restarts at the oldest page and
# a backlog larger than one sweep's reach would never drain.
_replay_cursor: tuple[Any, int] = (None, 0)
# A ceiling on how much a single sweep may read, so a large backlog cannot stall the loop.
MAX_REPLAY_PAGES = 50


async def replay_loop(interval_seconds: float = REPLAY_INTERVAL_SECONDS) -> None:
    """Report unfinished mutations periodically, not only at startup.

    Startup alone is not enough: a process that crashes right after writing an intent
    and restarts inside the grace window finds a row too young to report, and never
    looks again for the rest of its life. This loop closes that hole.
    """
    import asyncio

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await replay_pending()
        except Exception:
            logger.exception("periodic audit replay failed")


async def replay_pending() -> int:
    """Report mutations that were accepted but whose outcome was never recorded.

    Called at startup, fail-open: a missing database must not stop the API from
    booting, but a row still marked ``state: intent`` and older than the grace window
    means an order exists whose result nobody knows. The state filter matters: a limit
    order legitimately stays ``PENDING`` and is completed with its outcome recorded,
    so filtering on status alone would report healthy orders as lost mutations. It is logged loudly and left alone -- guessing an
    outcome would be worse than admitting the gap.
    """
    global _replay_cursor


    cursor_time, cursor_id = _replay_cursor

    async def _read() -> Any:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            return await conn.fetch(
                """
                SELECT id, order_id, symbol, side, event_time, metadata
                FROM order_audit_log
                WHERE status = $1
                  AND (metadata::jsonb ->> 'state') = 'intent'
                  AND event_time < now() - ($2 || ' seconds')::interval
                  AND ($3::timestamptz IS NULL
                       OR (event_time, id) > ($3::timestamptz, $4::bigint))
                ORDER BY event_time, id
                LIMIT $5
                """,
                PENDING,
                str(int(REPLAY_GRACE_SECONDS)),
                cursor_time,
                cursor_id,
                REPLAY_PAGE_SIZE,
            )

    reported = 0
    finished = False

    for _ in range(MAX_REPLAY_PAGES):
        try:
            # The whole read is bounded, including acquisition and the query: startup waits
            # for this, and a database that accepts a connection but never answers would
            # otherwise keep the API from ever becoming ready.
            rows = await _timeout(_read(), AUDIT_CONNECT_TIMEOUT_SECONDS * 2)
        except Exception:
            logger.warning("audit replay skipped: the database is unreachable", exc_info=True)
            return reported

        for row in rows:
            try:
                metadata = json.loads(row["metadata"]) if row["metadata"] else {}
            except (TypeError, ValueError):
                metadata = {}
            logger.error(
                "mutation %s for %s %s (%s) is PENDING since %s: accepted, outcome never recorded (actor=%s)",
                row["id"],
                row["symbol"],
                row["side"],
                row["order_id"],
                row["event_time"],
                metadata.get("actor", "unknown"),
            )
        reported += len(rows)

        if len(rows) < REPLAY_PAGE_SIZE:
            finished = True
            break
        # Reported rows stay unresolved, so without a cursor the next sweep would read the
        # same oldest page and everything past it would never be seen.
        cursor_time = rows[-1]["event_time"]
        cursor_id = rows[-1]["id"]
        _replay_cursor = (cursor_time, cursor_id)

    if finished:
        # Reached the end of the backlog: the next sweep starts from the beginning again.
        _replay_cursor = (None, 0)
    elif reported:
        logger.error("replay stopped at its page limit; continuing from the cursor next sweep")

    if reported:
        logger.error("%d mutation(s) await manual reconciliation", reported)
    return reported
