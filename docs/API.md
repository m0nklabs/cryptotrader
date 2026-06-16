# API Documentation

## Endpoints

### GET /health

**Purpose:** Pipeline validation — returns a lightweight status response with zero database queries, used to verify the API is alive and ready to serve requests.

**Endpoint URL:** `GET /health` (alias: `GET /healthz`)

**Method:** GET

**Request:** None

**Response:** `200 OK`

```json
{
  "status": "ok",
  "uptime_seconds": 1234,
  "version": "1.0.0"
}
```

**Response Schema:**

| Field              | Type   | Description                                          |
|--------------------|--------|------------------------------------------------------|
| `status`           | string | Always `"ok"` when the API is healthy.               |
| `uptime_seconds`   | int    | Seconds since the API process started.               |
| `version`          | string | Current API version string (e.g., `"1.0.0"`).        |

**Notes:**
- Uses the `_app_start_time` global for uptime calculation.
- Uses `app.version` for the version string.
- Makes **zero database queries** — suitable for Kubernetes liveness probes and load balancer health checks.
- `/healthz` is a legacy alias that behaves identically to `/health`.
