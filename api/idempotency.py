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
# Identifiers currently being executed: (client, id) -> (token, fingerprint)
_pending: dict[tuple[str, str], tuple[object, str]] = {}
_PENDING = object()
_lock = threading.Lock()


def _canonical(value: Decimal | None) -> str:
    """The exact value with trailing zeros stripped, never rounded.

    ``Decimal.normalize()`` rounds to the context precision (28 digits by default), so
    two quantities that differ only past that precision would produce the same string
    and a reused key would return the wrong order instead of a conflict.
    """
    if value is None:
        return ""
    sign, digits, exponent = Decimal(value).as_tuple()
    digits_list = list(digits)
    while len(digits_list) > 1 and digits_list[-1] == 0:
        digits_list.pop()
        exponent += 1
    body = "".join(str(d) for d in digits_list)
    return f"{'-' if sign else ''}{body}e{exponent}"


def fingerprint(
    symbol: str,
    side: str,
    qty: Decimal,
    order_type: str,
    limit_price: Decimal | None,
    market_price: Decimal | None,
) -> str:
    """A stable digest of the request, so a reused key with a different body is caught."""
    parts = [symbol, side, _canonical(qty), order_type, _canonical(limit_price), _canonical(market_price)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def reserve(client_id: str, client_order_id: str, request_fingerprint: str) -> tuple[str, object]:
    """Claim the identifier before anything is executed.

    A plain lookup is not enough: two concurrent requests would both find nothing and
    both place an order. The claim is made atomically here, so exactly one request can
    proceed and the other learns what happened to it.

    Returns one of:
      ("proceed", token)  the caller owns the identifier and must remember or release it
      ("replay", order_id) the request already succeeded with this exact body
      ("conflict", None)   the id was used for a different request
      ("busy", None)       another request with this id is in flight right now
    """
    key = (client_id, client_order_id)
    with _lock:
        # A claim in flight is checked first: it is not in _entries until it succeeds.
        pending = _pending.get(key)
        if pending is not None:
            return ("busy", None) if pending[1] == request_fingerprint else ("conflict", None)
        entry = _entries.get(key)
        if entry is None:
            token = object()
            _pending[key] = (token, request_fingerprint)
            return "proceed", token
        order_id, seen_fingerprint = entry
        if seen_fingerprint != request_fingerprint:
            return "conflict", None
        return "replay", order_id


def remember(token: object, client_order_id: str, client_id: str, order_id: int, request_fingerprint: str) -> None:
    key = (client_id, client_order_id)
    with _lock:
        pending = _pending.get(key)
        if pending is not None and pending[0] is token:
            del _pending[key]
            _entries[key] = (order_id, request_fingerprint)


def release(token: object, client_id: str, client_order_id: str) -> None:
    """Give the identifier back after a failed attempt, so the caller may retry."""
    key = (client_id, client_order_id)
    with _lock:
        pending = _pending.get(key)
        if pending is not None and pending[0] is token:
            del _pending[key]


def forget(client_id: str, client_order_id: str) -> None:
    """Drop a recorded entry whose order the executor can no longer produce."""
    with _lock:
        _entries.pop((client_id, client_order_id), None)


def reset_state() -> None:
    """Clear the registry; used by tests."""
    with _lock:
        _entries.clear()
        _pending.clear()
