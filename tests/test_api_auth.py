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


class TestMutationAudit:
    """A mutation must leave a durable record of who performed it."""

    @pytest.fixture(autouse=True)
    def _reset_backoff(self, monkeypatch: pytest.MonkeyPatch):
        """Keep one test's failure from muting the next one's audit write."""
        from api import main as api_main

        monkeypatch.setattr(api_main, "_audit_unavailable_until", 0.0)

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

    @pytest.mark.asyncio
    async def test_successful_mutation_records_the_actor(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import main as api_main
        from api.auth import Actor

        captured = {}

        class _Conn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Pool:
            def acquire(self):
                return _Conn()

        async def _get_pool():
            return _Pool()

        async def _log(conn, **kwargs):
            captured.update(kwargs)
            return 1

        monkeypatch.setattr(api_main, "_get_audit_pool", _get_pool)
        monkeypatch.setattr(api_main.order_audit_log, "log_order_event", _log)

        await api_main._record_mutation(
            Actor(name="a33", scopes=frozenset({"paper:write"}), credential="key"),
            "CREATED",
            self._order(),
        )

        assert captured["order_id"] == "42"
        assert captured["event_type"] == "CREATED"
        assert captured["status"] == "FILLED"
        assert captured["metadata"] == {"actor": "a33", "credential": "key"}

    @pytest.mark.asyncio
    async def test_a_failed_audit_write_does_not_undo_the_mutation(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import main as api_main
        from api.auth import Actor

        async def _get_pool():
            raise RuntimeError("database is down")

        monkeypatch.setattr(api_main, "_get_audit_pool", _get_pool)

        # The order already executed; raising here would report a failure that did not happen.
        await api_main._record_mutation(
            Actor(name="local", scopes=frozenset(), credential="loopback"),
            "CREATED",
            self._order(),
        )


class TestAuditIsBounded:
    """The audit write must never hold a mutation open.

    Measured on this branch: a CI job sat for six hours with no output because
    ``asyncpg.create_pool`` waited on a database that never answered.
    """

    @pytest.fixture(autouse=True)
    def _reset_backoff(self, monkeypatch: pytest.MonkeyPatch):
        from api import main as api_main

        monkeypatch.setattr(api_main, "_audit_unavailable_until", 0.0)

    @staticmethod
    def _order():
        from decimal import Decimal

        from core.execution.paper import PaperOrder

        return PaperOrder(
            order_id=7,
            symbol="BTCUSD",
            side="BUY",
            order_type="market",
            qty=Decimal("1"),
            status="FILLED",
            fill_price=Decimal("100"),
        )

    @pytest.mark.asyncio
    async def test_a_hanging_database_does_not_hold_the_mutation(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import asyncio

        from api import main as api_main
        from api.auth import Actor

        async def _hang():
            await asyncio.sleep(3600)
            raise AssertionError("the timeout should have fired first")

        monkeypatch.setattr(api_main, "_get_audit_pool", _hang)
        monkeypatch.setattr(api_main, "AUDIT_WRITE_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(api_main, "_audit_unavailable_until", 0.0)

        started = asyncio.get_running_loop().time()
        await api_main._record_mutation(
            Actor(name="local", scopes=frozenset(), credential="loopback"),
            "CREATED",
            self._order(),
        )
        elapsed = asyncio.get_running_loop().time() - started

        assert elapsed < 2.0

    @pytest.mark.asyncio
    async def test_a_failure_backs_off_instead_of_retrying_per_request(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from api import main as api_main
        from api.auth import Actor

        attempts = []

        async def _fail():
            attempts.append(1)
            raise RuntimeError("database is down")

        monkeypatch.setattr(api_main, "_get_audit_pool", _fail)
        monkeypatch.setattr(api_main, "AUDIT_WRITE_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(api_main, "AUDIT_RETRY_AFTER_SECONDS", 30.0)
        monkeypatch.setattr(api_main, "_audit_unavailable_until", 0.0)

        actor = Actor(name="local", scopes=frozenset(), credential="loopback")
        await api_main._record_mutation(actor, "CREATED", self._order())
        await api_main._record_mutation(actor, "CREATED", self._order())
        await api_main._record_mutation(actor, "CREATED", self._order())

        # One attempt, then silence: a down database must not be probed per mutation.
        assert len(attempts) == 1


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
