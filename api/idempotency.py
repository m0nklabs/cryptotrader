"""Idempotent order submission (#492).

A client that retries a ``POST /orders`` after a timeout has no way to know whether its
first request landed: the only options are to risk a duplicate or to never retry. With a
``client_order_id`` the retry returns the original order instead of placing a second one.

The registry is process-local because that is where order state lives: the paper
executor keeps its orders in memory, so an order it no longer holds cannot be replayed
anyway. Making this survive a restart would need the executor to survive one first.
"""

from __future__ import annotations

import hashlib
import threading
from decimal import Decimal

# (client, client_order_id) -> (order_id, request fingerprint)
_entries: dict[tuple[str, str], tuple[int, str]] = {}
_lock = threading.Lock()


def fingerprint(
    symbol: str,
    side: str,
    qty: Decimal,
    order_type: str,
    limit_price: Decimal | None,
    market_price: Decimal | None,
) -> str:
    """A stable digest of the request, so a reused key with a different body is caught."""
    parts = [symbol, side, str(Decimal(qty).normalize()), order_type, str(limit_price), str(market_price)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def lookup(client_id: str, client_order_id: str) -> tuple[int, str] | None:
    with _lock:
        return _entries.get((client_id, client_order_id))


def remember(client_id: str, client_order_id: str, order_id: int, request_fingerprint: str) -> None:
    with _lock:
        _entries[(client_id, client_order_id)] = (order_id, request_fingerprint)


def reset_state() -> None:
    """Clear the registry; used by tests."""
    with _lock:
        _entries.clear()
