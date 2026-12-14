"""Inbound request throttling.

`core.ratelimit` observes the rate-limit headers exchanges put on *their*
responses. This module answers a different question: may this request proceed at
all? Until it existed nothing did -- the API accepted requests as fast as the event
loop allowed, on a socket bound to 0.0.0.0, with reads unauthenticated.

The policy is a token bucket per client address. Writes get their own, tighter
bucket: a looping write is the case that persists rows, so it must be the case with
the smallest ceiling. Counting per credential is deliberately not done here -- a key
prefix is caller-controlled until someone validates it, and an unvalidated bucket
key is a bypass, not a limit.
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)

# Paths that must never be throttled: liveness probes, the websocket upgrade and the
# OpenAPI surface. A monitor that gets a 429 because the API is busy is a monitor
# reporting the wrong thing.
EXEMPT_PREFIXES = ("/health", "/healthz", "/ws", "/docs", "/redoc", "/openapi.json")

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# A refusal never asks a caller to wait longer than this, whatever the maths says.
MAX_RETRY_AFTER_SECONDS = 3600.0

# Beyond this a float no longer decrements by one, so the bucket would never empty and
# the limit would silently disappear. A burst that large is not a burst.
MAX_BURST = 1_000_000.0


def _setting(name: str, default: str) -> str:
    return os.environ.get(name, default)


def is_enabled() -> bool:
    """Throttling is on unless explicitly turned off (tests do that, in conftest)."""
    return _setting("CRYPTOTRADER_RATE_LIMIT", "on").strip().lower() not in {
        "off",
        "0",
        "false",
        "no",
    }


@dataclass
class _Bucket:
    """One identity's remaining tokens and when they were last topped up."""

    tokens: float
    updated: float = field(default_factory=time.monotonic)


class TokenBucketLimiter:
    """Token buckets keyed by identity.

    Kept deliberately small and lock-protected: the buckets live in process memory,
    so a restart forgets them and a second worker would keep its own set. That is
    stated in the docs rather than pretended away -- one API process is the current
    deployment.

    The bookkeeping is built to stay cheap under attack. Expiry runs on a timer, not
    per request, and eviction uses insertion order instead of sorting, so a flood from
    one exhausted client cannot make every other request pay for it.
    """

    def __init__(
        self,
        per_minute: float,
        burst: float,
        idle_seconds: float = 60.0,
        max_buckets: int = 10_000,
        sweep_interval: float = 5.0,
    ) -> None:
        self.per_minute = per_minute
        self.burst = burst
        self.idle_seconds = idle_seconds
        self.max_buckets = max_buckets
        self.sweep_interval = sweep_interval
        # Insertion-ordered, so the oldest bucket is always the first entry: eviction
        # is a pop, not a sort.
        self._buckets: OrderedDict[str, _Bucket] = OrderedDict()
        self._lock = threading.Lock()
        self._next_sweep = 0.0
        self.sweeps = 0

    def _refill_rate(self) -> float:
        return self.per_minute / 60.0

    def _sweep(self, now: float) -> None:
        """Drop buckets that are both silent and fully replenished.

        Only fully replenished ones: expiring a bucket that has *not* refilled would
        hand its owner a full burst for having been quiet, which defeats a low
        sustained rate with a large burst.
        """
        self._next_sweep = now + self.sweep_interval
        self.sweeps += 1
        rate = self._refill_rate()
        for key in [key for key, bucket in self._buckets.items() if now - bucket.updated >= self.idle_seconds]:
            bucket = self._buckets[key]
            refilled = bucket.tokens + (now - bucket.updated) * rate
            if refilled >= self.burst:
                del self._buckets[key]

    def allow(self, key: str) -> tuple[bool, float]:
        """Consume one token for ``key``.

        Returns:
            (allowed, retry_after_seconds) -- the wait before a refused caller may
            retry, zero when the request is allowed.
        """
        now = time.monotonic()
        with self._lock:
            if now >= self._next_sweep:
                self._sweep(now)

            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(tokens=self.burst, updated=now)
                self._buckets[key] = bucket
                # Capacity is only enforced when a *new* identity appears; an existing
                # caller is never evicted to make room for a flood of new ones.
                while len(self._buckets) > self.max_buckets:
                    self._buckets.popitem(last=False)
            else:
                elapsed = max(0.0, now - bucket.updated)
                bucket.tokens = min(self.burst, bucket.tokens + elapsed * self._refill_rate())
                bucket.updated = now
                self._buckets.move_to_end(key)

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return True, 0.0

            missing = 1.0 - bucket.tokens
            rate = self._refill_rate()
            if rate <= 0:
                return False, MAX_RETRY_AFTER_SECONDS
            delay = missing / rate
            if not math.isfinite(delay):
                delay = MAX_RETRY_AFTER_SECONDS
            return False, min(delay, MAX_RETRY_AFTER_SECONDS)

    def reset(self) -> None:
        """Drop every bucket (used by tests)."""
        with self._lock:
            self._buckets.clear()
            self._next_sweep = 0.0
            self.sweeps = 0


_read_limiter: TokenBucketLimiter | None = None
_write_limiter: TokenBucketLimiter | None = None
_limiters_lock = threading.Lock()


def _positive_number(name: str, default: float) -> float:
    """Read a rate setting, refusing values that cannot describe a bucket.

    ``nan`` would reach ``math.ceil`` and turn a refusal into a 500, ``inf`` would
    replenish forever and quietly disable the limit, and a zero or negative rate never
    refills. A bad value falls back to the default with a warning instead of taking the
    API down: a configuration mistake must not become an outage.
    """
    return _number(name, default, minimum=0.0)


def _at_least_one(name: str, default: float) -> float:
    """Read a burst setting. A burst below one token refuses every request outright."""
    return _number(name, default, minimum=1.0)


def _number(name: str, default: float, *, minimum: float) -> float:
    raw = _setting(name, "")
    if not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("ignoring %s=%r: not a number; using %s", name, raw, default)
        return default
    if not math.isfinite(value):
        logger.warning("ignoring %s=%r: not finite; using %s", name, raw, default)
        return default
    if minimum == 0.0 and value <= 0.0:
        logger.warning("ignoring %s=%r: must be greater than 0; using %s", name, raw, default)
        return default
    if minimum > 0.0 and value > MAX_BURST:
        logger.warning("ignoring %s=%r: above %s; using %s", name, raw, MAX_BURST, default)
        return default
    if minimum > 0.0 and value < minimum:
        logger.warning("ignoring %s=%r: must be at least %s; using %s", name, raw, minimum, default)
        return default
    # One token per minute at the slowest: if even that delay is not representable, the
    # refusal maths below would produce infinity and math.ceil would raise instead of
    # answering 429.
    if not math.isfinite(60.0 / value):
        logger.warning("ignoring %s=%r: the refill delay is not representable; using %s", name, raw, default)
        return default
    return value


def _limiters() -> tuple[TokenBucketLimiter, TokenBucketLimiter]:
    """Read and write limiter, built once from the environment."""
    global _read_limiter, _write_limiter
    if _read_limiter is None or _write_limiter is None:
        with _limiters_lock:
            if _read_limiter is None:
                _read_limiter = TokenBucketLimiter(
                    per_minute=_positive_number("CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN", 600.0),
                    # A burst below one token would refuse every request outright.
                    burst=_at_least_one("CRYPTOTRADER_RATE_LIMIT_READ_BURST", 120.0),
                )
            if _write_limiter is None:
                _write_limiter = TokenBucketLimiter(
                    per_minute=_positive_number("CRYPTOTRADER_RATE_LIMIT_WRITE_PER_MIN", 60.0),
                    burst=_at_least_one("CRYPTOTRADER_RATE_LIMIT_WRITE_BURST", 10.0),
                )
    return _read_limiter, _write_limiter


def reset_limiters() -> None:
    """Rebuild the limiters on the next request (so a changed setting takes effect)."""
    global _read_limiter, _write_limiter
    with _limiters_lock:
        _read_limiter = None
        _write_limiter = None


_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"})


def identity(request: Request) -> str:
    """Who to count this request against.

    The client address, deliberately -- not the presented credential.

    A key prefix would be caller-controlled: a client that sends a different
    ``Authorization: Bearer <random>.x`` on every request would receive a fresh
    burst each time and never be limited. Validating the credential here would
    duplicate the authentication path and, on this branch, there is nothing to
    validate against yet; splitting buckets per key belongs with the auth change
    that introduces keys.

    ``X-Forwarded-For`` is only read when the request *arrives from the local
    proxy*, matching the trust rule the authentication path uses. Read
    unconditionally it is simply another caller-controlled header: a direct client
    could rotate it per request and get a fresh bucket each time.
    """
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) or "unknown"
    if host in _LOOPBACK:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
            if hops:
                # http-proxy *appends* the socket address to whatever it received,
                # so the last hop is the one the proxy vouches for. The first entry
                # is caller-supplied and rotating it would buy a fresh bucket.
                return f"ip:{hops[-1]}"
    return f"ip:{host}"


class InboundRateLimitMiddleware(BaseHTTPMiddleware):
    """Refuse requests beyond the configured token bucket."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path
        if not is_enabled() or path.startswith(EXEMPT_PREFIXES):
            return await call_next(request)

        read_limiter, write_limiter = _limiters()
        limiter = write_limiter if request.method in WRITE_METHODS else read_limiter
        allowed, retry_after = limiter.allow(identity(request))
        if not allowed:
            seconds = max(1, math.ceil(retry_after))
            return JSONResponse(
                status_code=429,
                content={
                    "error": "rate_limited",
                    "message": (
                        f"Too many requests. Retry in {seconds}s, or raise the ceiling "
                        "via CRYPTOTRADER_RATE_LIMIT_* if you own this deployment."
                    ),
                    "retryable": True,
                },
                headers={"Retry-After": str(seconds)},
            )
        return await call_next(request)
