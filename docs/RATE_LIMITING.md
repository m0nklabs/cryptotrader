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

**Identity is the client address** — not the presented credential. A key prefix is
caller-controlled until someone validates it, so keying a bucket on it would hand a
client a fresh burst for every random `Authorization` value it invents. Counting per
credential belongs with an authentication path that can verify the key; until this
branch merges such a one, the address is the honest identity.

`X-Forwarded-For` is read **only when the request arrives from the local proxy**
(loopback socket), matching the trust rule the authentication path uses. Read
unconditionally it is just another caller-controlled header: a direct client could
rotate it per request and never be limited.

```
direct client   -> ip:<socket address>        X-Forwarded-For ignored
via local proxy -> ip:<first forwarded hop>   the proxy appended the real client
```

**State is bounded.** A bucket nobody has touched for `idle_seconds` (60) is dropped
and the map is capped at 10 000 identities, oldest first when over. A limiter that
keeps a bucket per identity forever is a memory leak with extra steps — rotating
addresses is cheap, and it must not cost the server memory.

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
- **The forwarded address is trusted only from the local proxy.** Since a direct
  client's header is ignored, it cannot shift its own bucket that way.
- **Consumers behind one address share a bucket.** Two agents on the same host are one
  identity until per-credential limits exist, which needs a validated credential.
- **A limit is not fairness.** Identities are separate, so one noisy address cannot
  exhaust another's allowance, and there is no queueing beyond that.

## Tests

`tests/test_api_ratelimit.py` covers the bucket arithmetic, the refusal shape, the
exempt paths, the per-key buckets and the disabled case. The rest of the suite runs
with throttling off (`tests/conftest.py`) so that a long run does not start refusing
its own requests mid-suite.
