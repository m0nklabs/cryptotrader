"""Tests for the API key scopes on the mutating endpoints (#426).

The unit tests exercise the dependency directly; the last test guards the wiring
so a later refactor cannot quietly drop the guard from a route.
"""

from pathlib import Path
import sys

import pytest
from fastapi import HTTPException
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api import auth
from api.auth import (
    ENV_VAR,
    SCOPE_LIVE_WRITE,
    SCOPE_PAPER_WRITE,
    generate_key,
    hash_key,
    parse_keys,
    require_scope,
)


def make_request(
    host: str,
    forwarded_for: str | None = None,
    origin: str | None = None,
) -> Request:
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode()))
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/orders",
            "client": (host, 12345),
            "headers": headers,
        }
    )


def key_env(name: str = "a33", scopes: str = "paper:write") -> tuple[str, str]:
    """Return (presented_key, env_value)."""
    presented, entry = generate_key(name, scopes)
    return presented, entry


class TestParseKeys:
    def test_parses_a_single_scope_containing_a_colon(self) -> None:
        keys = parse_keys("a33:abc123:deadbeef:paper:write")

        assert set(keys) == {"abc123"}
        assert keys["abc123"].scopes == {"paper:write"}

    def test_parses_multiple_scopes(self) -> None:
        keys = parse_keys("a33:abc123:deadbeef:paper:write+read")

        assert keys["abc123"].scopes == {"paper:write", "read"}

    def test_rejects_unknown_scope(self) -> None:
        assert parse_keys("a33:abc123:deadbeef:admin") == {}

    def test_skips_malformed_and_keeps_the_rest(self) -> None:
        keys = parse_keys("broken,ok:aa11:dead:read")

        assert set(keys) == {"aa11"}

    def test_empty_value_yields_no_keys(self) -> None:
        assert parse_keys(None) == {}
        assert parse_keys("") == {}


class TestGenerateKey:
    def test_presented_key_matches_the_stored_digest(self) -> None:
        presented, entry = key_env()

        assert entry.startswith("a33:")
        assert hash_key(presented) in entry
        # The secret is not in the environment entry.
        secret_part = presented.split(".", 1)[1]
        assert secret_part not in entry

    def test_generated_key_authenticates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        presented, entry = key_env()
        monkeypatch.setenv(ENV_VAR, entry)

        actor = require_scope(SCOPE_PAPER_WRITE)(
            make_request("203.0.113.5"),
            f"Bearer {presented}",
        )
        assert actor.name == "a33"
        assert actor.credential == "key"

    def test_rejects_unknown_scope(self) -> None:
        with pytest.raises(ValueError):
            generate_key("a33", "admin")


class TestRequireScope:
    def test_loopback_is_trusted_without_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(ENV_VAR, raising=False)

        actor = require_scope(SCOPE_PAPER_WRITE)(make_request("127.0.0.1"), None)
        assert actor.name == "local"
        assert actor.credential == "loopback"

    def test_loopback_proxying_a_lan_client_is_not_trusted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The Vite proxy listens on 0.0.0.0 and forwards from 127.0.0.1.

        Trusting the socket address alone would let any LAN client write through it.
        """
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("127.0.0.1", forwarded_for="203.0.113.5"),
                None,
            )

        assert excinfo.value.status_code == 401
        assert excinfo.value.detail["error"] == "auth_required"

    def test_spoofed_forwarding_cannot_make_a_lan_caller_local(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """http-proxy appends the real address, so the chain has a foreign hop.

        A caller that sends ``X-Forwarded-For: 127.0.0.1`` through the proxy
        produces ``127.0.0.1, 203.0.113.5``. Trusting the first hop would let it
        write its own alibi.
        """
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("127.0.0.1", forwarded_for="127.0.0.1, 203.0.113.5"),
                None,
            )

        assert excinfo.value.status_code == 401
        assert excinfo.value.detail["error"] == "auth_required"

    def test_cross_origin_browser_request_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A page on any site can form-POST to 127.0.0.1 without a bearer header."""
        monkeypatch.delenv(ENV_VAR, raising=False)

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("127.0.0.1", origin="https://evil.example"),
                None,
            )

        assert excinfo.value.status_code == 401
        assert excinfo.value.detail["error"] == "auth_required"

    def test_dashboard_origin_keeps_the_local_exemption(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(ENV_VAR, raising=False)

        actor = require_scope(SCOPE_PAPER_WRITE)(
            make_request("127.0.0.1", origin="http://127.0.0.1:5176"),
            None,
        )

        assert actor.credential == "loopback"

    def test_another_host_on_the_dashboard_port_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A port-only check lets any page served on port 5176 through."""
        monkeypatch.delenv(ENV_VAR, raising=False)

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("127.0.0.1", origin="http://evil.example:5176"),
                None,
            )

        assert excinfo.value.status_code == 401
        assert excinfo.value.detail["error"] == "auth_required"

    def test_a_malformed_origin_is_refused_without_an_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An origin the code cannot read is a refusal, not a 500."""
        monkeypatch.delenv(ENV_VAR, raising=False)

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("127.0.0.1", origin="http://localhost:invalid"),
                None,
            )

        assert excinfo.value.status_code == 401

    def test_a_configured_dashboard_origin_is_trusted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(ENV_VAR, raising=False)
        monkeypatch.setenv("CRYPTOTRADER_DASHBOARD_ORIGINS", "http://192.168.1.2:5176")

        actor = require_scope(SCOPE_PAPER_WRITE)(
            make_request("127.0.0.1", origin="http://192.168.1.2:5176"),
            None,
        )

        assert actor.credential == "loopback"

    def test_loopback_proxying_a_local_browser_is_trusted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(ENV_VAR, raising=False)

        actor = require_scope(SCOPE_PAPER_WRITE)(
            make_request("127.0.0.1", forwarded_for="127.0.0.1"),
            None,
        )

        assert actor.credential == "loopback"

    def test_remote_without_a_key_is_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(make_request("203.0.113.5"), None)

        assert excinfo.value.status_code == 401
        assert excinfo.value.detail["error"] == "auth_required"
        assert excinfo.value.detail["retryable"] is False

    def test_remote_with_an_unknown_key_is_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("203.0.113.5"),
                "Bearer aa11.deadbeef",
            )

        assert excinfo.value.status_code == 401
        assert excinfo.value.detail["error"] == "invalid_key"

    def test_remote_without_the_scope_is_forbidden(self, monkeypatch: pytest.MonkeyPatch) -> None:
        presented, entry = key_env(scopes="read")
        monkeypatch.setenv(ENV_VAR, entry)

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("203.0.113.5"),
                f"Bearer {presented}",
            )

        assert excinfo.value.status_code == 403
        assert excinfo.value.detail["error"] == "scope_missing"

    def test_live_scope_implies_paper_scope(self) -> None:
        key = auth.ApiKey(
            name="a33",
            prefix="aa11",
            digest="dead",
            scopes=frozenset({SCOPE_LIVE_WRITE}),
        )

        assert key.allows(SCOPE_PAPER_WRITE) is True

    def test_paper_scope_does_not_imply_live_scope(self) -> None:
        key = auth.ApiKey(
            name="a33",
            prefix="aa11",
            digest="dead",
            scopes=frozenset({SCOPE_PAPER_WRITE}),
        )

        assert key.allows(SCOPE_LIVE_WRITE) is False


class TestEnforcementOverHttp:
    """HTTP-level checks: a dependency declared but never run protects nothing.

    These use a non-loopback client address, so the local exception cannot mask a
    missing guard, and they go through the real app so the wiring is exercised.
    """

    REMOTE = ("203.0.113.5", 49152)

    @staticmethod
    def _client():
        from fastapi.testclient import TestClient

        from api.main import app

        return TestClient(app, client=TestEnforcementOverHttp.REMOTE)

    def test_place_order_without_a_credential_is_refused(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        response = self._client().post("/orders", json={})

        assert response.status_code == 401
        assert response.json()["detail"]["error"] == "auth_required"

    def test_cancel_order_without_a_credential_is_refused(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        response = self._client().delete("/orders/1")

        assert response.status_code == 401

    def test_close_position_without_a_credential_is_refused(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        response = self._client().post("/positions/BTCUSD/close?market_price=1")

        assert response.status_code == 401

    def test_read_only_credential_cannot_place_an_order(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        presented, entry = key_env(scopes="read")
        monkeypatch.setenv(ENV_VAR, entry)

        response = self._client().post(
            "/orders",
            json={},
            headers={"Authorization": f"Bearer {presented}"},
        )

        assert response.status_code == 403
        assert response.json()["detail"]["error"] == "scope_missing"


class TestHandlersWriteTheAudit:
    """The routes must call the audit writer, not merely have one.

    The writer's own tests would stay green if the three await lines in api/main.py
    were deleted, and every mutation would silently stop being recorded. These go
    through the real app with a real credential and record what the routes asked for.
    """

    REMOTE = ("203.0.113.5", 49152)
    ORDER = {
        "symbol": "BTCUSD",
        "side": "BUY",
        "qty": "1.0",
        "order_type": "market",
        "market_price": "50000",
    }
    RESTING = {
        "symbol": "BTCUSD",
        "side": "BUY",
        "qty": "1.0",
        "order_type": "limit",
        "limit_price": "49000",
    }

    @pytest.fixture(autouse=True)
    def _clean_executor(self):
        """Every test starts from an empty book, as the paper-trading suite does."""
        from api.main import _get_paper_executor

        from api.main import (
            _automation_config,
            _cooldown_check,
            _get_signal_dedup,
            _get_trade_history,
        )

        executor = _get_paper_executor()
        executor._orders.clear()
        executor._positions.clear()
        executor._last_prices.clear()
        executor._order_book._orders.clear()
        executor._next_order_id = 1

        # The cooldown and dedup state is shared across the app, so an order placed by
        # the previous test would otherwise be refused as a duplicate signal.
        th = _get_trade_history()
        th.trades.clear()
        if _cooldown_check is not None:
            _cooldown_check.__dict__.clear()
            _cooldown_check.__dict__["config"] = _automation_config
            _cooldown_check.__dict__["trade_history"] = th
        dedup = _get_signal_dedup()
        if hasattr(dedup, "last_signal") and dedup.last_signal is not None:
            dedup.last_signal.clear()

    @pytest.fixture
    def calls(self, monkeypatch: pytest.MonkeyPatch):
        from api import order_audit

        recorded: dict[str, list] = {"begin": [], "complete": [], "abandon": []}

        async def _begin(actor, **kwargs):
            # Both identity fields are captured: a route that passed the wrong actor, or
            # lost the credential, must fail these tests.
            recorded["begin"].append(
                {
                    "actor": getattr(actor, "name", "?"),
                    "credential": getattr(actor, "credential", "?"),
                    **kwargs,
                }
            )
            return 99

        async def _complete(log_id, **kwargs):
            recorded["complete"].append({"log_id": log_id, **kwargs})
            return None

        async def _abandon(log_id, reason):
            recorded["abandon"].append({"log_id": log_id, "reason": reason})
            return None

        monkeypatch.setattr(order_audit, "begin", _begin)
        monkeypatch.setattr(order_audit, "complete", _complete)
        monkeypatch.setattr(order_audit, "abandon", _abandon)
        return recorded

    def _client(self, monkeypatch: pytest.MonkeyPatch):
        from fastapi.testclient import TestClient

        from api.main import app

        presented, entry = key_env()
        monkeypatch.setenv(ENV_VAR, entry)
        return TestClient(app, client=self.REMOTE), {"Authorization": f"Bearer {presented}"}

    def test_placing_an_order_records_the_intent_and_the_outcome(
        self,
        monkeypatch: pytest.MonkeyPatch,
        calls: dict,
    ) -> None:
        client, headers = self._client(monkeypatch)

        response = client.post("/orders", headers=headers, json=self.ORDER)

        assert response.status_code == 200
        assert calls["begin"], "the route never asked to record the order"
        intent = calls["begin"][0]
        assert intent["event_type"] == "CREATED"
        assert intent["symbol"] == "BTCUSD"
        assert intent["actor"] == "a33"
        assert intent["credential"] == "key"
        assert calls["complete"], "the outcome was never recorded"
        assert calls["complete"][0]["log_id"] == 99
        # The outcome must point at the order the response reported, not some other id.
        recorded_order = calls["complete"][0]["order"]
        assert str(recorded_order.order_id) == str(response.json()["order"]["order_id"])
        assert not calls["abandon"]

    def test_cancelling_an_order_records_the_cancellation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        calls: dict,
    ) -> None:
        client, headers = self._client(monkeypatch)
        # A resting limit order: a market order fills at once and cannot be cancelled.
        placed = client.post("/orders", headers=headers, json=self.RESTING)
        order_id = placed.json()["order"]["order_id"]
        calls["begin"].clear()
        calls["complete"].clear()

        response = client.delete(f"/orders/{order_id}", headers=headers)

        assert response.status_code == 200
        assert calls["begin"][0]["event_type"] == "CANCELLED"
        assert calls["begin"][0]["actor"] == "a33"
        assert calls["begin"][0]["credential"] == "key"
        assert calls["complete"][0]["event_type"] == "CANCELLED"
        assert str(calls["complete"][0]["order"].order_id) == str(order_id)

    def test_closing_a_position_records_the_close(
        self,
        monkeypatch: pytest.MonkeyPatch,
        calls: dict,
    ) -> None:
        client, headers = self._client(monkeypatch)
        placed = client.post("/orders", headers=headers, json=self.ORDER)
        assert placed.status_code == 200
        calls["begin"].clear()
        calls["complete"].clear()

        response = client.post(
            "/positions/BTCUSD/close",
            headers=headers,
            params={"market_price": "51000"},
        )

        assert response.status_code == 200
        assert calls["begin"][0]["event_type"] == "CLOSED"
        assert calls["begin"][0]["actor"] == "a33"
        assert calls["begin"][0]["credential"] == "key"
        # closing a long executes a SELL; the record must say so
        assert calls["begin"][0]["side"] == "SELL"
        assert calls["complete"][0]["event_type"] == "CLOSED"
        # the close's outcome must belong to the closing order the response returned
        assert str(calls["complete"][0]["order"].order_id) == str(
            response.json()["close_order"]["order_id"]
        )


class TestWriteAheadAudit:
    """The record is written before the mutation, or the mutation does not happen.

    Recording after the fact loses exactly the events worth keeping: the ones where
    the process died, the database dropped, or the write never landed. These tests
    drive ``api.order_audit`` directly; the route wiring is covered separately.
    """

    @pytest.fixture(autouse=True)
    def _clean_state(self, monkeypatch: pytest.MonkeyPatch):
        from api import order_audit

        monkeypatch.setattr(order_audit, "_unavailable_until", 0.0)
        monkeypatch.setattr(order_audit, "_pool", None)

    @staticmethod
    def _actor():
        from api.auth import Actor

        return Actor(name="a33", scopes=frozenset({"paper:write"}), credential="key")

    @staticmethod
    def _order():
        from decimal import Decimal

        from core.execution.paper import PaperOrder

        return PaperOrder(
            order_id=42,
            symbol="BTCUSD",
            side="BUY",
            order_type="market",
            qty=Decimal("0.5"),
            status="FILLED",
            fill_price=Decimal("100"),
        )

    @staticmethod
    def _patch_pool(monkeypatch: pytest.MonkeyPatch, recorder: dict):
        from api import order_audit

        class _Conn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def execute(self, *args, **kwargs):
                recorder["update"] = (args, kwargs)
                return "UPDATE 1"

        class _Pool:
            def acquire(self):
                return _Conn()

        async def _get_pool():
            return _Pool()

        async def _log(conn, **kwargs):
            recorder["insert"] = kwargs
            return 7

        monkeypatch.setattr(order_audit, "_get_pool", _get_pool)
        monkeypatch.setattr(order_audit.order_audit_log, "log_order_event", _log)

    @pytest.mark.asyncio
    async def test_begin_records_the_actor_before_the_order_exists(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import order_audit

        recorder: dict = {}
        self._patch_pool(monkeypatch, recorder)

        log_id = await order_audit.begin(
            self._actor(),
            event_type="CREATED",
            symbol="BTCUSD",
            side="BUY",
            order_type="market",
            quantity="0.5",
        )

        assert log_id == 7
        insert = recorder["insert"]
        assert insert["status"] == order_audit.PENDING
        assert insert["metadata"]["actor"] == "a33"
        assert insert["metadata"]["credential"] == "key"
        assert insert["metadata"]["state"] == "intent"

    @pytest.mark.asyncio
    async def test_an_unwritable_audit_refuses_the_mutation(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import order_audit

        async def _down():
            raise RuntimeError("database is down")

        monkeypatch.setattr(order_audit, "_get_pool", _down)

        with pytest.raises(order_audit.AuditUnavailable):
            await order_audit.begin(
                self._actor(),
                event_type="CREATED",
                symbol="BTCUSD",
                side="BUY",
                order_type="market",
            )

    @pytest.mark.asyncio
    async def test_a_failure_backs_off_instead_of_probing_per_request(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import order_audit

        attempts = []

        async def _down():
            attempts.append(1)
            raise RuntimeError("database is down")

        monkeypatch.setattr(order_audit, "_get_pool", _down)

        for _ in range(3):
            with pytest.raises(order_audit.AuditUnavailable):
                await order_audit.begin(
                    self._actor(),
                    event_type="CREATED",
                    symbol="BTCUSD",
                    side="BUY",
                    order_type="market",
                )

        assert len(attempts) == 1

    @pytest.mark.asyncio
    async def test_complete_fills_in_the_outcome(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import order_audit

        recorder: dict = {}
        self._patch_pool(monkeypatch, recorder)

        await order_audit.complete(7, order=self._order(), event_type="CREATED")

        args = recorder["update"][0]
        params = args[1:]  # execute(query, *params): the query is argument zero
        assert params[0] == 7
        assert params[1] == "42"  # real order id
        assert params[2] == "FILLED"  # status

    @pytest.mark.asyncio
    async def test_a_failed_outcome_write_does_not_undo_the_order(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import order_audit

        recorder: dict = {}
        self._patch_pool(monkeypatch, recorder)

        async def _boom(*args, **kwargs):
            raise RuntimeError("write failed")

        monkeypatch.setattr(order_audit.order_audit_log, "update_order_event", _boom)

        # The order already executed; raising here would report a failure that did not happen.
        await order_audit.complete(7, order=self._order())

    @pytest.mark.asyncio
    async def test_abandon_marks_a_refused_mutation(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import order_audit

        recorder: dict = {}
        self._patch_pool(monkeypatch, recorder)

        await order_audit.abandon(7, "orchestrator rejected the order")

        # The captured UPDATE must actually carry the refusal, not merely happen.
        args = recorder["update"][0]
        params = args[1:]  # execute(query, *params): the query is argument zero
        assert params[0] == 7
        assert params[2] == order_audit.UNKNOWN  # status
        assert params[3] == "REFUSED"  # event type
        assert '"state": "refused"' in params[6]  # metadata says why

    @pytest.mark.asyncio
    async def test_the_cursor_survives_a_sweep_that_hits_its_page_limit(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A backlog larger than one sweep must continue, not restart at the top."""
        from api import order_audit

        row = {
            "id": 1,
            "order_id": "1",
            "symbol": "BTCUSD",
            "side": "BUY",
            "event_time": "2026-12-14T05:00:00Z",
            "metadata": '{"actor": "a33"}',
        }
        calls = []

        class _Conn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def fetch(self, *args):
                calls.append(args)
                return [row] * order_audit.REPLAY_PAGE_SIZE  # always a full page

        class _Pool:
            def acquire(self):
                return _Conn()

        async def _get_pool():
            return _Pool()

        monkeypatch.setattr(order_audit, "_get_pool", _get_pool)
        monkeypatch.setattr(order_audit, "MAX_REPLAY_PAGES", 2)
        monkeypatch.setattr(order_audit, "_replay_cursor", (None, 0))

        await order_audit.replay_pending()

        # The sweep hit its limit, so the next one must resume rather than restart.
        assert order_audit._replay_cursor[0] is not None
        first_cursor = calls[0][-3]
        assert first_cursor is None
        assert calls[1][-3] is not None

    @pytest.mark.asyncio
    async def test_replay_pages_through_every_unresolved_intent(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Reporting the same oldest page forever would hide the 201st intent."""
        from api import order_audit

        page = [
            {
                "id": i,
                "order_id": str(i),
                "symbol": "BTCUSD",
                "side": "BUY",
                "event_time": "2026-12-14T05:00:00Z",
                "metadata": '{"actor": "a33"}',
            }
            for i in range(1, 201)
        ]
        calls = []

        class _Conn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def fetch(self, *args):
                calls.append(args)
                # First sweep: a full page (more may follow). Second: the remainder.
                return page if len(calls) == 1 else page[:1]

        class _Pool:
            def acquire(self):
                return _Conn()

        async def _get_pool():
            return _Pool()

        monkeypatch.setattr(order_audit, "_get_pool", _get_pool)
        monkeypatch.setattr(order_audit, "MAX_REPLAY_PAGES", 5)

        reported = await order_audit.replay_pending()

        assert len(calls) == 2, "a full page must be followed by another read"
        assert reported == 201
        # the second read carries a cursor instead of starting from the top again
        assert calls[1][-3] is not None

    @pytest.mark.asyncio
    async def test_replay_runs_periodically_not_only_at_startup(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A crash-and-restart inside the grace window must still be surfaced.

        Startup runs replay once; a row younger than the window is skipped then, so
        without a loop the process would never look again.
        """
        import asyncio

        from api import order_audit

        real_sleep = asyncio.sleep
        calls = []

        async def _fake_replay():
            calls.append(1)
            return 1

        async def _fast_sleep(_seconds):
            if len(calls) >= 2:
                raise asyncio.CancelledError
            await real_sleep(0)

        monkeypatch.setattr(order_audit, "replay_pending", _fake_replay)
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        with pytest.raises(asyncio.CancelledError):
            await order_audit.replay_loop(interval_seconds=1)

        assert len(calls) >= 2

    @pytest.mark.asyncio
    async def test_replay_surfaces_pending_mutations(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog,
    ) -> None:
        from api import order_audit

        class _Conn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def fetch(self, *args, **kwargs):
                return [
                    {
                        "id": 9,
                        "order_id": "42",
                        "symbol": "BTCUSD",
                        "side": "BUY",
                        "event_time": "2026-12-14T05:00:00Z",
                        "metadata": '{"actor": "a33"}',
                    }
                ]

        class _Pool:
            def acquire(self):
                return _Conn()

        async def _get_pool():
            return _Pool()

        monkeypatch.setattr(order_audit, "_get_pool", _get_pool)

        with caplog.at_level("ERROR"):
            count = await order_audit.replay_pending()

        assert count == 1
        assert "outcome never recorded" in caplog.text


class TestLocalCallerWithACredential:
    """A presented key is verified even from this host.

    The local exemption is for the caller that has no credential. Skipping a
    presented one let a read-only key mutate from loopback and recorded the
    credential as "local".
    """

    def test_a_read_only_key_cannot_mutate_from_loopback(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        presented, entry = key_env(scopes="read")
        monkeypatch.setenv(ENV_VAR, entry)

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("127.0.0.1"),
                f"Bearer {presented}",
            )

        assert excinfo.value.status_code == 403
        assert excinfo.value.detail["error"] == "scope_missing"

    def test_a_valid_key_keeps_its_identity_on_loopback(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        presented, entry = key_env()
        monkeypatch.setenv(ENV_VAR, entry)

        actor = require_scope(SCOPE_PAPER_WRITE)(
            make_request("127.0.0.1"),
            f"Bearer {presented}",
        )

        assert actor.credential == "key"
        assert actor.name == "a33"

    def test_an_invalid_key_is_refused_even_on_loopback(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(ENV_VAR, key_env()[1])

        with pytest.raises(HTTPException) as excinfo:
            require_scope(SCOPE_PAPER_WRITE)(
                make_request("127.0.0.1"),
                "Bearer nope.nope",
            )

        assert excinfo.value.status_code == 401
        assert excinfo.value.detail["error"] == "invalid_key"

    def test_a_valid_key_is_not_blocked_by_the_browser_origin_rule(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The origin rule guards the keyless path; a key is its own credential."""
        presented, entry = key_env()
        monkeypatch.setenv(ENV_VAR, entry)

        actor = require_scope(SCOPE_PAPER_WRITE)(
            make_request("127.0.0.1", origin="https://evil.example"),
            f"Bearer {presented}",
        )

        assert actor.credential == "key"

    @pytest.mark.asyncio
    async def test_the_outcome_write_merges_metadata_instead_of_replacing_it(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Erasing the actor on completion would defeat the whole trail."""
        from db.crud import trade_history as crud

        captured = {}

        class _Conn:
            async def execute(self, query, *args):
                captured["query"] = query
                captured["args"] = args
                return "UPDATE 1"

        await crud.update_order_event(_Conn(), 7, status="FILLED")

        # The JSON is merged in SQL, so the actor written at intent time survives.
        assert "|| $7::jsonb" in captured["query"]
