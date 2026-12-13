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

## The local exception, and why the proxy is not a bypass

Requests from `127.0.0.1` / `::1` are trusted without a key, because the dashboard
reaches the API through the Vite proxy and holds no credential of its own. A key
embedded in a browser bundle would be public by construction, so requiring one from
the dashboard buys nothing.

The socket address alone is **not** enough to decide that. The Vite proxy listens on
`0.0.0.0:5176` (`host: true`) and forwards to `127.0.0.1:8000`, so a LAN client that
reaches the proxy arrives at the API with a loopback address. Trusting it would have
reopened exactly the hole #426 is about, one hop away.

A presented credential is always verified, even from this host. The exemption is for
the caller that has **none**: skipping a presented key would let a read-only credential
mutate from loopback and would record the request as "local" instead of naming the key.
The browser-origin rule likewise guards only the keyless path — a valid key is its own
credential, wherever the browser came from.

The rule is therefore: **trusted only if the socket is loopback AND the forwarded
chain is loopback too** — and only when no credential was presented.

- The proxy runs with `xfwd: true`, so it reports the original client in
  `X-Forwarded-For`.
- Loopback socket, no `X-Forwarded-For`, or a first hop of `127.0.0.1` / `::1` → local,
  trusted.
- Loopback socket with a LAN address in the chain → treated as a remote client and
  required to authenticate.

A third gate applies to browser requests. Any web page can submit a plain HTML form
to `http://127.0.0.1:8000/...` without a bearer header and without a CORS preflight, so
the socket being local says nothing about who sent it. A request that carries an
`Origin` header is refused even from loopback unless that **whole origin** is listed in
`CRYPTOTRADER_DASHBOARD_ORIGINS` (default `http://127.0.0.1:5176,http://localhost:5176`).
Compare the entire origin, never just its port: `http://evil.example:5176` is a
different site. The comparison is a string match, so a malformed header is a
refusal, not a parse error. Non-browser clients send no `Origin` and are unaffected.

**Consequence, stated plainly:** a browser on another machine that opens the dashboard
over the LAN can no longer place, cancel or close orders — its requests arrive through
the proxy with a LAN address in the chain. Writing from the host itself still works.
Making LAN writes work again needs the dashboard to hold a session of its own (a login
and an `httpOnly` cookie passed through the proxy), which is a separate change, not a
relaxed trust rule.

## Residual risk

Stated rather than hidden:

- **A compromised local process can still write.** It does not need a key, and it can
  claim any `X-Forwarded-For` it likes. Closing that needs the dashboard session
  described above or a socket-level credential — a separate change.
- **Writes from a LAN browser are refused.** That is the security fix working, not a
  bug: see the consequence above.
- **Reads are unauthenticated.** Anyone who can reach `:8000` can read orders,
  positions and candles. That is the next step, not a solved problem.
- **No inbound rate limiting.** `RateLimitMiddleware` only parses response
  headers; it throttles nothing. A client must limit itself.
- **No idempotency.** A retried `POST /orders` can duplicate an order — see #492.

## Related

- #426 — the unauthenticated mutation surface this closes for non-local clients.
- #491 — `/wallet/balances` returns unmarked mock data.
- #492 — idempotency key on `POST /orders`.

## Attribution

A guarded mutation records who performed it. After a successful order, cancel or
close, the route writes an `order_audit_log` row whose `metadata` carries
`{"actor": <name>, "credential": "key" | "loopback"}`. The table and its `metadata`
column already existed, so this needs no migration.

The write is deliberately **best effort**: the order has already executed by then, so
a failure to audit must not report the mutation as failed. A failed write raises a
logged error and the mutation stands — which is a weaker guarantee than an audited
transaction, and is stated here rather than implied.

It is also **bounded**. Every step runs under a timeout (`AUDIT_CONNECT_TIMEOUT_SECONDS`,
`AUDIT_WRITE_TIMEOUT_SECONDS`), and after a failure the audit path stays quiet for
`AUDIT_RETRY_AFTER_SECONDS` instead of making every following mutation pay for another
connection attempt. Both constants exist because their absence is not theoretical: a
database that accepted no connection left a CI job sitting for six hours, and the
suite hung with it.
