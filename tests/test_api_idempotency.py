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


def test_the_id_is_echoed_on_creation_and_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    client, headers = _client_with(monkeypatch)

    created = client.post("/orders", headers=headers, json=ORDER)
    replayed = client.post("/orders", headers=headers, json=ORDER)

    assert created.json()["order"]["client_order_id"] == "order-1"
    assert replayed.json()["order"]["client_order_id"] == "order-1"

    # and the order stays retrievable by id with the same field
    order_id = created.json()["order"]["order_id"]
    fetched = client.get(f"/orders/{order_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["client_order_id"] == "order-1"


def test_quantities_differing_past_the_decimal_precision_are_a_conflict() -> None:
    """Decimal.normalize() rounds at 28 digits, which made two quantities collide."""
    from decimal import Decimal

    from api.idempotency import fingerprint

    a = Decimal("1.0000000000000000000000000000000000000001")
    b = Decimal("1.0000000000000000000000000000000000000002")

    first = fingerprint("BTCUSD", "BUY", a, "market", None, Decimal("50000"))
    second = fingerprint("BTCUSD", "BUY", b, "market", None, Decimal("50000"))

    assert first != second
    # trailing zeros must not change the request: 1.10 and 1.1 are the same order
    assert fingerprint("BTCUSD", "BUY", Decimal("1.10"), "market", None, None) == fingerprint(
        "BTCUSD",
        "BUY",
        Decimal("1.1"),
        "market",
        None,
        None,
    )


def test_two_concurrent_claims_cannot_both_proceed() -> None:
    """A lookup alone lets both requests through; the claim must be atomic."""
    import threading

    from api import idempotency

    a = idempotency.fingerprint("BTCUSD", "BUY", __import__("decimal").Decimal("1"), "market", None, None)
    b = idempotency.fingerprint("ETHUSD", "SELL", __import__("decimal").Decimal("2"), "market", None, None)

    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def claim(fp: str) -> None:
        barrier.wait()
        outcomes.append(idempotency.reserve("a33", "dup", fp)[0])

    threads = [threading.Thread(target=claim, args=(fp,)) for fp in (a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(outcomes) == ["conflict", "proceed"], outcomes


def test_a_second_request_while_the_first_is_in_flight_is_told_to_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from api import idempotency

    client, headers = _client_with(monkeypatch)
    fingerprint = idempotency.fingerprint(
        ORDER["symbol"],
        ORDER["side"],
        __import__("decimal").Decimal(ORDER["qty"]),
        ORDER["order_type"],
        None,
        __import__("decimal").Decimal(ORDER["market_price"]),
    )
    outcome, token = idempotency.reserve("a33", "order-1", fingerprint)
    assert outcome == "proceed"

    try:
        response = client.post("/orders", headers=headers, json=ORDER)
        assert response.status_code == 409
        assert response.json()["detail"]["error"] == "idempotency_in_progress"
    finally:
        idempotency.release(token, "a33", "order-1")

    # once released, the same request goes through
    assert client.post("/orders", headers=headers, json=ORDER).status_code == 200


def test_a_refused_request_releases_its_reservation(monkeypatch: pytest.MonkeyPatch) -> None:
    """A safety veto must not leave the id reserved for the rest of the process's life."""
    from api import idempotency

    client, headers = _client_with(monkeypatch)

    # First request succeeds and records the id.
    assert client.post("/orders", headers=headers, json=ORDER).status_code == 200

    # A second id whose request is vetoed by the cooldown layer: same symbol twice with
    # a fresh key is refused, and that id must be free again.
    fresh = dict(ORDER, client_order_id="order-2")
    refused = client.post("/orders", headers=headers, json=fresh)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "safety_check_failed"

    # If the refusal leaked the reservation, this retry would answer
    # idempotency_in_progress instead of being evaluated again.
    retried = client.post("/orders", headers=headers, json=fresh)
    assert retried.status_code == 409
    assert retried.json()["detail"]["error"] == "safety_check_failed"
    assert idempotency.reserve("a33", "order-2", "unused")[0] == "proceed"

