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
        # The fake clock goes in first: if the bucket is created on the real clock
        # and the fake one starts lower, elapsed time is negative and nothing refills.
        clock = [0.0]
        monkeypatch.setattr("api.ratelimit.time.monotonic", lambda: clock[0])

        limiter = TokenBucketLimiter(per_minute=60, burst=1)
        assert limiter.allow("a")[0] is True
        assert limiter.allow("a")[0] is False

        # One token per second: after a second and a half, one request fits again.
        clock[0] = 1.5
        assert limiter.allow("a")[0] is True

    def test_a_replenished_idle_bucket_is_dropped(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clock = [0.0]
        monkeypatch.setattr("api.ratelimit.time.monotonic", lambda: clock[0])

        limiter = TokenBucketLimiter(per_minute=60, burst=1, idle_seconds=60, sweep_interval=0)
        limiter.allow("a")

        clock[0] = 120.0
        limiter.allow("b")

        assert "a" not in limiter._buckets

    def test_an_unrefilled_idle_bucket_survives(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Expiring it would hand its owner a full burst for staying quiet.

        With a low sustained rate and a large burst that is a bypass: exhaust the
        burst, wait out the idle window, and get the whole burst back instead of the
        one token the rate allowed.
        """
        clock = [0.0]
        monkeypatch.setattr("api.ratelimit.time.monotonic", lambda: clock[0])

        limiter = TokenBucketLimiter(per_minute=1, burst=10, idle_seconds=60, sweep_interval=0)
        for _ in range(10):
            assert limiter.allow("x")[0] is True
        assert limiter.allow("x")[0] is False

        clock[0] = 61.0
        limiter.allow("someone-else")

        assert "x" in limiter._buckets
        # One token a minute means one request, not ten.
        assert limiter.allow("x")[0] is True
        assert limiter.allow("x")[0] is False

    def test_expiry_is_not_run_on_every_request(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A per-request sweep would make one flood slow down every caller."""
        clock = [0.0]
        monkeypatch.setattr("api.ratelimit.time.monotonic", lambda: clock[0])

        limiter = TokenBucketLimiter(per_minute=600, burst=5, sweep_interval=5)
        for index in range(50):
            clock[0] = index * 0.001
            limiter.allow("same-caller")

        assert limiter.sweeps == 1

    def test_the_map_is_capped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = [0.0]
        monkeypatch.setattr("api.ratelimit.time.monotonic", lambda: clock[0])

        limiter = TokenBucketLimiter(per_minute=60, burst=5, idle_seconds=3_600, max_buckets=10)
        for index in range(50):
            clock[0] = float(index)
            limiter.allow(f"caller-{index}")

        assert len(limiter._buckets) <= 10


class TestSettings:
    """A configuration mistake must not become an outage or a silent no-limit."""

    @pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "0", "-5", "abc", "", "1e-307"])
    def test_invalid_rates_fall_back_to_the_default(
        self,
        monkeypatch: pytest.MonkeyPatch,
        raw: str,
    ) -> None:
        from api.ratelimit import _positive_number

        monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN", raw)

        assert _positive_number("CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN", 600.0) == 600.0

    def test_a_burst_below_one_falls_back(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A burst under one token refuses every request; exactly one is legitimate."""
        from api.ratelimit import _at_least_one

        monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_READ_BURST", "0.5")
        assert _at_least_one("CRYPTOTRADER_RATE_LIMIT_READ_BURST", 120.0) == 120.0

        # A burst so large that float precision can no longer subtract one would
        # silently disable the limit.
        monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_READ_BURST", "1e20")
        assert _at_least_one("CRYPTOTRADER_RATE_LIMIT_READ_BURST", 120.0) == 120.0

        # A burst of one means "no burst", which is a valid thing to ask for.
        monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_READ_BURST", "1")
        assert _at_least_one("CRYPTOTRADER_RATE_LIMIT_READ_BURST", 120.0) == 1.0

    def test_a_valid_override_is_used(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from api.ratelimit import _positive_number

        monkeypatch.setenv("CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN", "1200")

        assert _positive_number("CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN", 600.0) == 1200.0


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

    def test_rotating_credentials_do_not_buy_extra_allowance(self) -> None:
        """A caller could otherwise send a fresh random key per request.

        The bucket is keyed on the client address, so an unvalidated key cannot move
        the caller into a new one.
        """
        client = TestClient(_app())

        assert client.post("/orders", headers={"Authorization": "Bearer aaaaaaaa.secret"}).status_code == 200
        assert client.post("/orders", headers={"Authorization": "Bearer bbbbbbbb.secret"}).status_code == 429
        assert client.post("/orders", headers={"Authorization": "Bearer cccccccc.secret"}).status_code == 429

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

    def test_a_credential_is_not_used_as_the_identity(self) -> None:
        """An unvalidated key prefix would be a caller-controlled bucket key."""
        key = identity(self._request({"Authorization": "Bearer abcd1234.verysecret"}))
        assert key == "ip:127.0.0.1"
        assert "abcd1234" not in key

    def test_a_direct_client_is_identified_by_its_socket_address(self) -> None:
        request = self._request({"X-Forwarded-For": "203.0.113.5"}, host="192.168.1.50")
        # Reaching the API directly, the header is the caller's own claim.
        assert identity(request) == "ip:192.168.1.50"

    def test_the_local_proxy_can_speak_for_the_client(self) -> None:
        # A browser sends no X-Forwarded-For, so the proxy appends the client address
        # as the only entry. That is the documented single-proxy case.
        request = self._request({"X-Forwarded-For": "203.0.113.5"}, host="127.0.0.1")
        assert identity(request) == "ip:203.0.113.5"

    def test_an_attacker_supplied_first_hop_is_ignored(self) -> None:
        """http-proxy appends the real address, so the first entry is the caller's.

        Rotating it must not move the caller into a new bucket.
        """
        first = self._request({"X-Forwarded-For": "10.0.0.1, 203.0.113.9"}, host="127.0.0.1")
        second = self._request({"X-Forwarded-For": "10.0.0.2, 203.0.113.9"}, host="127.0.0.1")

        assert identity(first) == identity(second) == "ip:203.0.113.9"

    def test_a_refusal_never_asks_for_an_unrepresentable_wait(self) -> None:
        """A rate so slow that one token takes longer than math can express."""
        import math

        limiter = TokenBucketLimiter(per_minute=1e-307, burst=1)
        assert limiter.allow("a")[0] is True

        allowed, delay = limiter.allow("a")

        assert allowed is False
        assert math.isfinite(delay)
        assert math.ceil(delay) > 0

