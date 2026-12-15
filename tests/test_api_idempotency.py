"""Idempotent order submission (#492).

A retry with the same ``client_order_id`` must return the original order rather than
place a second one, and reusing an id for a different order must be refused.
"""

from __future__ import annotations

import pytest

from api.auth import generate_key

ENV_VAR = "CRYPTOTRADER_API_KEYS"
REMOTE = ("203.0.113.5", 49152)
ORDER = {
    "symbol": "BTCUSD",
    "side": "BUY",
    "qty": "1.0",
    "order_type": "market",
    "market_price": "50000",
    "client_order_id": "order-1",
}


def _key(name: str = "a33") -> tuple[str, str]:
    presented, entry = generate_key(name, "paper:write")
    return presented, entry


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch):
    from api import idempotency
    from api.main import (
        _automation_config,
        _cooldown_check,
        _get_paper_executor,
        _get_signal_dedup,
        _get_trade_history,
    )

    executor = _get_paper_executor()
    executor._orders.clear()
    executor._positions.clear()
    executor._last_prices.clear()
    executor._order_book._orders.clear()
    executor._next_order_id = 1
    th = _get_trade_history()
    th.trades.clear()
    if _cooldown_check is not None:
        _cooldown_check.__dict__.clear()
        _cooldown_check.__dict__["config"] = _automation_config
        _cooldown_check.__dict__["trade_history"] = th
    dedup = _get_signal_dedup()
    if hasattr(dedup, "last_signal") and dedup.last_signal is not None:
        dedup.last_signal.clear()
    idempotency.reset_state()
    yield
    idempotency.reset_state()


def _client_with(monkeypatch: pytest.MonkeyPatch, name: str = "a33"):
    from fastapi.testclient import TestClient

    from api.main import app

    presented, entry = _key(name)
    monkeypatch.setenv(ENV_VAR, entry)
    return TestClient(app, client=REMOTE), {"Authorization": f"Bearer {presented}"}


def test_a_retry_returns_the_original_order(monkeypatch: pytest.MonkeyPatch) -> None:
    client, headers = _client_with(monkeypatch)

    first = client.post("/orders", headers=headers, json=ORDER)
    second = client.post("/orders", headers=headers, json=ORDER)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["order"]["order_id"] == first.json()["order"]["order_id"]

    from api.main import _get_paper_executor

    assert len(_get_paper_executor()._orders) == 1, "the retry placed a second order"


def test_reusing_an_id_for_a_different_order_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    client, headers = _client_with(monkeypatch)
    assert client.post("/orders", headers=headers, json=ORDER).status_code == 200

    different = dict(ORDER, qty="2.0")
    response = client.post("/orders", headers=headers, json=different)

    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "idempotency_conflict"


def test_an_order_without_a_key_is_still_placed_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    client, headers = _client_with(monkeypatch)
    body = {k: v for k, v in ORDER.items() if k != "client_order_id"}

    first = client.post("/orders", headers=headers, json=body)
    # A different symbol, so the cooldown/dedup layer (a separate mechanism) does not
    # refuse the second order and this asserts only what it is about.
    second = client.post("/orders", headers=headers, json=dict(body, symbol="ETHUSD"))

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["order"]["order_id"] != second.json()["order"]["order_id"]
