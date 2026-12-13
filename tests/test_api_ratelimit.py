"""Tests for inbound request throttling (api/ratelimit.py).

The suite disables throttling through a session fixture in conftest; these tests
turn it back on and drive the limiter directly, so they do not depend on how many
requests the rest of the suite happened to make.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.ratelimit import (
    InboundRateLimitMiddleware,
    TokenBucketLimiter,
    identity,
    reset_limiters,
)


@pytest.fixture(autouse=True)
def _enable_throttling(monkeypatch: pytest.MonkeyPatch):
    """Turn throttling on for this module and give it small, fast settings."""
    monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT", "on")
    monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN", "60")
    monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_READ_BURST", "2")
    monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_WRITE_PER_MIN", "60")
    monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_WRITE_BURST", "1")
    reset_limiters()
    yield
    reset_limiters()


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(InboundRateLimitMiddleware)

    @app.get("/candles")
    async def candles() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/orders")
    async def orders() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    return app


class TestTokenBucket:
    def test_burst_is_allowed_then_refused(self) -> None:
        limiter = TokenBucketLimiter(per_minute=60, burst=2)

        assert limiter.allow("a")[0] is True
        assert limiter.allow("a")[0] is True
        allowed, retry_after = limiter.allow("a")

        assert allowed is False
        assert retry_after > 0

    def test_buckets_are_per_identity(self) -> None:
        limiter = TokenBucketLimiter(per_minute=60, burst=1)

        assert limiter.allow("a")[0] is True
        assert limiter.allow("a")[0] is False
        # A different caller has its own bucket.
        assert limiter.allow("b")[0] is True

    def test_tokens_refill(self, monkeypatch: pytest.MonkeyPatch) -> None:
        limiter = TokenBucketLimiter(per_minute=60, burst=1)
        assert limiter.allow("a")[0] is True
        assert limiter.allow("a")[0] is False

        # One token per second: after a second, one request fits again.
        clock = [0.0]
        monkeypatch.setattr("api.ratelimit.time.monotonic", lambda: clock[0])
        clock[0] = 1.5

        assert limiter.allow("a")[0] is True


class TestMiddleware:
    def test_a_write_is_refused_after_its_burst(self) -> None:
        client = TestClient(_app())

        assert client.post("/orders").status_code == 200
        refused = client.post("/orders")

        assert refused.status_code == 429
        assert refused.json()["error"] == "rate_limited"
        assert refused.json()["retryable"] is True
        assert int(refused.headers["Retry-After"]) >= 1

    def test_reads_and_writes_have_separate_buckets(self) -> None:
        client = TestClient(_app())

        assert client.post("/orders").status_code == 200
        assert client.post("/orders").status_code == 429
        # The write bucket is empty; reads are untouched.
        assert client.get("/candles").status_code == 200

    def test_liveness_is_never_throttled(self) -> None:
        client = TestClient(_app())

        for _ in range(5):
            assert client.get("/health").status_code == 200

    def test_a_presented_key_gets_its_own_bucket(self) -> None:
        client = TestClient(_app())
        first = {"Authorization": "Bearer aaaaaaaa.secret"}
        second = {"Authorization": "Bearer bbbbbbbb.secret"}

        assert client.post("/orders", headers=first).status_code == 200
        assert client.post("/orders", headers=first).status_code == 429
        assert client.post("/orders", headers=second).status_code == 200

    def test_disabled_means_no_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT", "off")
        reset_limiters()
        client = TestClient(_app())

        for _ in range(6):
            assert client.post("/orders").status_code == 200


class TestIdentity:
    @staticmethod
    def _request(headers: dict[str, str] | None = None, host: str = "127.0.0.1"):
        from starlette.requests import Request

        raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
        return Request({"type": "http", "path": "/", "client": (host, 1), "headers": raw})

    def test_a_key_is_identified_by_its_public_prefix(self) -> None:
        key = identity(self._request({"Authorization": "Bearer abcd1234.verysecret"}))
        assert key == "key:abcd1234"
        assert "verysecret" not in key

    def test_an_anonymous_caller_is_identified_by_address(self) -> None:
        assert identity(self._request(host="203.0.113.5")) == "ip:203.0.113.5"

    def test_forwarded_address_wins_over_the_proxy_socket(self) -> None:
        request = self._request({"X-Forwarded-For": "203.0.113.5, 127.0.0.1"})
        assert identity(request) == "ip:203.0.113.5"
