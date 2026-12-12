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


def make_request(host: str) -> Request:
    return Request({"type": "http", "client": (host, 12345), "headers": []})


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

        require_scope(SCOPE_PAPER_WRITE)(
            make_request("203.0.113.5"),
            f"Bearer {presented}",
        )

    def test_rejects_unknown_scope(self) -> None:
        with pytest.raises(ValueError):
            generate_key("a33", "admin")


class TestRequireScope:
    def test_loopback_is_trusted_without_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(ENV_VAR, raising=False)

        require_scope(SCOPE_PAPER_WRITE)(make_request("127.0.0.1"), None)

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


class TestRouteWiring:
    """A guard that exists in a module but not on a route protects nothing."""

    @staticmethod
    def _protected(route) -> bool:
        return any(getattr(dep, "dependency", None) is not None for dep in route.dependencies)

    def test_mutating_routes_carry_a_scope_dependency(self) -> None:
        from api.main import app

        guarded = {
            ("POST", "/orders"),
            ("DELETE", "/orders/{order_id}"),
            ("POST", "/positions/{symbol}/close"),
        }
        found = {}
        for route in app.routes:
            for method in getattr(route, "methods", set()) or set():
                if (method, getattr(route, "path", None)) in guarded:
                    found[(method, route.path)] = self._protected(route)

        assert set(found) == guarded, f"routes not found: {guarded - set(found)}"
        assert all(found.values()), f"unguarded routes: {[k for k, v in found.items() if not v]}"
