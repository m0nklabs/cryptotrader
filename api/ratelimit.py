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

import math
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# Paths that must never be throttled: liveness probes, the websocket upgrade and the
# OpenAPI surface. A monitor that gets a 429 because the API is busy is a monitor
# reporting the wrong thing.
EXEMPT_PREFIXES = ("/health", "/healthz", "/ws", "/docs", "/redoc", "/openapi.json")

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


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
    """

    def __init__(
        self,
        per_minute: float,
        burst: float,
        idle_seconds: float = 60.0,
        max_buckets: int = 10_000,
    ) -> None:
        self.per_minute = per_minute
        self.burst = burst
        self.idle_seconds = idle_seconds
        self.max_buckets = max_buckets
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def _refill_rate(self) -> float:
        return self.per_minute / 60.0

    def allow(self, key: str) -> tuple[bool, float]:
        """Consume one token for ``key``.

        Returns:
            (allowed, retry_after_seconds) -- the wait before a refused caller may
            retry, zero when the request is allowed.
        """
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(tokens=self.burst, updated=now)
                self._buckets[key] = bucket
            else:
                elapsed = max(0.0, now - bucket.updated)
                bucket.tokens = min(self.burst, bucket.tokens + elapsed * self._refill_rate())
                bucket.updated = now

            self._expire_idle(now)

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return True, 0.0

            missing = 1.0 - bucket.tokens
            rate = self._refill_rate()
            return False, (missing / rate) if rate > 0 else 60.0

    def _expire_idle(self, now: float) -> None:
        """Drop buckets nobody has touched recently, then enforce the cap.

        Without this a caller rotating identities -- a new address, a new forwarded
        header -- would grow this dict forever, and in a limiter that is a memory
        leak with extra steps. An expired bucket is one whose owner has been silent
        for ``idle_seconds``: dropping it hands that owner a full burst, which is
        what any in-memory limiter does and is cheaper than unbounded growth.
        """
        if len(self._buckets) < self.max_buckets:
            stale = [
                key for key, bucket in self._buckets.items()
                if now - bucket.updated >= self.idle_seconds
            ]
            for key in stale:
                del self._buckets[key]
            return

        # Over the cap: drop the stalest buckets until we are back under it.
        order = sorted(self._buckets.items(), key=lambda item: item[1].updated)
        for key, _ in order[: len(self._buckets) - self.max_buckets + 1]:
            del self._buckets[key]

    def reset(self) -> None:
        """Drop every bucket (used by tests)."""
        with self._lock:
            self._buckets.clear()


_read_limiter: TokenBucketLimiter | None = None
_write_limiter: TokenBucketLimiter | None = None
_limiters_lock = threading.Lock()


def _limiters() -> tuple[TokenBucketLimiter, TokenBucketLimiter]:
    """Read and write limiter, built once from the environment."""
    global _read_limiter, _write_limiter
    if _read_limiter is None or _write_limiter is None:
        with _limiters_lock:
            if _read_limiter is None:
                _read_limiter = TokenBucketLimiter(
                    per_minute=float(_setting("CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN", "600")),
                    burst=float(_setting("CRYPTOTRADER_RATE_LIMIT_READ_BURST", "120")),
                )
            if _write_limiter is None:
                _write_limiter = TokenBucketLimiter(
                    per_minute=float(_setting("CRYPTOTRADER_RATE_LIMIT_WRITE_PER_MIN", "60")),
                    burst=float(_setting("CRYPTOTRADER_RATE_LIMIT_WRITE_BURST", "10")),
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
            first = forwarded.split(",")[0].strip()
            if first:
                return f"ip:{first}"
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
