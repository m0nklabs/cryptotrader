# API authentication and scopes

The mutating endpoints of the main API require a scoped credential. Reads are
still open, see [Residual risk](#residual-risk).

## What is protected

| Endpoint | Required scope |
|---|---|
| `POST /orders` | `paper:write` |
| `DELETE /orders/{order_id}` | `paper:write` |
| `POST /positions/{symbol}/close` | `paper:write` |

The guard lives in [`api/auth.py`](../api/auth.py) and is attached to those
routes as a FastAPI dependency. `tests/test_api_auth.py` asserts both the
behaviour and the wiring, so removing a guard from a route fails the suite
rather than silently reopening the write path.

## Issuing a key

Keys are stored as hashes. The secret is shown once, at creation, and the API
host never holds it in plaintext:

```bash
cd /home/flip/cryptotrader
.venv/bin/python -m api.auth generate a33 "paper:write+read"
```

That prints the key for the client and an entry for `.env` on this host:

```
CRYPTOTRADER_API_KEYS=a33:1c245e6c6cf2:8b1f9f72...:paper:write+read
```

Multiple keys are comma-separated, so each consumer gets its own entry and can
be revoked alone by deleting its entry and restarting the API.

## Scopes

- `read` — reserved for the read surface once reads are scoped; nothing enforces
  it yet.
- `paper:write` — place, cancel and close paper orders.
- `live:write` — implies `paper:write`; reserved for a live surface that does not
  exist. `paper:write` never implies `live:write`.

## Presenting a key

```
Authorization: Bearer <prefix>.<secret>
```

The prefix selects the row, the SHA-256 of the full key is compared with the
stored digest in constant time, and the scope is checked against the route.

## Error contract

Refusals are structured and never retryable, so a client can tell "fix your
request" from "come back later":

```json
{"detail": {"error": "scope_missing", "message": "...", "retryable": false}}
```

| `error` | Status | Meaning |
|---|---|---|
| `auth_required` | 401 | No credential presented, and the request is not from this host |
| `invalid_key` | 401 | Prefix unknown or digest mismatch |
| `scope_missing` | 403 | Valid key, insufficient scope |

A missing or malformed `CRYPTOTRADER_API_KEYS` entry does not fail open: a request
from outside this host is refused, and the malformed entry is reported on stderr.

## The loopback exception

Requests from `127.0.0.1` / `::1` are trusted without a key. The dashboard reaches
the API through the Vite proxy on `127.0.0.1` and holds no credential of its own,
so requiring a key from it would break the UI without making anything safer: a
key embedded in a browser bundle is public by construction.

## Residual risk

Stated rather than hidden:

- **A compromised local process can still write.** It does not need a key. Closing
  that needs a browser session or a same-origin token — a separate change.
- **Reads are unauthenticated.** Anyone who can reach `:8000` can read orders,
  positions and candles. That is the next step, not a solved problem.
- **No inbound rate limiting.** `RateLimitMiddleware` only parses response
  headers; it throttles nothing. A client must limit itself.
- **No idempotency.** A retried `POST /orders` can duplicate an order — see #492.

## Related

- #426 — the unauthenticated mutation surface this closes for non-local clients.
- #491 — `/wallet/balances` returns unmarked mock data.
- #492 — idempotency key on `POST /orders`.
