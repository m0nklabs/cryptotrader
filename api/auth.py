"""Scope-based API key authentication for the mutating endpoints.

Why this exists
---------------
Any client that can reach this API could place, cancel and close paper orders
(#426). "Local network only" was a reachability claim, not a boundary: the
service binds 0.0.0.0 and the only credential check in the whole API applies to
the AI router.

Design
------
Keys are declared in the environment as *hashes*, never as secrets:

    CRYPTOTRADER_API_KEYS="name:prefix:sha256hex:scope+scope"

A key is presented as ``Authorization: Bearer <prefix>.<secret>``. The prefix
selects the row, the SHA-256 of the full key is compared with the stored digest
using :func:`hmac.compare_digest`. A leaked ``.env`` therefore yields no usable
credential, and the repository never carries one.

Generate a key with::

    python -m api.auth generate a33 "paper:write"

which prints the secret once and the environment entry to install.

The loopback exception
----------------------
Requests from this host are trusted without a key, because the dashboard talks
to the API through the Vite proxy on ``127.0.0.1`` and holds no credential of
its own. That keeps the UI working while closing the LAN exposure this issue was
filed about. The residual risk is real and documented: a compromised local
process can still write. Closing that needs a browser session or a same-origin
token, which is a separate change - not a half-done one here.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sys
from dataclasses import dataclass
from typing import Callable

import logging

from fastapi import Header, HTTPException, Request, status

logger = logging.getLogger(__name__)

SCOPE_READ = "read"
SCOPE_PAPER_WRITE = "paper:write"
SCOPE_LIVE_WRITE = "live:write"

VALID_SCOPES = frozenset({SCOPE_READ, SCOPE_PAPER_WRITE, SCOPE_LIVE_WRITE})

ENV_VAR = "CRYPTOTRADER_API_KEYS"

_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"})

# Origins that keep the local exemption: the dashboard, as the operator runs it.
# The whole origin is compared, not its port -- any page can be served on any port,
# so a port-only check lets http://evil.example:5176 through.
_DEFAULT_DASHBOARD_ORIGINS = "http://127.0.0.1:5176,http://localhost:5176"


@dataclass(frozen=True)
class Actor:
    """Who is making the request. Returned by :func:`require_scope`."""

    name: str
    scopes: frozenset[str]
    credential: str  # "key" for a presented key, "loopback" for a trusted local call


@dataclass(frozen=True)
class ApiKey:
    """A parsed credential row. Never holds the secret itself."""

    name: str
    prefix: str
    digest: str
    scopes: frozenset[str]

    def allows(self, scope: str) -> bool:
        if scope in self.scopes:
            return True
        # A live-write key can exercise the paper path; the reverse is not true.
        return scope == SCOPE_PAPER_WRITE and SCOPE_LIVE_WRITE in self.scopes


def hash_key(presented: str) -> str:
    """SHA-256 of the presented key, hex encoded."""
    return hashlib.sha256(presented.encode("utf-8")).hexdigest()


def parse_keys(raw: str | None) -> dict[str, ApiKey]:
    """Parse the ``CRYPTOTRADER_API_KEYS`` value into prefix -> :class:`ApiKey`.

    Malformed entries are skipped rather than raising: a typo in one entry must
    not lock everybody else out, but it must be visible, so it is logged once.
    """
    keys: dict[str, ApiKey] = {}
    if not raw:
        return keys

    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        # Bounded split: the scope field itself contains ':' ("paper:write"), so
        # an unbounded split would shred a valid entry into five parts.
        parts = entry.split(":", 3)
        if len(parts) != 4:
            _warn(f"ignoring malformed {ENV_VAR} entry (expected name:prefix:digest:scopes)")
            continue
        name, prefix, digest, scope_field = (part.strip() for part in parts)
        scopes = frozenset(s for s in (scope_field.replace("+", ",").split(",")) if s.strip())
        unknown = scopes - VALID_SCOPES
        if not name or not prefix or not digest or not scopes:
            _warn(f"ignoring incomplete {ENV_VAR} entry for {name or '<unnamed>'}")
            continue
        if unknown:
            _warn(f"ignoring unknown scopes {sorted(unknown)} on key {name}")
            continue
        keys[prefix] = ApiKey(name=name, prefix=prefix, digest=digest, scopes=scopes)
    return keys


def _warn(message: str) -> None:
    print(f"[api.auth] {message}", file=sys.stderr)


_cache: tuple[str, dict[str, ApiKey]] | None = None


def configured_keys() -> dict[str, ApiKey]:
    """Parse and cache the configured keys, keyed by the raw environment value."""
    global _cache
    raw = os.environ.get(ENV_VAR, "")
    if _cache is None or _cache[0] != raw:
        _cache = (raw, parse_keys(raw))
    return _cache[1]


def _is_loopback(request: Request) -> bool:
    client = getattr(request, "client", None)
    host = getattr(client, "host", None)
    return host in _LOOPBACK


def _forwarded_chain(request: Request) -> list[str]:
    """Addresses a proxy reports for the original client, nearest first."""
    raw = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip") or ""
    return [hop.strip() for hop in raw.split(",") if hop.strip()]


def _is_trusted_local(request: Request) -> bool:
    """True only for a request that provably came from this host.

    The socket being loopback is not enough: the dashboard's Vite proxy forwards
    to 127.0.0.1 while itself listening on 0.0.0.0, so a LAN client reaching the
    proxy would otherwise arrive here as a local caller. When a proxy identifies
    the original client (``X-Forwarded-For``), **every** reported hop must be local.

    Every hop, not the first one: ``http-proxy`` appends the socket address to the
    header it received, so a LAN caller that sends ``X-Forwarded-For: 127.0.0.1``
    through the proxy produces ``127.0.0.1, <real address>``. Trusting the first
    entry would let the caller write its own alibi.
    """
    if not _is_loopback(request):
        return False
    chain = _forwarded_chain(request)
    if not chain:
        return True
    return all(hop in _LOOPBACK for hop in chain)


def _trusted_origins() -> frozenset[str]:
    """Origins allowed to keep the local exemption, read at use time."""
    raw = os.environ.get("CRYPTOTRADER_DASHBOARD_ORIGINS", _DEFAULT_DASHBOARD_ORIGINS)
    return frozenset(origin.strip().rstrip("/").lower() for origin in raw.split(",") if origin.strip())


def _is_browser_origin(request: Request) -> bool:
    """True when a browser from somewhere other than the dashboard sent this.

    A plain HTML form on any web page can POST to ``http://127.0.0.1:8000`` without a
    bearer header and without a CORS preflight, so the socket being loopback says
    nothing about the sender. Only a configured dashboard origin keeps the local
    exemption, and the comparison is a plain string match: no parsing step that a
    malformed header can turn into an exception.
    """
    origin = request.headers.get("origin")
    if not origin:
        return False
    return origin.strip().rstrip("/").lower() not in _trusted_origins()


def _presented(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def _deny(status_code: int, error: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": error, "message": message, "retryable": False},
    )


LOCAL_ACTOR = Actor(name="local", scopes=frozenset(VALID_SCOPES), credential="loopback")


def require_scope(scope: str) -> Callable[..., Actor]:
    """Build a dependency enforcing ``scope`` and returning the verified actor."""

    def dependency(
        request: Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> Actor:
        presented = _presented(authorization)

        # A presented credential is always verified, even from this host: the local
        # exemption is for the caller that has none. Otherwise a loopback caller could
        # present a read-only key and mutate anyway, and its audit record would say
        # "local" instead of naming the key that asked.
        if presented is None:
            if _is_trusted_local(request):
                if _is_browser_origin(request):
                    raise _deny(
                        status.HTTP_401_UNAUTHORIZED,
                        "auth_required",
                        "Cross-origin browser request: send 'Authorization: Bearer <key>'.",
                    )
                logger.info(
                    "mutating request %s %s by %s (%s)",
                    request.method,
                    request.url.path,
                    LOCAL_ACTOR.name,
                    LOCAL_ACTOR.credential,
                )
                return LOCAL_ACTOR
            raise _deny(
                status.HTTP_401_UNAUTHORIZED,
                "auth_required",
                "This endpoint requires a credential: send 'Authorization: Bearer <key>'.",
            )

        prefix, _, _secret = presented.partition(".")
        key = configured_keys().get(prefix)
        if key is None or not hmac.compare_digest(key.digest, hash_key(presented)):
            raise _deny(
                status.HTTP_401_UNAUTHORIZED,
                "invalid_key",
                "The presented credential is not valid.",
            )

        if not key.allows(scope):
            raise _deny(
                status.HTTP_403_FORBIDDEN,
                "scope_missing",
                f"This credential does not carry the '{scope}' scope.",
            )

        logger.info(
            "mutating request %s %s by %s (%s)",
            request.method,
            request.url.path,
            key.name,
            "key",
        )
        return Actor(name=key.name, scopes=key.scopes, credential="key")

    return dependency


def generate_key(name: str, scopes: list[str] | str) -> tuple[str, str]:
    """Create a key. Returns ``(presented_key, env_entry)``; the secret is not stored."""
    if isinstance(scopes, str):
        scopes = [s for s in scopes.replace(",", "+").split("+") if s]
    unknown = set(scopes) - VALID_SCOPES
    if unknown:
        raise ValueError(f"unknown scopes: {sorted(unknown)}; valid: {sorted(VALID_SCOPES)}")
    if not scopes:
        raise ValueError("at least one scope is required")

    prefix = secrets.token_hex(6)
    presented = f"{prefix}.{secrets.token_hex(32)}"
    entry = f"{name}:{prefix}:{hash_key(presented)}:{'+'.join(scopes)}"
    return presented, entry


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] != "generate":
        print("usage: python -m api.auth generate <name> <scope[+scope]>", file=sys.stderr)
        return 2
    if len(argv) < 3:
        print("usage: python -m api.auth generate <name> <scope[+scope]>", file=sys.stderr)
        return 2

    presented, entry = generate_key(argv[1], argv[2])
    print("Key (shown once, store it where the client can read it):")
    print(f"  {presented}")
    print(f"Add this to .env on the API host ({ENV_VAR}, comma-separate multiple keys):")
    print(f"  {ENV_VAR}={entry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
