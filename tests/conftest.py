"""Shared test fixtures for pytest.

Provides common test data, mocks, and utilities used across multiple test files.
"""

import os
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.types import Candle


@pytest.fixture(autouse=True)
def _audit_is_available(monkeypatch, request):
    """Give the suite a working audit trail.

    The write-ahead contract refuses a mutation whose record cannot be written, so
    without a database every order test would answer 503 before reaching what it
    checks. tests/test_api_auth.py exercises the audit itself and is excluded, so it
    still sees the real behaviour.
    """
    if request.path.name == "test_api_auth.py":
        return

    from api import order_audit

    async def _begin(*args, **kwargs):
        return 1

    async def _complete(*args, **kwargs):
        return None

    async def _abandon(*args, **kwargs):
        return None

    monkeypatch.setattr(order_audit, "begin", _begin)
    monkeypatch.setattr(order_audit, "complete", _complete)
    monkeypatch.setattr(order_audit, "abandon", _abandon)


@pytest.fixture(autouse=True)
def _test_client_is_local(monkeypatch, request):
    """Treat the in-process test client as a local caller.

    The mutating endpoints require a scope for anything that does not come from
    this host (see api/auth.py). pytest's TestClient reports the client address
    as "testclient", so every existing order/position test would answer 401
    before reaching the behaviour it is actually testing.

    tests/test_api_auth.py is excluded: it exercises the real decision, including
    the proxy and forwarding cases, and must see the unpatched guard.
    """
    if request.path.name == "test_api_auth.py":
        return

    import api.auth as auth_module

    monkeypatch.setattr(auth_module, "_is_trusted_local", lambda _request: True)


@pytest.fixture(autouse=True, scope="session")
def _throttling_off_for_the_suite():
    """Disable inbound throttling for the suite.

    Every test shares one process and, through TestClient, one client address, so a
    rate limit would start refusing requests partway through the run and fail tests
    for reasons unrelated to what they check. tests/test_api_ratelimit.py turns it
    back on for the cases that test the limiter itself.
    """
    os.environ["CRYPTOTRADER_RATE_LIMIT"] = "off"


@pytest.fixture
def sample_candles() -> list[Candle]:
    """Sample candles for testing.

    Returns a list of 5 consecutive 1h candles for BTCUSD on bitfinex.
    """
    candles = []

    for i in range(5):
        open_time = datetime(2024, 1, 1, i, 0, 0, tzinfo=timezone.utc)
        close_time = datetime(2024, 1, 1, i + 1, 0, 0, tzinfo=timezone.utc)
        candles.append(
            Candle(
                exchange="bitfinex",
                symbol="BTCUSD",
                timeframe="1h",
                open_time=open_time,
                close_time=close_time,
                open=Decimal("40000") + Decimal(i * 100),
                high=Decimal("40500") + Decimal(i * 100),
                low=Decimal("39500") + Decimal(i * 100),
                close=Decimal("40200") + Decimal(i * 100),
                volume=Decimal("100.5"),
            )
        )

    return candles


@pytest.fixture
def api_client():
    """Provide a TestClient for API endpoint testing."""
    from fastapi.testclient import TestClient
    from api.main import app

    return TestClient(app)


@pytest.fixture
def route_paths():
    """Callable returning all registered route paths of a FastAPI app.

    Uses the OpenAPI schema so this works across FastAPI versions: fastapi
    >= 0.139 keeps prefixed routers wrapped in ``_IncludedRouter`` objects
    inside ``app.routes`` which expose no ``.path`` attribute.
    """

    def _route_paths(app):
        return list(app.openapi()["paths"].keys())

    return _route_paths
