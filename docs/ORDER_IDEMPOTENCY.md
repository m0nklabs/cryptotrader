# Idempotent order submission

A client that retries `POST /orders` after a timeout has no way to know whether its
first request landed. Without an idempotency key the only options are to risk a
duplicate order or to never retry — and for a study track a duplicated fill is not a
harmless extra row, it corrupts the measurement.

## The contract

Send an optional `client_order_id` in the request body:

```json
{"symbol": "BTCUSD", "side": "BUY", "qty": "1.0", "order_type": "market",
 "market_price": "50000", "client_order_id": "order-2026-12-15-0001"}
```

- **A repeat with the same id, from the same client and with the same request** returns
  `200` and **the original order** — not a `409`, not a second order. The retry is a
  no-op.
- **The same id with a different request** (symbol, side, quantity, type or price)
  returns `409` with `{"error": "idempotency_conflict"}`, instead of silently returning
  the first order for a different intent.
- **The same id while the first request is still in flight** returns `409` with
  `{"error": "idempotency_in_progress", "retryable": true}`. The id is claimed before
  anything executes, so two concurrent requests cannot both place an order; the loser
  retries and then sees either the original order or the conflict. A failed attempt
  releases the claim, so a rejected order does not block its id forever.
- **The scope is the client**: two credentials may use the same id without colliding.
  A loopback caller without a key is its own client.
- **Without a `client_order_id` nothing changes** — behaviour is exactly as before.

An id is 1–128 characters. A replayed request records no new audit row and runs no
safety gate, because no order is placed: the original order's audit row already exists.

## Where it lives, and what it does not cover

The registry is process-local (`api/idempotency.py`), for the same reason the paper
executor is: the executor keeps its orders in memory, so an order it no longer holds
cannot be replayed anyway. A restart clears both.

That is the deliberate bound, not an oversight. Making idempotency survive a restart
means making the *orders* survive one first — after a restart there is no original order
to return. A database-backed registry would need the order state to be durable too, and
that is a larger change than this contract.
