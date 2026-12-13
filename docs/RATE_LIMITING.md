# Inbound rate limiting

`api/ratelimit.py` puts a ceiling on how fast a client may call this API. It is a
separate concern from `core/ratelimit`, which observes the rate-limit headers
exchanges send on *their* responses; that module reports, this one refuses.

## Why it exists

Before it, nothing limited inbound requests. The API binds `0.0.0.0:8000`, reads are
unauthenticated, and a valid write key had no ceiling either — so one looping retry
could fill `paper_orders` and the audit trail without ever being told to stop.

## Policy

A token bucket per identity, with separate buckets for reads and writes:

| Setting | Default | Meaning |
|---|---|---|
| `CRYPTOTRADER_RATE_LIMIT` | `on` | `off`/`0`/`false`/`no` disables throttling entirely |
| `CRYPTOTRADER_RATE_LIMIT_READ_PER_MIN` | `600` | sustained read rate |
| `CRYPTOTRADER_RATE_LIMIT_READ_BURST` | `120` | read burst allowance |
| `CRYPTOTRADER_RATE_LIMIT_WRITE_PER_MIN` | `60` | sustained write rate |
| `CRYPTOTRADER_RATE_LIMIT_WRITE_BURST` | `10` | write burst allowance |

Reads are `GET`/`HEAD`/`OPTIONS`; writes are `POST`/`PUT`/`PATCH`/`DELETE`. Writes get
the tighter bucket because a looping write is the case that persists rows.

**Identity** is the presented credential's public prefix (`key:abcd1234`) when a key
is sent, and the client address otherwise. Two consumers with different keys never
share a bucket. The prefix is the identifying half of a key by design, so no secret
is retained.

**Never throttled:** `/health`, `/healthz`, `/ws`, `/docs`, `/redoc`, `/openapi.json`.
A liveness probe that receives a 429 reports the wrong thing.

## Refusal

```json
{"error": "rate_limited", "message": "Too many requests. Retry in 12s, ...", "retryable": true}
```

with `429` and a `Retry-After` header in whole seconds. The shape matches the
authentication refusals, so a consumer can handle both the same way.

## Limitations, stated rather than implied

- **In-process and in-memory.** A restart forgets every bucket, and a second worker
  process would keep its own set — the limits would multiply by the worker count. The
  current deployment runs one API process; changing that requires moving the buckets
  into shared storage first.
- **The forwarded address is trusted when present.** Behind the dashboard's Vite proxy
  that is the real client, because the proxy appends it. A client talking to the API
  directly can claim any `X-Forwarded-For` it likes and shift its own bucket; the
  write path is still gated by authentication.
- **A limit is not fairness.** One noisy consumer cannot starve another only because
  identities are separate, and there is no queueing or prioritisation beyond that.

## Tests

`tests/test_api_ratelimit.py` covers the bucket arithmetic, the refusal shape, the
exempt paths, the per-key buckets and the disabled case. The rest of the suite runs
with throttling off (`tests/conftest.py`) so that a long run does not start refusing
its own requests mid-suite.
