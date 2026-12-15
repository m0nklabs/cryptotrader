"""FastAPI application for candles, health, and paper trading endpoints.

This module provides a minimal HTTP API service for:
- GET /health - Database connectivity and schema check
- GET /candles/latest - Latest candles with query parameters
- GET /ingestion/status - Ingestion freshness for UI/ops tools
- POST /orders - Place paper order
- GET /orders - List open orders
- DELETE /orders/{order_id} - Cancel order
- GET /positions - List open positions
- GET /market-cap - Current market cap rankings from CoinGecko

Requirements:
- DATABASE_URL must be set in environment
- Mutating endpoints require an API key with the paper:write scope unless the
  request arrives from this host (the dashboard talks to the API over the Vite
  proxy on 127.0.0.1 and holds no credential of its own). See api/auth.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Path
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field


from api.auth import SCOPE_PAPER_WRITE, Actor, require_scope
from api import idempotency, order_audit
from api.candle_stream import get_candle_stream_service
from api.ratelimit import InboundRateLimitMiddleware
from core.execution.paper import PaperExecutor, PaperOrder, PaperPosition
from core.execution.execution_orchestrator import ExecutionOrchestrator
from core.fees.model import FeeModel
from core.market_cap.coingecko import CoinGeckoClient
from core.storage.postgres.config import PostgresConfig
from core.storage.postgres.stores import PostgresStores
from core.types import FeeBreakdown, OrderIntent
from core.automation.rules import AutomationConfig, TradeHistory
from core.automation.safety import (
    CooldownCheck,
    SafetyResult,
    SignalDeduplication,
)

# Import new route modules with aliases to avoid conflicts
from api.routes import (
    health as health_routes,
    ratelimit,
    notifications,
    export as export_routes,
    ws as ws_routes,
    arbitrage as arbitrage_routes,
    dossier as dossier_routes,
    ai as ai_routes,
    portfolio,
    watchlist,
    trade_history,
    alerts as alerts_routes,
    backtest as backtest_routes,
    execution as execution_routes,
    smoke as smoke_routes,
    forecast as forecast_routes,
    wallet as wallet_routes,
)

# Import middleware for rate limit tracking
from core.ratelimit import RateLimitMiddleware

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await ai_routes.bootstrap_ai()
    except Exception:
        logger.exception("AI bootstrap failed")

    # Surface any mutation that was accepted whose outcome was never recorded.
    try:
        await order_audit.replay_pending()
    except Exception:
        logger.exception("audit replay failed")

    # ... and keep looking: a crash-and-restart inside the grace window would otherwise
    # never be reported for the lifetime of this process.
    replay_task = asyncio.create_task(order_audit.replay_loop())

    # Optional TimesFM preload (fail-open): warm the forecasting model in a
    # daemon thread so the first /forecast call does not pay the load cost.
    # Disable with TIMESFM_PRELOAD=0 (e.g. in tests or minimal deployments).
    if os.environ.get("TIMESFM_PRELOAD", "1") != "0":

        def _preload_timesfm() -> None:
            try:
                forecast_routes._get_service().load()
                logger.info("TimesFM model preloaded")
            except Exception:
                logger.warning(
                    "TimesFM preload failed; /forecast endpoints will load lazily",
                    exc_info=True,
                )

        threading.Thread(target=_preload_timesfm, name="timesfm-preload", daemon=True).start()

    try:
        yield
    finally:
        replay_task.cancel()
        try:
            await replay_task
        except (asyncio.CancelledError, Exception):
            pass
        try:
            await order_audit.close_pool()
        except Exception:
            logger.exception("audit pool shutdown failed")
        shutdown = getattr(ai_routes, "shutdown_ai", None)
        if shutdown is None:
            return
        try:
            await shutdown()
        except Exception:
            logger.exception("AI shutdown failed")


app = FastAPI(
    title="CryptoTrader API",
    description="API for candles, health checks, ingestion status, and paper trading",
    version="1.2.0",
    lifespan=lifespan,
)


# Add middleware for rate limit tracking
app.add_middleware(RateLimitMiddleware)
# Inbound throttling: core.ratelimit observes exchange headers, this one enforces a ceiling.
app.add_middleware(InboundRateLimitMiddleware)

# Global store instance (initialized on startup)
_stores: PostgresStores | None = None

# Global paper executor instance (in-memory, no DB persistence)
_paper_executor: PaperExecutor | None = None

# Shared automation config and trade history for cooldown/dedup
_automation_config: AutomationConfig | None = None
_trade_history: TradeHistory | None = None

# Cooldown dedup state (shared between API and orchestrator)
_cooldown_check: CooldownCheck | None = None
_signal_dedup: SignalDeduplication | None = None

# Global CoinGecko client (singleton)
_coingecko_client: CoinGeckoClient | None = None

# Global market cap cache
_market_cap_cache: dict[str, int] = {}
_market_cap_cache_time: float = 0
_market_cap_cache_source: str = "fallback"  # Track actual source of cached data
_market_cap_cache_lock = threading.Lock()
MARKET_CAP_CACHE_TTL = 600  # 10 minutes in seconds

# Signal analysis cache (for LLM + historical analysis)
_signal_analysis_cache: dict[str, dict[str, Any]] = {}
_signal_analysis_cache_lock = threading.Lock()
ANALYSIS_CACHE_TTL = 300  # 5 minutes

# Global correlation cache
# Key format: "symbols:exchange:timeframe:lookback" -> (result, timestamp)
_correlation_cache: dict[str, tuple[dict[str, Any], float]] = {}
_correlation_cache_lock = threading.Lock()
CORRELATION_CACHE_TTL = 300  # 5 minutes in seconds (correlations change slowly)
MAX_CACHE_SIZE = 100  # Maximum number of cached correlation results
CACHE_EVICTION_SIZE = 50  # Number of entries to keep after eviction

# Shared thread pool for blocking operations (e.g., sync correlation calculation)
_executor = ThreadPoolExecutor(max_workers=4)

# Track application start time for uptime calculation
_app_start_time: float = time.time()

# Static fallback market cap rankings
FALLBACK_MARKET_CAP_RANK: dict[str, int] = {
    "BTC": 1,
    "ETH": 2,
    "XRP": 3,
    "SOL": 4,
    "ADA": 5,
    "DOGE": 6,
    "LTC": 7,
    "AVAX": 8,
    "LINK": 9,
    "DOT": 10,
}


def _get_coingecko_client() -> CoinGeckoClient:
    """Get or initialize the CoinGecko client singleton."""
    global _coingecko_client
    if _coingecko_client is None:
        _coingecko_client = CoinGeckoClient(timeout=10)
    return _coingecko_client


_paper_executor: PaperExecutor | None = None
_orchestrator: ExecutionOrchestrator | None = None


def _get_orchestrator() -> ExecutionOrchestrator:
    """Get or initialize the shared ExecutionOrchestrator singleton.

    The orchestrator is the single mandatory order/decision gateway for all
    order-mutating API endpoints. Sharing one orchestrator instance across
    api/main.py and api/routes/execution.py ensures both surfaces see the
    same gate decisions, audit log, and paper executor state.
    """
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = ExecutionOrchestrator()
    return _orchestrator


def _get_paper_executor() -> PaperExecutor:
    """Get or initialize the paper trading executor.

    The returned PaperExecutor is the same instance owned by the shared
    ExecutionOrchestrator singleton. Any direct call site of this helper
    that mutates order state is a divergence from the gateway and must be
    routed through _get_orchestrator().evaluate_and_execute(...) instead.
    """
    if _paper_executor is None:
        # Initializing the orchestrator first guarantees a single source of
        # truth; the legacy helper merely exposes that shared instance.
        orch = _get_orchestrator()
        globals()["_paper_executor"] = orch.paper_executor
    assert _paper_executor is not None
    return _paper_executor


def _get_automation_config() -> AutomationConfig:
    """Get or initialize the shared automation config."""
    global _automation_config
    if _automation_config is None:
        _automation_config = AutomationConfig()
    return _automation_config


def _get_trade_history() -> TradeHistory:
    """Get or initialize the shared trade history."""
    global _trade_history
    if _trade_history is None:
        _trade_history = TradeHistory()
    return _trade_history


def _get_cooldown_check() -> CooldownCheck:
    """Get or initialize the shared cooldown check."""
    global _cooldown_check
    if _cooldown_check is None:
        _cooldown_check = CooldownCheck(
            config=_get_automation_config(),
            trade_history=_get_trade_history(),
        )
    return _cooldown_check


def _get_signal_dedup() -> SignalDeduplication:
    """Get or initialize the shared signal deduplication."""
    global _signal_dedup
    if _signal_dedup is None:
        _signal_dedup = SignalDeduplication(
            config=_get_automation_config(),
            trade_history=_get_trade_history(),
        )
    return _signal_dedup


def _run_cooldown_and_dedup(symbol: str, side: Literal["BUY", "SELL"]) -> SafetyResult | None:
    """Run cooldown and signal dedup checks for an order.

    Returns:
        SafetyResult with ok=False if order should be rejected,
        or None if no cooldown/dedup is configured (skip the check).
    """
    # Build a minimal OrderIntent for the checks
    intent = OrderIntent(
        exchange="paper",
        symbol=symbol,
        side=side,
        amount=Decimal("1"),  # Notional amount doesn't matter for cooldown/dedup
    )

    # Run cooldown check
    cooldown = _get_cooldown_check()
    cooldown_result = cooldown.check(intent=intent)

    # Run signal deduplication
    dedup = _get_signal_dedup()
    dedup_result = dedup.check(intent=intent)

    # If cooldown is active but dedup allows this signal (different side),
    # allow the order. Only reject if both checks fail.
    if not cooldown_result.ok and not dedup_result.ok:
        return cooldown_result
    if not cooldown_result.ok:
        # Cooldown active but dedup says OK (different side) — allow
        return None
    if not dedup_result.ok:
        return dedup_result

    return None


_stores: PostgresStores | None = None


def _get_stores() -> PostgresStores:
    """Get or initialize the database stores."""
    global _stores
    if _stores is None:
        database_url = os.environ.get("DATABASE_URL")
        if not database_url:
            raise RuntimeError("DATABASE_URL environment variable is required")
        _stores = PostgresStores(config=PostgresConfig(database_url=database_url))
    return _stores


def _analysis_cache_key(*, exchange: str, symbol: str, timeframe: str) -> str:
    return f"{exchange.lower()}:{symbol.upper()}:{timeframe}"


def _get_cached_analysis(key: str) -> dict[str, Any] | None:
    now = time.time()
    with _signal_analysis_cache_lock:
        entry = _signal_analysis_cache.get(key)
        if not entry:
            return None
        if now - entry.get("timestamp", 0) > ANALYSIS_CACHE_TTL:
            _signal_analysis_cache.pop(key, None)
            return None
        return entry


def _set_cached_analysis(key: str, payload: dict[str, Any]) -> None:
    with _signal_analysis_cache_lock:
        _signal_analysis_cache[key] = payload


def _as_utc(dt: datetime) -> datetime:
    """Convert datetime to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class FeesEstimateRequest(BaseModel):
    taker: bool = True
    gross_notional: Decimal = Field(..., gt=0)

    currency: str = Field("USD", min_length=1)
    maker_fee_rate: Decimal = Field(Decimal("0"), ge=0)
    taker_fee_rate: Decimal = Field(Decimal("0"), ge=0)
    assumed_spread_bps: int = Field(0, ge=0)
    assumed_slippage_bps: int = Field(0, ge=0)


class FeesEstimateResponse(BaseModel):
    fee_total: Decimal
    spread_cost: Decimal
    slippage_cost: Decimal
    minimum_edge_rate: Decimal
    minimum_edge_bps: Decimal


@app.get("/health")
@app.get("/healthz")
async def health() -> dict[str, Any]:
    """Health check endpoint.

    Returns:
        JSON with database connectivity status and schema information.

    Raises:
        HTTPException: If database connection fails.
    """
    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        # Check database connectivity and candles table
        with engine.begin() as conn:
            # Verify candles table exists
            result = conn.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM information_schema.tables
                    WHERE table_name = 'candles'
                    """
                )
            ).scalar()

            candles_table_exists = result > 0

            # Get total candle count if table exists
            total_candles = 0
            if candles_table_exists:
                total_candles = conn.execute(text("SELECT COUNT(*) FROM candles")).scalar() or 0

        return {
            "status": "ok",
            "database": {
                "connected": True,
                "candles_table_exists": candles_table_exists,
                "total_candles": total_candles,
            },
        }

    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "error",
                "database": {
                    "connected": False,
                    "error": str(e),
                },
            },
        ) from e


@app.get("/ingestion/status")
async def get_ingestion_status(
    exchange: str = Query("bitfinex", description="Exchange name"),
    symbol: str = Query(..., description="Trading symbol (e.g., BTCUSD)"),
    timeframe: str = Query(..., description="Timeframe (e.g., 1m, 1h)"),
) -> dict[str, Any]:
    """Get ingestion status for a specific exchange/symbol/timeframe.

    Returns:
        - latest_candle_open_time: Unix timestamp in milliseconds of the latest candle
        - candles_count: Total number of candles in the database
        - schema_ok: Boolean indicating if the candles table exists
        - db_ok: Boolean indicating if database connection is working
    """
    # Check DB connectivity and schema
    db_ok = False
    schema_ok = False
    latest_candle_open_time: int | None = None
    candles_count: int | None = None

    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        # Test DB connection and check if candles table exists
        with engine.begin() as conn:
            # Check if candles table exists
            schema_check = text(
                """
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_schema = 'public'
                    AND table_name = 'candles'
                )
                """
            )
            schema_result = conn.execute(schema_check).scalar()
            schema_ok = bool(schema_result)

            if schema_ok:
                # Get latest candle and count
                stats_query = text(
                    """
                    SELECT
                        MAX(open_time) as latest_open_time,
                        COUNT(*) as total_count
                    FROM candles
                    WHERE exchange = :exchange
                      AND symbol = :symbol
                      AND timeframe = :timeframe
                    """
                )
                result = conn.execute(
                    stats_query,
                    {"exchange": exchange, "symbol": symbol, "timeframe": timeframe},
                ).fetchone()

                if result:
                    latest_open_time, total_count = result
                    candles_count = int(total_count) if total_count is not None else 0

                    if latest_open_time is not None:
                        dt = _as_utc(latest_open_time)
                        latest_candle_open_time = int(dt.timestamp() * 1000)

        db_ok = True

    except Exception as exc:
        # Return error response with db_ok=False
        return JSONResponse(
            status_code=200,  # Still return 200 with error flags
            content={
                "latest_candle_open_time": None,
                "candles_count": None,
                "schema_ok": False,
                "db_ok": False,
                "error": type(exc).__name__,
            },
        )

    return {
        "latest_candle_open_time": latest_candle_open_time,
        "candles_count": candles_count,
        "schema_ok": schema_ok,
        "db_ok": db_ok,
    }


@app.get("/gaps/summary")
@app.get("/api/gaps/summary")
async def get_gap_summary() -> dict[str, Any]:
    """Get candle gap summary stats.

    Returns:
        - open_gaps: Total unrepaired gaps
        - repaired_24h: Gaps repaired in the last 24 hours
        - oldest_open_gap: Oldest unrepaired gap timestamp (ms since epoch) or null
    """
    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        stmt = text(
            """
            SELECT
                COUNT(*) FILTER (WHERE repaired_at IS NULL) AS open_gaps,
                COUNT(*) FILTER (WHERE repaired_at > NOW() - INTERVAL '24 hours') AS repaired_24h,
                MIN(expected_open_time) FILTER (WHERE repaired_at IS NULL) AS oldest_open_gap
            FROM candle_gaps
            """
        )

        with engine.begin() as conn:
            row = conn.execute(stmt).fetchone()

        if not row:
            return {"open_gaps": 0, "repaired_24h": 0, "oldest_open_gap": None}

        open_gaps, repaired_24h, oldest_open_gap = row
        oldest_ms = None
        if oldest_open_gap is not None:
            oldest_ms = int(_as_utc(oldest_open_gap).timestamp() * 1000)

        return {
            "open_gaps": int(open_gaps or 0),
            "repaired_24h": int(repaired_24h or 0),
            "oldest_open_gap": oldest_ms,
        }

    except Exception as exc:
        logger.error(f"Gap summary failed: {exc}")
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/system/status")
async def get_system_status() -> dict[str, Any]:
    """Get comprehensive system health status.

    Returns:
        JSON with health status for backend and database, plus a timestamp.

    Example response (JSON representation):
        {
            "backend": {
                "status": "ok",
                "uptime_seconds": 12345
            },
            "database": {
                "status": "ok",
                "connected": true,
                "latency_ms": 2.34
            },
            "timestamp": 1234567890000
        }

    Notes:
        - timestamp is in milliseconds since epoch (for JavaScript compatibility)
        - uptime_seconds is in seconds since application start
        - latency_ms is in milliseconds, rounded to 2 decimal places
        - Returns 200 status even on database errors (errors embedded in response)
    """
    status_response: dict[str, Any] = {
        "backend": {"status": "ok", "uptime_seconds": int(time.time() - _app_start_time)},
        "database": {"status": "error", "connected": False, "latency_ms": None},
        "timestamp": int(time.time() * 1000),
    }

    # Check database connectivity and measure latency
    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        # Measure query latency
        start_time = time.perf_counter()
        with engine.begin() as conn:
            # Simple query to check connectivity
            conn.execute(text("SELECT 1")).scalar()
        latency_ms = (time.perf_counter() - start_time) * 1000

        status_response["database"] = {
            "status": "ok",
            "connected": True,
            "latency_ms": round(latency_ms, 2),
        }

    except Exception as e:
        logger.error(f"Database health check failed: {e}")
        status_response["database"] = {
            "status": "error",
            "connected": False,
            "latency_ms": None,
            "error": str(e),
        }

    return status_response


@app.post("/fees/estimate", response_model=FeesEstimateResponse)
async def estimate_fees(payload: FeesEstimateRequest) -> FeesEstimateResponse:
    """Estimate trading costs for a gross notional amount.

    This is a read-only helper endpoint intended for local tools and UI.
    """
    model = FeeModel(
        FeeBreakdown(
            currency=payload.currency,
            maker_fee_rate=payload.maker_fee_rate,
            taker_fee_rate=payload.taker_fee_rate,
            assumed_spread_bps=payload.assumed_spread_bps,
            assumed_slippage_bps=payload.assumed_slippage_bps,
        )
    )

    try:
        estimate = model.estimate_cost(gross_notional=payload.gross_notional, taker=payload.taker)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return FeesEstimateResponse(
        fee_total=estimate.estimated_fees,
        spread_cost=estimate.estimated_spread_cost,
        slippage_cost=estimate.estimated_slippage_cost,
        minimum_edge_rate=estimate.minimum_edge_rate,
        minimum_edge_bps=estimate.minimum_edge_bps,
    )


@app.get("/candles/latest")
async def get_latest_candles(
    exchange: str = Query(default="bitfinex", description="Exchange name"),
    symbol: str = Query(..., description="Trading symbol (e.g., BTCUSD)"),
    timeframe: str = Query(..., description="Timeframe (e.g., 1m, 5m, 1h)"),
    limit: int = Query(default=100, ge=1, le=5000, description="Number of candles to return"),
) -> dict[str, Any]:
    """Get latest candles for a specific exchange, symbol, and timeframe.

    Args:
        exchange: Exchange name (default: bitfinex)
        symbol: Trading symbol (e.g., BTCUSD)
        timeframe: Candle timeframe (e.g., 1m, 5m, 1h)
        limit: Maximum number of candles to return (1-5000)

    Returns:
        JSON with candles data and metadata.

    Raises:
        HTTPException: If database query fails or no data found.
    """
    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        # Query latest candles
        stmt = text(
            """
            SELECT open_time, open, high, low, close, volume
            FROM candles
            WHERE exchange = :exchange
              AND symbol = :symbol
              AND timeframe = :timeframe
            ORDER BY open_time DESC
            LIMIT :limit
            """
        )

        with engine.begin() as conn:
            rows = conn.execute(
                stmt,
                {
                    "exchange": exchange,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "limit": limit,
                },
            ).fetchall()

        if not rows:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "no_data",
                    "message": f"No candles found for {exchange}:{symbol}:{timeframe}",
                },
            )

        # Convert to ascending time order for charting
        rows = list(reversed(rows))

        candles = []
        for open_time, open_, high, low, close, volume in rows:
            dt = _as_utc(open_time)
            candles.append(
                {
                    "open_time": dt.isoformat(),
                    "open_time_ms": int(dt.timestamp() * 1000),
                    "open": float(open_),
                    "high": float(high),
                    "low": float(low),
                    "close": float(close),
                    "volume": float(volume),
                }
            )

        # Get the latest candle timestamp for metadata
        latest_candle = candles[-1] if candles else None
        latest_open_time = latest_candle["open_time"] if latest_candle else None
        latest_open_time_ms = latest_candle["open_time_ms"] if latest_candle else None

        return {
            "exchange": exchange,
            "symbol": symbol,
            "timeframe": timeframe,
            "count": len(candles),
            "latest_open_time": latest_open_time,
            "latest_open_time_ms": latest_open_time_ms,
            "candles": candles,
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={
                "error": "database_error",
                "message": str(e),
            },
        ) from e


# Alias for /candles/latest - frontend uses /candles
@app.get("/candles")
async def get_candles(
    exchange: str = Query(default="bitfinex", description="Exchange name"),
    symbol: str = Query(..., description="Trading symbol (e.g., BTCUSD)"),
    timeframe: str = Query(..., description="Timeframe (e.g., 1m, 5m, 1h)"),
    limit: int = Query(default=100, ge=1, le=5000, description="Number of candles to return"),
) -> dict[str, Any]:
    """Alias for /candles/latest endpoint."""
    return await get_latest_candles(exchange=exchange, symbol=symbol, timeframe=timeframe, limit=limit)


@app.get("/candles/available")
async def get_available_pairs(
    exchange: str = Query(default="bitfinex", description="Exchange name"),
) -> dict[str, Any]:
    """Get available symbol/timeframe pairs in the database.

    Args:
        exchange: Exchange name (default: bitfinex)

    Returns:
        JSON with list of available symbol/timeframe pairs.
    """
    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        stmt = text(
            """
            SELECT DISTINCT symbol, timeframe
            FROM candles
            WHERE exchange = :exchange
            ORDER BY symbol, timeframe
            """
        )

        with engine.connect() as conn:
            result = conn.execute(stmt, {"exchange": exchange})
            pairs = [{"symbol": row[0], "timeframe": row[1]} for row in result]

        return {
            "exchange": exchange,
            "pairs": pairs,
            "count": len(pairs),
        }

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={
                "error": "db_error",
                "detail": str(e),
            },
        ) from e


@app.get("/candles/stream")
async def stream_candles(
    symbol: str = Query(..., description="Trading symbol (e.g., BTCUSD)"),
    timeframe: str = Query(..., description="Timeframe (e.g., 1m, 5m, 1h)"),
) -> StreamingResponse:
    """Stream real-time candle updates via Server-Sent Events (SSE).

    Args:
        symbol: Trading symbol (e.g., BTCUSD)
        timeframe: Candle timeframe (e.g., 1m, 5m, 1h)

    Returns:
        SSE stream with real-time candle updates.

    Example:
        Connect using EventSource in JavaScript:
        ```
        const es = new EventSource('/candles/stream?symbol=BTCUSD&timeframe=1m');
        es.onmessage = (event) => {
            const data = JSON.parse(event.data);
            console.log('New candle:', data);
        };
        ```
    """
    service = get_candle_stream_service()

    async def event_generator():
        """Generate SSE events."""
        try:
            async for candle_data in service.subscribe(symbol, timeframe):
                # Format as SSE event
                yield f"data: {json.dumps(candle_data)}\n\n"
        except Exception:
            # Log full exception details server-side, including stack trace
            logger.exception(f"Error in SSE stream for {symbol}:{timeframe}")
            # Send generic error event to avoid exposing internal details
            yield f"data: {json.dumps({'type': 'error', 'message': 'Internal stream error'})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )


@app.get("/candles/stream/status")
async def get_stream_status() -> dict[str, Any]:
    """Get status of active candle streams.

    Returns:
        JSON with stream connection information.
    """
    service = get_candle_stream_service()
    return service.get_connection_status()


# =============================================================================
# Paper Trading Endpoints
# =============================================================================


class OrderRequest(BaseModel):
    """Request body for placing a paper order."""

    symbol: str = Field(..., min_length=1, description="Trading pair symbol (e.g., BTCUSD)")
    side: Literal["BUY", "SELL"] = Field(..., description="Order side")
    order_type: Literal["market", "limit"] = Field("market", description="Order type")
    qty: Decimal = Field(..., gt=0, description="Order quantity")
    limit_price: Optional[Decimal] = Field(None, gt=0, description="Limit price (required for limit orders)")
    market_price: Optional[Decimal] = Field(None, gt=0, description="Current market price (required for market orders)")
    client_order_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=128,
        description=(
            "Caller-supplied idempotency key. A repeat with the same id from the same "
            "client returns the original order instead of placing a second one."
        ),
    )


class PositionResponse(BaseModel):
    """Response for position queries."""

    symbol: str
    qty: str
    side: str
    avg_entry: str
    unrealized_pnl: str
    realized_pnl: str


# Every status the paper executor can report. Declared once so the list filter
# and the response contract cannot drift apart.
PaperOrderStatus = Literal["PENDING", "FILLED", "CANCELLED", "PARTIAL", "MISSED"]

# Provenance marker carried by every row of the paper order contract.
PAPER_ORDER_MODE = "paper"


def _paper_order_fill_progress(order: PaperOrder) -> tuple[Decimal, Decimal, Decimal]:
    """Return the (requested, filled, remaining) quantities of a paper order.

    ``PaperOrder.fill_qty`` is pre-populated with the requested quantity by the
    executor for orders that never traded (a resting limit order keeps
    ``fill_qty == qty`` until its price crosses), so the filled quantity may
    only be taken from the order once it actually reached a fill state.
    Reporting the raw field would claim a resting limit order was fully filled.
    """
    requested = order.qty
    filled = Decimal("0")
    if order.status in ("FILLED", "PARTIAL") and order.fill_qty is not None:
        filled = order.fill_qty
    filled = max(Decimal("0"), min(filled, requested))
    return requested, filled, max(Decimal("0"), requested - filled)


_close_locks: dict[str, Any] = {}
_close_locks_guard = threading.Lock()


def _position_close_lock(symbol: str) -> Any:
    """One lock per symbol, so two closes cannot read the same quantity and both act.

    Without it, both requests see the open position, both compute the same closing
    quantity, and the second one flips the position instead of flattening it.
    """
    with _close_locks_guard:
        lock = _close_locks.get(symbol)
        if lock is None:
            lock = asyncio.Lock()
            _close_locks[symbol] = lock
        return lock


async def _begin_audit(
    actor: Actor,
    *,
    event_type: str,
    symbol: str,
    side: str,
    order_type: str,
    quantity: Any = None,
    limit_price: Any = None,
    order_id: str | None = None,
) -> int:
    """Open the write-ahead record for a mutation, or refuse the mutation.

    A mutation that cannot be recorded must not happen: that is the whole point of a
    write-ahead trail, and the alternative -- executing first and hoping the log
    write lands -- is what made the previous version's guarantee hollow.
    """
    try:
        return await order_audit.begin(
            actor,
            event_type=event_type,
            symbol=symbol,
            side=side,
            order_type=order_type,
            quantity=quantity,
            limit_price=limit_price,
            order_id=order_id,
        )
    except order_audit.AuditUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "audit_unavailable",
                "message": str(exc),
                "retryable": True,
            },
        ) from exc


def _order_to_response(order: PaperOrder) -> dict[str, Any]:
    """Convert a PaperOrder into the paper order contract.

    The row is self-describing: provenance (``mode``), requested/filled/
    remaining quantities, fill ratio, average fill price, fees, slippage and
    the lifecycle timestamps. Decimal amounts are string-encoded so the wire
    format never rounds a quantity or a price.

    Args:
        order: The paper order to serialize.

    Returns:
        A JSON-ready dict describing the order.
    """
    requested_qty, filled_qty, remaining_qty = _paper_order_fill_progress(order)
    fill_ratio = Decimal("0")
    if requested_qty > 0:
        fill_ratio = (filled_qty / requested_qty).quantize(Decimal("0.0001"))
    return {
        "order_id": order.order_id,
        # Echoed so a client can correlate its retry with the order it created.
        "client_order_id": order.client_order_id,
        "mode": PAPER_ORDER_MODE,
        "symbol": order.symbol,
        "side": order.side,
        "order_type": order.order_type,
        "status": order.status,
        "requested_qty": str(requested_qty),
        "filled_qty": str(filled_qty),
        "remaining_qty": str(remaining_qty),
        "fill_ratio": str(fill_ratio),
        # An average fill price only exists once at least part of the order
        # traded; the market executor derives a price before simulating the
        # fill, so a MISSED order would otherwise advertise a phantom price.
        "avg_fill_price": str(order.fill_price) if order.fill_price is not None and filled_qty > 0 else None,
        "limit_price": str(order.limit_price) if order.limit_price is not None else None,
        "fees": str(order.fees),
        "slippage_bps": str(order.slippage_bps) if order.slippage_bps is not None else None,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "filled_at": order.filled_at.isoformat() if order.filled_at else None,
    }


def _position_to_response(position: PaperPosition, current_price: Decimal) -> dict[str, Any]:
    """Convert PaperPosition to API response dict."""
    executor = _get_paper_executor()
    unrealized = executor.get_unrealized_pnl(position.symbol, current_price)
    side = "LONG" if position.qty > 0 else "SHORT"
    return {
        "symbol": position.symbol,
        "qty": str(abs(position.qty)),
        "side": side,
        "avg_entry": str(position.avg_entry),
        "unrealized_pnl": str(unrealized),
        "realized_pnl": str(position.realized_pnl),
    }


@app.post("/orders")
async def place_order(
    request: OrderRequest,
    actor: Actor = Depends(require_scope(SCOPE_PAPER_WRITE)),
) -> dict[str, Any]:
    """Place a paper trading order.

    Routes market orders through the shared ExecutionOrchestrator so they
    pass through veto, budget, exposure, position-size, and risk-limit gates
    before reaching the paper executor. The orchestrator's paper_executor
    instance is the single source of truth used by every order-related
    surface (manual, AI, automation, paper).

    Runs cooldown and signal deduplication checks before executing to keep
    the test-history/automation side-charges behaviour consistent with the
    legacy contract. Duplicate signals during cooldown are rejected to
    prevent overtrading.

    Args:
        request: Order details including symbol, side, type, qty, and price.

    Returns:
        The created order details.

    Raises:
        HTTPException: If order validation or safety checks fail.
    """
    # A retry with the same client_order_id is a no-op that returns the original order.
    # This runs before cooldown, audit and execution so a replay changes nothing.
    idempotency_key: tuple[str, str] | None = None
    request_fingerprint = ""
    reservation: object | None = None
    if request.client_order_id:
        client_id = actor.name if actor.credential == "key" else "loopback"
        idempotency_key = (client_id, request.client_order_id)
        request_fingerprint = idempotency.fingerprint(
            request.symbol,
            request.side,
            request.qty,
            request.order_type,
            request.limit_price,
            request.market_price,
        )
        # Claim the id atomically: two concurrent requests with the same key must not
        # both find nothing and both place an order.
        outcome, detail = idempotency.reserve(*idempotency_key, request_fingerprint)
        if outcome == "conflict":
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "idempotency_conflict",
                    "message": (
                        f"client_order_id {request.client_order_id!r} was already used "
                        "with a different order; use a new id for a different order."
                    ),
                },
            )
        if outcome == "busy":
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "idempotency_in_progress",
                    "message": (
                        f"a request with client_order_id {request.client_order_id!r} is "
                        "already being processed; retry shortly to read its outcome."
                    ),
                    "retryable": True,
                },
            )
        if outcome == "replay":
            existing = _get_paper_executor().get_order(int(detail))
            if existing is not None:
                return {"success": True, "order": _order_to_response(existing)}
            # The recorded order is gone (the executor no longer holds it), so the id is
            # free again: claim it and place the order the caller is asking for.
            idempotency.forget(*idempotency_key)
            outcome, detail = idempotency.reserve(*idempotency_key, request_fingerprint)
        reservation = detail if outcome == "proceed" else None

    # Run cooldown and signal dedup checks before gating — preserves the
    # historical "trade_history gets a record even on rejected orders"
    # behaviour relied on by the trade-history tests.
    # Everything after the claim runs inside this try: a safety veto or an audit failure
    # must release the reservation, or that id would answer idempotency_in_progress
    # forever.
    log_id: int | None = None
    try:
        safety = _run_cooldown_and_dedup(request.symbol, request.side)
        if safety is not None and not safety.ok:
            trade_history = _get_trade_history()
            trade_history.add_trade(request.symbol, datetime.now(timezone.utc))
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "safety_check_failed",
                    "message": safety.reason,
                },
            )

        log_id = await _begin_audit(
            actor,
            event_type="CREATED",
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            quantity=request.qty,
            limit_price=request.limit_price,
        )

        executor = _get_paper_executor()  # orchestrator's paper_executor
        orch = _get_orchestrator()

        if request.order_type == "market":
            if request.market_price is None:
                raise HTTPException(
                    status_code=400,
                    detail={"error": "validation_error", "message": "market_price required for market orders"},
                )

            # Route market orders through the orchestrator's gated gateway.
            # execute_with_explicit_qty runs veto/budget/exposure/risk-limit
            # checks while honoring the caller's literal qty, so the legacy
            # /orders contract (no Kelly resizing) is preserved.
            decision = orch.execute_with_explicit_qty(
                symbol=request.symbol,
                side=request.side,
                qty=request.qty,
                market_price=request.market_price,
            )

            if decision.action != "EXECUTED" or decision.paper_order is None:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "orchestrator_rejected",
                        "message": decision.reason,
                        "gate_results": [
                            {"gate": gr.gate, "passed": gr.passed, "reason": gr.reason} for gr in decision.gate_results
                        ],
                    },
                )
            order = decision.paper_order
        else:  # limit order
            # The orchestrator's _execute_paper_order currently only supports
            # market fills. Until an orchestrator-side limit path exists,
            # limit orders fall back to the shared executor (same instance)
            # so that all order state continues to live on the orchestrator's
            # paper_executor. The orchestrator's reachability is still
            # demonstrated by the gateway path on market orders and by the
            # mounted /execution/* routes.
            if request.limit_price is None:
                raise HTTPException(
                    status_code=400,
                    detail={"error": "validation_error", "message": "limit_price required for limit orders"},
                )
            order = executor.execute_paper_order(
                symbol=request.symbol,
                side=request.side,
                qty=request.qty,
                order_type="limit",
                limit_price=request.limit_price,
            )

        # Record the trade in shared history for cooldown/dedup tracking.
        trade_history = _get_trade_history()
        trade_history.add_trade(request.symbol, datetime.now(timezone.utc))

        if idempotency_key is not None and reservation is not None:
            order.client_order_id = request.client_order_id
            idempotency.remember(
                reservation,
                idempotency_key[1],
                idempotency_key[0],
                order.order_id,
                request_fingerprint,
            )
            reservation = None  # recorded; nothing left to release

        await order_audit.complete(log_id, order=order, event_type="CREATED")
        return {"success": True, "order": _order_to_response(order)}

    except HTTPException as exc:
        if log_id is not None:
            await order_audit.abandon(log_id, f"{exc.status_code}: {exc.detail}")
        raise
    except ValueError as e:
        if log_id is not None:
            await order_audit.abandon(log_id, str(e))
        raise HTTPException(
            status_code=400,
            detail={"error": "validation_error", "message": str(e)},
        ) from e
    finally:
        # A failed attempt gives the id back so the caller can retry with it.
        if reservation is not None and idempotency_key is not None:
            idempotency.release(reservation, *idempotency_key)


@app.get("/orders")
async def list_orders(
    symbol: Optional[str] = Query(None, description="Filter by symbol"),
    status: Optional[PaperOrderStatus] = Query(None, description="Filter by order status"),
) -> dict[str, Any]:
    """List paper trading orders.

    Args:
        symbol: Optional symbol filter.
        status: Optional status filter; every executor state is accepted
            (PENDING, FILLED, CANCELLED, PARTIAL, MISSED).

    Returns:
        List of orders matching the filters, each carrying the paper order
        fill contract (see ``_order_to_response``).
    """
    executor = _get_paper_executor()
    orders = list(executor._orders.values())

    # Apply filters
    if symbol:
        orders = [o for o in orders if o.symbol == symbol]
    if status:
        orders = [o for o in orders if o.status == status]

    return {"orders": [_order_to_response(o) for o in orders]}


@app.get("/orders/{order_id}")
async def get_order(
    order_id: int = Path(..., description="Order ID to fetch"),
) -> dict[str, Any]:
    """Fetch a single paper order.

    Args:
        order_id: The order ID to fetch.

    Returns:
        The order in the same shape ``GET /orders`` emits.

    Raises:
        HTTPException: 404 when no order with that ID exists.
    """
    executor = _get_paper_executor()

    order = executor.get_order(order_id)
    if order is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "not_found", "message": f"Order {order_id} not found"},
        )

    return _order_to_response(order)


@app.delete("/orders/{order_id}")
async def cancel_order(
    order_id: int = Path(..., description="Order ID to cancel"),
    actor: Actor = Depends(require_scope(SCOPE_PAPER_WRITE)),
) -> dict[str, Any]:
    """Cancel a pending paper order.

    Args:
        order_id: The order ID to cancel.

    Returns:
        Success status and cancelled order details.

    Raises:
        HTTPException: If order not found or already filled.
    """
    executor = _get_paper_executor()

    order = executor.get_order(order_id)
    if order is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "not_found", "message": f"Order {order_id} not found"},
        )

    if order.status != "PENDING":
        raise HTTPException(
            status_code=400,
            detail={"error": "cancel_failed", "message": f"Cannot cancel order with status {order.status}"},
        )

    log_id = await _begin_audit(
        actor,
        event_type="CANCELLED",
        symbol=order.symbol,
        side=order.side,
        order_type=order.order_type,
        order_id=str(order_id),
    )

    success = executor.cancel_order(order_id)
    if not success:
        await order_audit.abandon(log_id, "the executor refused the cancellation")
        raise HTTPException(
            status_code=400,
            detail={"error": "cancel_failed", "message": "Order could not be cancelled"},
        )

    # Re-fetch order to get updated status
    order = executor.get_order(order_id)
    await order_audit.complete(log_id, order=order, event_type="CANCELLED")
    return {"success": True, "order": _order_to_response(order) if order else None}


@app.get("/positions")
async def list_positions(
    symbol: Optional[str] = Query(None, description="Filter by symbol"),
) -> dict[str, Any]:
    """List open paper trading positions.

    Args:
        symbol: Optional symbol filter.

    Returns:
        List of open positions with P&L calculations.

    Note:
        Unrealized P&L requires a current_price query parameter for accurate calculation.
        If not provided, unrealized P&L will show as 0.
    """
    executor = _get_paper_executor()
    positions = list(executor._positions.values())

    # Apply filter
    if symbol:
        positions = [p for p in positions if p.symbol == symbol]

    # Get current prices for P&L calculation
    result = []
    for pos in positions:
        # Use last known price from executor, or avg_entry as fallback
        current_price = executor.get_last_price(pos.symbol) or pos.avg_entry
        result.append(_position_to_response(pos, current_price))

    return {"positions": result}


@app.post("/positions/{symbol}/close")
async def close_position(
    symbol: str = Path(..., description="Symbol to close"),
    market_price: Decimal = Query(..., gt=0, description="Current market price for closing"),
    actor: Actor = Depends(require_scope(SCOPE_PAPER_WRITE)),
) -> dict[str, Any]:
    """Close an open position at market price.

    Args:
        symbol: The symbol to close.
        market_price: Current market price for the closing order.

    Returns:
        The closing order details.

    Raises:
        HTTPException: If no position exists for the symbol.
    """
    executor = _get_paper_executor()

    # Two concurrent closes would otherwise both read the same open quantity and submit
    # it, turning a flatten into a reversal. The lock covers lookup, audit write and
    # execution so the quantity that is audited is the quantity that was acted on.
    async with _position_close_lock(symbol):
        position = executor.get_position(symbol)

        if position is None or position.qty == 0:
            raise HTTPException(
                status_code=404,
                detail={"error": "not_found", "message": f"No open position for {symbol}"},
            )

        # Close position with opposite order
        side: Literal["BUY", "SELL"] = "SELL" if position.qty > 0 else "BUY"
        qty = abs(position.qty)
        close_qty = position.qty

        log_id = await _begin_audit(
            actor,
            event_type="CLOSED",
            symbol=symbol,
            side=side,
            order_type="market",
            quantity=qty,
        )

        # The lock serializes closes, not plain orders: another POST /orders can move
        # this position while the audit write is in flight. Acting on the quantity we
        # read before that await would open a short instead of flattening a long.
        # The comparison uses the captured value, not the position object: if the
        # executor hands out its live position, reading position.qty again would compare
        # a value with itself and never notice the change.
        current = executor.get_position(symbol)
        current_qty = current.qty if current is not None else Decimal("0")
        if current_qty != close_qty:
            await order_audit.abandon(
                log_id,
                "the position changed while the close was being recorded",
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "position_changed",
                    "message": (
                        f"The {symbol} position changed from {close_qty} to {current_qty} "
                        "while this close was being recorded; re-read it and retry."
                    ),
                    "retryable": True,
                },
            )

        order = executor.execute_paper_order(
            symbol=symbol,
            side=side,
            qty=qty,
            order_type="market",
            market_price=market_price,
        )

        # Surface actual fill outcome so callers (UI, audit, reconciliation)
        # can see when a close was only partial or missed entirely.
        fill_status = order.status
        fill_qty = order.fill_qty or Decimal("0")
        remaining_qty = max(Decimal("0"), qty - fill_qty)

        if fill_status == "FILLED":
            message = "Position closed"
            success = True
        elif fill_status == "PARTIAL":
            message = f"Position partially closed: requested {qty}, filled {fill_qty}, remaining {remaining_qty}"
            success = False
        elif fill_status == "MISSED":
            message = f"Position close missed; position unchanged for {symbol}"
            success = False
        else:
            message = f"Position close returned status {fill_status}"
            success = False

        response: dict[str, Any] = {
            "success": success,
            "message": message,
            "close_order": _order_to_response(order),
            "fill_status": fill_status,
            "requested_qty": str(qty),
            "filled_qty": str(fill_qty),
            "remaining_qty": str(remaining_qty),
        }
        await order_audit.complete(log_id, order=order, event_type="CLOSED")
        return response


# =============================================================================
# Paper Trading Monitoring
# =============================================================================


class PaperSummaryResponse(BaseModel):
    """Response for paper trading summary."""

    total_fees: str
    total_unrealized_pnl: str
    positions: dict[str, dict[str, str]]
    orders: dict[str, str]
    fee_model: dict[str, str]
    drawdown: dict[str, str] | None = None
    kelly: dict[str, str] | None = None


class KellyInfoResponse(BaseModel):
    """Response for Kelly sizing details."""

    kelly_fraction: str
    win_rate: str
    avg_win: str
    avg_loss: str
    position_size: str
    portfolio_value: str
    kelly_percent: str
    fractional_kelly: str
    method: str


@app.get("/paper/summary")
async def get_paper_summary() -> dict[str, Any]:
    """Get comprehensive paper trading summary.

    Returns:
        JSON with paper trading state including positions, orders, fees,
        drawdown, and Kelly sizing information.
    """
    executor = _get_paper_executor()
    summary = executor.get_paper_summary()

    # Add drawdown info if available
    drawdown_info = None
    if hasattr(executor, "_drawdown_monitor") and executor._drawdown_monitor is not None:
        dd = executor._drawdown_monitor
        drawdown_info = {
            "daily_drawdown_pct": str(dd.get_daily_drawdown()),
            "total_drawdown_pct": str(dd.get_total_drawdown()),
            "trading_paused": str(dd.state.trading_paused),
            "trading_allowed": str(dd.is_trading_allowed()),
        }
        summary["drawdown"] = drawdown_info

    # Add Kelly sizing info
    kelly_info = None
    if hasattr(executor, "_kelly_config") and executor._kelly_config is not None:
        kc = executor._kelly_config
        kelly_info = {
            "kelly_fraction": str(kc.kelly_fraction),
            "win_rate": str(kc.win_rate),
            "avg_win": str(kc.avg_win),
            "avg_loss": str(kc.avg_loss),
            "portfolio_value": str(getattr(kc, "portfolio_value", None) or "10000"),
            "position_size": str(getattr(kc, "position_size", None) or "0"),
        }
        summary["kelly"] = kelly_info

    return summary


@app.get("/paper/kelly")
async def get_kelly_info() -> dict[str, Any]:
    """Get Kelly sizing details for paper trading.

    Returns:
        JSON with Kelly criterion details including fraction, win rate,
        avg win/loss, and current position sizing.
    """
    executor = _get_paper_executor()

    # Get Kelly config from executor or create default
    if hasattr(executor, "_kelly_config") and executor._kelly_config is not None:
        kc = executor._kelly_config
    else:
        # Create default Kelly config
        from core.risk.sizing import PositionSize

        kc = PositionSize(
            method="kelly",
            kelly_fraction=Decimal("1.0"),  # Default full Kelly for paper
            win_rate=Decimal("0.5"),
            avg_win=Decimal("100"),
            avg_loss=Decimal("50"),
        )
        executor._kelly_config = kc

    # Calculate Kelly metrics
    from core.risk.sizing import calculate_position_size

    # Calculate kelly_percent: f* = (p * b - q) / b
    p = kc.win_rate
    q = Decimal("1") - p
    b = kc.avg_win / kc.avg_loss if kc.avg_loss > 0 else Decimal("0")
    kelly_percent = (p * b - q) / b if b > 0 else Decimal("0")

    # Calculate fractional Kelly
    fractional_kelly = kelly_percent * (kc.kelly_fraction or Decimal("1"))
    fractional_kelly = max(fractional_kelly, Decimal("0"))

    # Calculate position size
    portfolio_value = getattr(kc, "portfolio_value", None) or Decimal("10000")
    avg_w = getattr(kc, "avg_win", None) or Decimal("100")
    avg_l = getattr(kc, "avg_loss", None) or Decimal("50")
    entry_price = avg_w + avg_l  # Simplified entry price
    stop_loss_price = entry_price * Decimal("0.95")  # 5% stop loss

    position_size = calculate_position_size(
        config=kc,
        portfolio_value=portfolio_value,
        entry_price=entry_price,
        stop_loss_price=stop_loss_price,
    )

    return {
        "kelly_fraction": str(kc.kelly_fraction),
        "win_rate": str(kc.win_rate),
        "avg_win": str(kc.avg_win),
        "avg_loss": str(kc.avg_loss),
        "portfolio_value": str(portfolio_value),
        "position_size": str(position_size),
        "kelly_percent": str(kelly_percent),
        "fractional_kelly": str(fractional_kelly),
        "method": kc.method,
        "b_ratio": str(b),  # avg_win / avg_loss
        "p": str(p),  # win rate
        "q": str(q),  # loss rate
    }


@app.post("/paper/kelly/update")
async def update_kelly_config(
    kelly_fraction: str | None = None,
    win_rate: str | None = None,
    avg_win: str | None = None,
    avg_loss: str | None = None,
    portfolio_value: str | None = None,
) -> dict[str, Any]:
    """Update Kelly sizing configuration for paper trading.

    Args:
        kelly_fraction: Fraction of Kelly to use (0.5 = half-Kelly, 1.0 = full-Kelly)
        win_rate: Historical win rate (0-1)
        avg_win: Average win amount
        avg_loss: Average loss amount
        portfolio_value: Total portfolio value

    Returns:
        Updated Kelly configuration.
    """
    executor = _get_paper_executor()

    if not hasattr(executor, "_kelly_config") or executor._kelly_config is None:
        from core.risk.sizing import PositionSize

        executor._kelly_config = PositionSize(
            method="kelly",
            kelly_fraction=Decimal("1.0"),
            win_rate=Decimal("0.5"),
            avg_win=Decimal("100"),
            avg_loss=Decimal("50"),
        )

    kc = executor._kelly_config

    if kelly_fraction is not None:
        kc.kelly_fraction = Decimal(kelly_fraction)
    if win_rate is not None:
        kc.win_rate = Decimal(win_rate)
    if avg_win is not None:
        kc.avg_win = Decimal(avg_win)
    if avg_loss is not None:
        kc.avg_loss = Decimal(avg_loss)
    if portfolio_value is not None:
        setattr(kc, "portfolio_value", Decimal(portfolio_value))

    return {
        "success": True,
        "kelly_config": {
            "kelly_fraction": str(kc.kelly_fraction),
            "win_rate": str(kc.win_rate),
            "avg_win": str(kc.avg_win),
            "avg_loss": str(kc.avg_loss),
            "portfolio_value": str(getattr(kc, "portfolio_value", None) or "10000"),
        },
    }


# =============================================================================
# Market Cap Rankings
# =============================================================================


def _refresh_market_cap_cache() -> dict[str, int]:
    """Fetch and cache market cap rankings from CoinGecko.

    Returns:
        Dictionary mapping symbol to market cap rank.
        Falls back to static rankings on error.
    """
    global _market_cap_cache, _market_cap_cache_time, _market_cap_cache_source

    # Check cache validity inside lock to prevent race conditions
    with _market_cap_cache_lock:
        current_time = time.time()
        if _market_cap_cache and (current_time - _market_cap_cache_time) < MARKET_CAP_CACHE_TTL:
            logger.debug("Using cached market cap data")
            return _market_cap_cache

    # Fetch fresh data
    try:
        logger.info("Fetching market cap data from CoinGecko")
        client = _get_coingecko_client()
        market_cap_map = client.get_market_cap_map(limit=100)

        if market_cap_map:
            with _market_cap_cache_lock:
                _market_cap_cache = market_cap_map
                _market_cap_cache_time = time.time()
                _market_cap_cache_source = "coingecko"
            logger.info(f"Updated market cap cache with {len(market_cap_map)} coins")
            return market_cap_map
        else:
            logger.warning("CoinGecko returned empty data, using fallback")
            with _market_cap_cache_lock:
                _market_cap_cache_source = "fallback"
            return FALLBACK_MARKET_CAP_RANK

    except Exception as e:
        logger.error(f"Failed to fetch market cap data: {e}")
        # Return cached data if available, otherwise fallback
        with _market_cap_cache_lock:
            if _market_cap_cache:
                logger.info("Using stale cache due to API error")
                return _market_cap_cache
            _market_cap_cache_source = "fallback"
        logger.info("Using static fallback rankings")
        return FALLBACK_MARKET_CAP_RANK


@app.get("/market-cap")
async def get_market_cap() -> dict[str, Any]:
    """Get current market cap rankings.

    Returns:
        JSON with market cap rankings and metadata.
        Example:
        {
            "rankings": {"BTC": 1, "ETH": 2, "XRP": 3, ...},
            "cached": true,
            "source": "coingecko",
            "last_updated": 1234567890
        }
    """
    # Get cache timestamp before refresh
    with _market_cap_cache_lock:
        cache_time_before = _market_cap_cache_time

    rankings = _refresh_market_cap_cache()

    # If cache timestamp didn't change, data was served from cache
    with _market_cap_cache_lock:
        using_cache = (_market_cap_cache_time == cache_time_before) and cache_time_before > 0
        source = _market_cap_cache_source

    return {
        "rankings": rankings,
        "cached": using_cache,
        "source": source,
        "last_updated": int(_market_cap_cache_time * 1000) if _market_cap_cache_time > 0 else None,
    }


# =====================================================================# Market Watch & Signals endpoints
# ============================================================================


def _calculate_indicators(closes: list[float]) -> dict[str, Any]:
    """Calculate technical indicators from price data."""
    result: dict[str, Any] = {}

    if len(closes) < 26:
        return result

    # RSI (14 period)
    gains = []
    losses = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(0, delta))
        losses.append(max(0, -delta))

    if len(gains) >= 14:
        avg_gain = sum(gains[-14:]) / 14
        avg_loss = sum(losses[-14:]) / 14
        if avg_loss > 0:
            rs = avg_gain / avg_loss
            result["rsi"] = round(100 - (100 / (1 + rs)), 1)
        else:
            result["rsi"] = 100.0

    # EMA calculations
    def ema(data: list[float], period: int) -> float:
        if len(data) < period:
            return data[-1]
        multiplier = 2 / (period + 1)
        ema_val = sum(data[:period]) / period
        for price in data[period:]:
            ema_val = (price * multiplier) + (ema_val * (1 - multiplier))
        return ema_val

    result["ema_9"] = round(ema(closes, 9), 2)
    result["ema_21"] = round(ema(closes, 21), 2)
    result["price"] = closes[-1]

    # Price change percentages
    if len(closes) >= 2:
        result["change_1"] = round((closes[-1] - closes[-2]) / closes[-2] * 100, 2)
    if len(closes) >= 24:
        result["change_24"] = round((closes[-1] - closes[-24]) / closes[-24] * 100, 2)

    # MACD (12, 26, 9)
    if len(closes) >= 26:
        ema_12 = ema(closes, 12)
        ema_26 = ema(closes, 26)
        macd_line = ema_12 - ema_26
        result["macd"] = round(macd_line, 2)

    return result


def _generate_signals_for_symbol(symbol: str, timeframe: str, indicators: dict[str, Any]) -> dict[str, Any] | None:
    """Generate trading signals from indicators."""
    signals_list: list[dict[str, Any]] = []
    total_score = 0
    side_votes = {"BUY": 0, "SELL": 0}
    score_breakdown: list[dict[str, Any]] = []

    rsi = indicators.get("rsi")
    ema_9 = indicators.get("ema_9")
    ema_21 = indicators.get("ema_21")
    macd = indicators.get("macd")
    price = indicators.get("price")

    # RSI signals
    if rsi is not None:
        if rsi < 30:
            strength = (30 - rsi) / 30
            contribution = strength * 40
            signals_list.append(
                {
                    "code": "RSI_OVERSOLD",
                    "side": "BUY",
                    "strength": round(strength, 2),
                    "value": f"{rsi}",
                    "reason": f"RSI {rsi} < 30 (oversold)",
                }
            )
            total_score += contribution
            side_votes["BUY"] += 2
            score_breakdown.append(
                {
                    "code": "RSI_OVERSOLD",
                    "contribution": round(contribution, 2),
                    "detail": "Oversold RSI adds momentum score",
                }
            )
        elif rsi > 70:
            strength = (rsi - 70) / 30
            contribution = strength * 40
            signals_list.append(
                {
                    "code": "RSI_OVERBOUGHT",
                    "side": "SELL",
                    "strength": round(strength, 2),
                    "value": f"{rsi}",
                    "reason": f"RSI {rsi} > 70 (overbought)",
                }
            )
            total_score += contribution
            side_votes["SELL"] += 2
            score_breakdown.append(
                {
                    "code": "RSI_OVERBOUGHT",
                    "contribution": round(contribution, 2),
                    "detail": "Overbought RSI adds momentum score",
                }
            )
        elif rsi < 40:
            contribution = 10
            signals_list.append(
                {
                    "code": "RSI_LOW",
                    "side": "BUY",
                    "strength": 0.3,
                    "value": f"{rsi}",
                    "reason": f"RSI {rsi} approaching oversold",
                }
            )
            total_score += contribution
            side_votes["BUY"] += 1
            score_breakdown.append(
                {
                    "code": "RSI_LOW",
                    "contribution": contribution,
                    "detail": "RSI trending lower adds mild score",
                }
            )
        elif rsi > 60:
            contribution = 10
            signals_list.append(
                {
                    "code": "RSI_HIGH",
                    "side": "SELL",
                    "strength": 0.3,
                    "value": f"{rsi}",
                    "reason": f"RSI {rsi} approaching overbought",
                }
            )
            total_score += contribution
            side_votes["SELL"] += 1
            score_breakdown.append(
                {
                    "code": "RSI_HIGH",
                    "contribution": contribution,
                    "detail": "RSI trending higher adds mild score",
                }
            )

    # EMA crossover signals
    if ema_9 is not None and ema_21 is not None and price is not None:
        ema_diff_pct = (ema_9 - ema_21) / ema_21 * 100
        if ema_9 > ema_21:
            if ema_diff_pct < 1:  # Recent crossover
                contribution = 25
                signals_list.append(
                    {
                        "code": "EMA_CROSS_UP",
                        "side": "BUY",
                        "strength": 0.6,
                        "value": f"{ema_diff_pct:.2f}%",
                        "reason": "EMA9 crossed above EMA21",
                    }
                )
                total_score += contribution
                side_votes["BUY"] += 2
                score_breakdown.append(
                    {
                        "code": "EMA_CROSS_UP",
                        "contribution": contribution,
                        "detail": "Bullish crossover adds trend score",
                    }
                )
            else:
                contribution = 15
                signals_list.append(
                    {
                        "code": "EMA_BULLISH",
                        "side": "BUY",
                        "strength": 0.4,
                        "value": f"{ema_diff_pct:.2f}%",
                        "reason": "EMA9 > EMA21 (bullish trend)",
                    }
                )
                total_score += contribution
                side_votes["BUY"] += 1
                score_breakdown.append(
                    {
                        "code": "EMA_BULLISH",
                        "contribution": contribution,
                        "detail": "Bullish EMA alignment adds trend score",
                    }
                )
        else:
            if ema_diff_pct > -1:  # Recent crossover
                contribution = 25
                signals_list.append(
                    {
                        "code": "EMA_CROSS_DOWN",
                        "side": "SELL",
                        "strength": 0.6,
                        "value": f"{ema_diff_pct:.2f}%",
                        "reason": "EMA9 crossed below EMA21",
                    }
                )
                total_score += contribution
                side_votes["SELL"] += 2
                score_breakdown.append(
                    {
                        "code": "EMA_CROSS_DOWN",
                        "contribution": contribution,
                        "detail": "Bearish crossover adds trend score",
                    }
                )
            else:
                contribution = 15
                signals_list.append(
                    {
                        "code": "EMA_BEARISH",
                        "side": "SELL",
                        "strength": 0.4,
                        "value": f"{ema_diff_pct:.2f}%",
                        "reason": "EMA9 < EMA21 (bearish trend)",
                    }
                )
                total_score += contribution
                side_votes["SELL"] += 1
                score_breakdown.append(
                    {
                        "code": "EMA_BEARISH",
                        "contribution": contribution,
                        "detail": "Bearish EMA alignment adds trend score",
                    }
                )

    # MACD signals
    if macd is not None:
        if macd > 0:
            contribution = 15
            signals_list.append(
                {
                    "code": "MACD_POSITIVE",
                    "side": "BUY",
                    "strength": min(0.5, abs(macd) / 100),
                    "value": f"{macd}",
                    "reason": f"MACD positive ({macd})",
                }
            )
            total_score += contribution
            side_votes["BUY"] += 1
            score_breakdown.append(
                {
                    "code": "MACD_POSITIVE",
                    "contribution": contribution,
                    "detail": "MACD momentum adds score",
                }
            )
        else:
            contribution = 15
            signals_list.append(
                {
                    "code": "MACD_NEGATIVE",
                    "side": "SELL",
                    "strength": min(0.5, abs(macd) / 100),
                    "value": f"{macd}",
                    "reason": f"MACD negative ({macd})",
                }
            )
            total_score += contribution
            side_votes["SELL"] += 1
            score_breakdown.append(
                {
                    "code": "MACD_NEGATIVE",
                    "contribution": contribution,
                    "detail": "MACD momentum adds score",
                }
            )

    if not signals_list:
        return None

    # Determine overall side
    if side_votes["BUY"] > side_votes["SELL"]:
        side = "BUY"
    elif side_votes["SELL"] > side_votes["BUY"]:
        side = "SELL"
    else:
        side = "HOLD"

    score_explanation = " + ".join(f"{item['code']} ({item['contribution']})" for item in score_breakdown)

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "score": round(min(100, total_score), 1),
        "side": side,
        "signals": signals_list,
        "price": price,
        "change_24h": indicators.get("change_24"),
        "rsi": rsi,
        "created_at": int(time.time() * 1000),
        "score_breakdown": score_breakdown,
        "score_explanation": score_explanation,
    }


@app.get("/signals")
async def get_signals(
    exchange: str = Query("bitfinex", description="Exchange name"),
    timeframe: str = Query("1h", description="Timeframe for analysis"),
    limit: int = Query(10, ge=1, le=100, description="Max signals to return"),
    include_history: bool = Query(False, description="Include historical analysis details"),
    include_llm: bool = Query(False, description="Include LLM explanation"),
    analysis_limit: int = Query(5, ge=1, le=50, description="Max signals with analysis"),
) -> dict[str, Any]:
    """Get trading signals for all available symbols.

    Scans all symbols and generates signals based on:
    - RSI (oversold/overbought)
    - EMA crossovers (9/21)
    - MACD momentum
    """
    # Validate input parameters to ensure they only contain expected characters
    import re

    if not re.match(r"^[a-z0-9_-]+$", exchange.lower()):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid exchange '{exchange}': must contain only alphanumeric characters, hyphens, and underscores",
        )

    if not re.match(r"^[0-9]+[smhd]$", timeframe.lower()):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid timeframe '{timeframe}': must be a number followed by s/m/h/d (e.g., 1h, 4h, 1d)",
        )

    signals_list: list[dict[str, Any]] = []

    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        # Get all available symbols
        symbols_query = text(
            """
            SELECT DISTINCT symbol FROM candles
            WHERE exchange = :exchange AND timeframe = :timeframe
            ORDER BY symbol
        """
        )

        with engine.begin() as conn:
            symbols = [
                row[0]
                for row in conn.execute(
                    symbols_query, {"exchange": exchange.lower(), "timeframe": timeframe}
                ).fetchall()
            ]

        # Analyze each symbol
        for symbol in symbols:
            candle_query = text(
                """
                SELECT EXTRACT(EPOCH FROM open_time) * 1000 as open_time_ms,
                       open, high, low, close, volume
                FROM candles
                WHERE exchange = :exchange AND symbol = :symbol AND timeframe = :timeframe
                ORDER BY open_time DESC
                LIMIT 50
            """
            )

            with engine.begin() as conn:
                rows = conn.execute(
                    candle_query,
                    {"exchange": exchange.lower(), "symbol": symbol, "timeframe": timeframe},
                ).fetchall()

            if len(rows) < 26:
                continue

            closes = [float(r[4]) for r in reversed(rows)]
            indicators = _calculate_indicators(closes)

            signal = _generate_signals_for_symbol(symbol, timeframe, indicators)
            if signal and signal["score"] >= 20:  # Only include signals with meaningful score
                signals_list.append(signal)

        # Sort by score descending
        signals_list.sort(key=lambda x: x["score"], reverse=True)

        if include_llm:
            include_history = True

        if include_history:
            from core.signals.reasoning import SignalReasoner

            reasoner = SignalReasoner(db_url=os.environ.get("DATABASE_URL"))
            llm_analyst = None
            llm_available = False
            if include_llm:
                try:
                    from core.signals.llm import OllamaAnalyst

                    llm_analyst = OllamaAnalyst()
                    llm_available = await llm_analyst.is_available()
                except Exception as e:
                    logger.warning(f"LLM availability check failed: {e}")

            for signal in signals_list[: min(analysis_limit, len(signals_list))]:
                cache_key = _analysis_cache_key(
                    exchange=exchange,
                    symbol=str(signal.get("symbol", "")),
                    timeframe=str(signal.get("timeframe", "")),
                )
                cached = _get_cached_analysis(cache_key)

                analysis_payload: dict[str, Any] | None = None
                if cached and "analysis" in cached:
                    analysis_payload = cached.get("analysis")
                    signal["analysis"] = analysis_payload
                    if include_llm and cached.get("llm"):
                        signal["llm"] = cached.get("llm")

                if analysis_payload is None or (include_llm and "llm" not in signal):
                    try:
                        analysis = await reasoner.analyze(
                            symbol=str(signal.get("symbol", "")),
                            timeframe=str(signal.get("timeframe", "")),
                        )
                        analysis_payload = {
                            "recommendation": analysis.recommendation.value,
                            "confidence": analysis.confidence,
                            "score": analysis.confidence,
                            "reasoning": analysis.reasoning,
                            "bullish_factors": analysis.bullish_factors,
                            "bearish_factors": analysis.bearish_factors,
                            "support_levels": [float(s) for s in analysis.support_levels],
                            "resistance_levels": [float(r) for r in analysis.resistance_levels],
                            "suggested_entry": float(analysis.suggested_entry)
                            if analysis.suggested_entry is not None
                            else None,
                            "suggested_stop": float(analysis.suggested_stop)
                            if analysis.suggested_stop is not None
                            else None,
                            "suggested_target": float(analysis.suggested_target)
                            if analysis.suggested_target is not None
                            else None,
                            "risk_reward_ratio": analysis.risk_reward_ratio,
                            "indicators": {
                                "rsi": analysis.indicators.get("rsi"),
                                "ema_20": analysis.indicators.get("ema_20"),
                                "ema_50": analysis.indicators.get("ema_50"),
                                "ema_200": analysis.indicators.get("ema_200"),
                                "macd": analysis.indicators.get("macd"),
                                "atr_percent": analysis.indicators.get("atr_percent"),
                                "volume_ratio": analysis.indicators.get("volume_ratio"),
                            },
                        }
                        signal["analysis"] = analysis_payload

                        llm_payload: dict[str, Any] | None = None
                        if include_llm:
                            if llm_analyst is not None and llm_available:
                                try:
                                    llm_response = await llm_analyst.explain(analysis)
                                    llm_payload = {
                                        "summary": llm_response.summary,
                                        "explanation": llm_response.detailed_explanation,
                                        "risks": llm_response.risk_assessment,
                                        "confidence": llm_response.confidence_note,
                                        "model": llm_response.model_used,
                                    }
                                except Exception as e:
                                    llm_payload = {
                                        "summary": f"LLM error: {e}",
                                        "explanation": "",
                                        "risks": "",
                                        "confidence": "",
                                        "model": "error",
                                    }
                            else:
                                llm_payload = {
                                    "summary": "LLM not available",
                                    "explanation": "",
                                    "risks": "",
                                    "confidence": "",
                                    "model": "unavailable",
                                }

                        cache_payload = {
                            "timestamp": time.time(),
                            "analysis": analysis_payload,
                        }
                        if llm_payload is not None:
                            cache_payload["llm"] = llm_payload
                        _set_cached_analysis(cache_key, cache_payload)

                        if llm_payload is not None:
                            signal["llm"] = llm_payload
                    except Exception as e:
                        logger.warning(f"Analysis failed for {signal.get('symbol')}: {e}")

    except Exception as e:
        logger.warning(f"Failed to generate signals: {e}")

    return {
        "exchange": exchange,
        "timeframe": timeframe,
        "signals": signals_list[:limit],
        "count": len(signals_list),
        "scanned": len(signals_list),
    }


@app.get("/market-watch")
async def get_market_watch(
    exchange: str = Query("bitfinex", description="Exchange name"),
    timeframe: str = Query("1h", description="Timeframe for analysis"),
) -> dict[str, Any]:
    """Get market watch data for all symbols.

    Returns current prices, 24h changes, and key indicators for each symbol.
    """
    watch_list: list[dict[str, Any]] = []

    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        # Get all available symbols
        symbols_query = text(
            """
            SELECT DISTINCT symbol FROM candles
            WHERE exchange = :exchange AND timeframe = :timeframe
            ORDER BY symbol
        """
        )

        with engine.begin() as conn:
            symbols = [
                row[0]
                for row in conn.execute(
                    symbols_query, {"exchange": exchange.lower(), "timeframe": timeframe}
                ).fetchall()
            ]

        for symbol in symbols:
            candle_query = text(
                """
                SELECT EXTRACT(EPOCH FROM open_time) * 1000 as open_time_ms,
                       open, high, low, close, volume
                FROM candles
                WHERE exchange = :exchange AND symbol = :symbol AND timeframe = :timeframe
                ORDER BY open_time DESC
                LIMIT 50
            """
            )

            with engine.begin() as conn:
                rows = conn.execute(
                    candle_query,
                    {"exchange": exchange.lower(), "symbol": symbol, "timeframe": timeframe},
                ).fetchall()

            if len(rows) < 2:
                continue

            closes = [float(r[4]) for r in reversed(rows)]
            volumes = [float(r[5]) for r in reversed(rows)]
            highs = [float(r[3]) for r in reversed(rows)]
            lows = [float(r[2]) for r in reversed(rows)]

            indicators = _calculate_indicators(closes)

            # Calculate 24h high/low
            high_24h = max(highs[-24:]) if len(highs) >= 24 else max(highs)
            low_24h = min(lows[-24:]) if len(lows) >= 24 else min(lows)
            vol_24h = sum(volumes[-24:]) if len(volumes) >= 24 else sum(volumes)

            watch_list.append(
                {
                    "symbol": symbol,
                    "price": closes[-1],
                    "change_1h": indicators.get("change_1", 0),
                    "change_24h": indicators.get("change_24", 0),
                    "high_24h": high_24h,
                    "low_24h": low_24h,
                    "volume_24h": round(vol_24h, 2),
                    "rsi": indicators.get("rsi"),
                    "ema_trend": "bullish" if indicators.get("ema_9", 0) > indicators.get("ema_21", 0) else "bearish",
                    "updated_at": int(rows[0][0]),
                }
            )

        # Sort by 24h change (most volatile first)
        watch_list.sort(key=lambda x: abs(x.get("change_24h", 0)), reverse=True)

    except Exception as e:
        logger.warning(f"Failed to get market watch: {e}")

    return {
        "exchange": exchange,
        "timeframe": timeframe,
        "symbols": watch_list,
        "count": len(watch_list),
    }


@app.get("/gaps/summary")
async def get_gaps_summary(
    exchange: str = Query("bitfinex", description="Exchange name"),
) -> dict[str, Any]:
    """Get gap statistics from candles data.

    Detects gaps by checking for missing expected candles in 1m timeframe.
    """
    open_gaps = 0
    repaired_24h = 0
    oldest_gap: int | None = None

    try:
        stores = _get_stores()
        engine = stores._get_engine()  # noqa: SLF001
        _, text = stores._require_sqlalchemy()  # noqa: SLF001

        # Get gap count by checking for discontinuities in 1m candles
        # A gap exists if next candle timestamp > current + 60 seconds
        gap_query = text(
            """
            WITH candle_gaps AS (
                SELECT
                    open_time,
                    LEAD(open_time) OVER (PARTITION BY symbol ORDER BY open_time) as next_time
                FROM candles
                WHERE exchange = :exchange
                  AND timeframe = '1m'
                  AND open_time > :since
            )
            SELECT
                COUNT(*) as gap_count,
                MIN(EXTRACT(EPOCH FROM open_time) * 1000)::bigint as oldest_gap_time
            FROM candle_gaps
            WHERE EXTRACT(EPOCH FROM (next_time - open_time)) > 120
        """
        )

        # Timestamp for reference (unused currently)
        week_ago = datetime.fromtimestamp(time.time() - 7 * 24 * 60 * 60, tz=timezone.utc)
        day_ago = datetime.fromtimestamp(time.time() - 24 * 60 * 60, tz=timezone.utc)

        with engine.begin() as conn:
            # Count gaps in last 7 days
            result = conn.execute(
                gap_query,
                {
                    "exchange": exchange.lower(),
                    "since": week_ago,
                },
            ).fetchone()

            if result:
                open_gaps = int(result[0] or 0)
                oldest_gap = int(result[1]) if result[1] else None

            # Count "repaired" = candles added in last 24h that filled gaps
            # (simplified: just count new 1m candles in last 24h)
            repair_query = text(
                """
                SELECT COUNT(*) FROM candles
                WHERE exchange = :exchange
                  AND timeframe = '1m'
                  AND open_time BETWEEN :day_ago AND :now
            """
            )
            now_dt = datetime.fromtimestamp(time.time(), tz=timezone.utc)
            repair_result = conn.execute(
                repair_query,
                {
                    "exchange": exchange.lower(),
                    "day_ago": day_ago,
                    "now": now_dt,
                },
            ).fetchone()

            if repair_result:
                # Estimate repairs based on candle density
                expected_candles = 24 * 60  # 1440 candles per day
                actual_candles = int(repair_result[0] or 0)
                if actual_candles > expected_candles:
                    repaired_24h = actual_candles - expected_candles

    except Exception as e:
        logger.warning(f"Failed to get gap stats: {e}")

    return {
        "open_gaps": open_gaps,
        "repaired_24h": repaired_24h,
        "oldest_open_gap": oldest_gap,
    }


@app.get("/api/correlation", tags=["Analysis"])
async def get_correlation_matrix(
    symbols: str = Query(..., description="Comma-separated list of symbols (e.g., BTCUSD,ETHUSD,SOLUSD)"),
    exchange: str = Query("bitfinex", description="Exchange name"),
    timeframe: str = Query("1d", description="Timeframe (1d recommended)"),
    lookback: int = Query(30, ge=7, le=365, description="Lookback period in days (7, 30, 90, 365)"),
):
    """Calculate correlation matrix between assets.

    Returns correlation coefficients between -1 (negative correlation) and +1 (positive correlation).
    Useful for portfolio diversification analysis.

    Results are cached for 5 minutes to reduce computational load.
    Rate limiting should be handled by reverse proxy or API gateway (not implemented at app level).

    Maximum 15 symbols allowed to prevent server overload from expensive matrix calculations.
    """
    import asyncio
    from core.analysis.correlation import calculate_correlation_matrix

    stores = _get_stores()
    if stores is None:
        raise HTTPException(status_code=500, detail="Database not initialized")

    # Validate input parameters to ensure they only contain expected characters
    import re

    if not re.match(r"^[a-z0-9_-]+$", exchange.lower()):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid exchange '{exchange}': must contain only alphanumeric characters, hyphens, and underscores",
        )

    if not re.match(r"^[0-9]+[smhd]$", timeframe.lower()):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid timeframe '{timeframe}': must be a number followed by s/m/h/d (e.g., 1h, 4h, 1d)",
        )

    # Parse symbols and validate input
    symbol_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]

    # Validate symbols contain only alphanumeric characters
    for sym in symbol_list:
        if not re.match(r"^[A-Z0-9]+$", sym):
            raise HTTPException(
                status_code=400, detail=f"Invalid symbol '{sym}': symbols must contain only alphanumeric characters"
            )

    if len(symbol_list) < 2:
        raise HTTPException(status_code=400, detail="Need at least 2 symbols for correlation analysis")

    # Maximum symbol limit to prevent server overload (matches frontend MAX_SYMBOLS=15)
    if len(symbol_list) > 15:
        raise HTTPException(
            status_code=400,
            detail=f"Too many symbols ({len(symbol_list)}): maximum 15 symbols allowed to prevent server overload",
        )

    # Create cache key
    cache_key = f"{','.join(sorted(symbol_list))}:{exchange}:{timeframe}:{lookback}"

    # Check cache
    with _correlation_cache_lock:
        if cache_key in _correlation_cache:
            cached_result, cached_time = _correlation_cache[cache_key]
            age = time.time() - cached_time
            if age < CORRELATION_CACHE_TTL:
                logger.debug(f"Returning cached correlation result (age: {age:.1f}s)")
                return cached_result

    # Calculate correlation (cache miss or expired)
    # Run in thread pool since calculate_correlation_matrix is now synchronous
    try:
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            _executor,  # Use shared thread pool for efficiency
            calculate_correlation_matrix,
            stores,
            symbol_list,
            exchange,
            timeframe,
            lookback,
        )

        # Update cache
        with _correlation_cache_lock:
            _correlation_cache[cache_key] = (result, time.time())
            # Limit cache size to prevent memory issues
            if len(_correlation_cache) > MAX_CACHE_SIZE:
                # Remove oldest entries, keep only the most recent entries
                sorted_items = sorted(_correlation_cache.items(), key=lambda x: x[1][1])
                _correlation_cache.clear()
                _correlation_cache.update(dict(sorted_items[-CACHE_EVICTION_SIZE:]))

        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Correlation calculation failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to calculate correlation matrix")


@app.exception_handler(Exception)
async def global_exception_handler(_request, exc):
    """Global exception handler to ensure consistent error responses."""
    return JSONResponse(
        status_code=500,
        content={
            "error": "internal_server_error",
            "message": "An unexpected error occurred",
        },
    )


# =============================================================================
# Research / Technical Analysis Endpoints
# =============================================================================


class ResearchRequest(BaseModel):
    """Request body for research endpoint."""

    symbol: str = Field(..., description="Trading symbol (e.g., BTCUSD)")
    timeframe: str = Field("4h", description="Analysis timeframe")
    question: str | None = Field(None, description="Specific question to answer")
    use_llm: bool = Field(False, description="Use LLM for natural language explanation")


class ResearchResponse(BaseModel):
    """Response from research endpoint."""

    symbol: str
    timeframe: str
    recommendation: str
    confidence: int
    current_price: str
    reasoning: list[str]
    bullish_factors: list[str]
    bearish_factors: list[str]
    support_levels: list[str]
    resistance_levels: list[str]
    suggested_entry: str | None
    suggested_stop: str | None
    suggested_target: str | None
    risk_reward_ratio: float | None
    llm_summary: str | None = None
    llm_explanation: str | None = None
    llm_risks: str | None = None


@app.get("/research/{symbol}")
async def get_research(
    symbol: str = Path(..., description="Trading symbol (e.g., BTCUSD)"),
    timeframe: str = Query("4h", description="Analysis timeframe"),
    question: str | None = Query(None, description="Specific question to answer"),
    use_llm: bool = Query(False, description="Use LLM for natural language explanation"),
) -> ResearchResponse:
    """Get comprehensive technical analysis and trading recommendation.

    Analyzes the symbol using:
    - RSI, MACD, Bollinger Bands
    - EMA trend analysis (20/50/200)
    - Support/resistance levels
    - Volume analysis

    Optionally uses Ollama LLM for natural language explanations.

    Args:
        symbol: Trading pair (e.g., BTCUSD)
        timeframe: Candle timeframe for analysis
        question: Optional specific question (e.g., "should I buy now?")
        use_llm: Whether to include LLM-powered explanation

    Returns:
        Comprehensive analysis with recommendation and reasoning
    """
    from core.signals.reasoning import SignalReasoner

    try:
        # Get database URL
        db_url = os.environ.get("DATABASE_URL", "postgresql://localhost/cryptotrader")

        # Run analysis
        reasoner = SignalReasoner(db_url=db_url)
        analysis = await reasoner.analyze(symbol.upper(), timeframe)

        # Prepare response
        response = ResearchResponse(
            symbol=analysis.symbol,
            timeframe=analysis.timeframe,
            recommendation=analysis.recommendation.value,
            confidence=analysis.confidence,
            current_price=f"{analysis.current_price:,.2f}",
            reasoning=analysis.reasoning,
            bullish_factors=analysis.bullish_factors,
            bearish_factors=analysis.bearish_factors,
            support_levels=[f"{s:,.2f}" for s in analysis.support_levels],
            resistance_levels=[f"{r:,.2f}" for r in analysis.resistance_levels],
            suggested_entry=f"{analysis.suggested_entry:,.2f}" if analysis.suggested_entry else None,
            suggested_stop=f"{analysis.suggested_stop:,.2f}" if analysis.suggested_stop else None,
            suggested_target=f"{analysis.suggested_target:,.2f}" if analysis.suggested_target else None,
            risk_reward_ratio=analysis.risk_reward_ratio,
        )

        # Add LLM explanation if requested
        if use_llm:
            try:
                from core.signals.llm import OllamaAnalyst

                analyst = OllamaAnalyst()
                if await analyst.is_available():
                    if question:
                        answer = await analyst.answer_question(analysis, question)
                        response.llm_summary = answer
                    else:
                        llm_response = await analyst.explain(analysis)
                        response.llm_summary = llm_response.summary
                        response.llm_explanation = llm_response.detailed_explanation
                        response.llm_risks = llm_response.risk_assessment
                else:
                    response.llm_summary = "Ollama not available. Install and run: ollama serve"
            except Exception as e:
                logger.warning(f"LLM analysis failed: {e}")
                response.llm_summary = f"LLM unavailable: {e}"

        return response

    except Exception as e:
        logger.exception(f"Research analysis failed for {symbol}")
        raise HTTPException(
            status_code=500,
            detail={"error": "analysis_failed", "message": str(e)},
        ) from e


@app.post("/research")
async def post_research(request: ResearchRequest) -> ResearchResponse:
    """POST version of research endpoint for complex queries.

    Same as GET /research/{symbol} but accepts JSON body.
    """
    return await get_research(
        symbol=request.symbol,
        timeframe=request.timeframe,
        question=request.question,
        use_llm=request.use_llm,
    )


@app.get("/research/llm/status")
async def get_llm_status() -> dict[str, Any]:
    """Check Guardian-backed LLM availability and list models.

    Returns:
        Status of Guardian service and available models.
    """
    try:
        from core.signals.llm import check_ollama

        return await check_ollama()
    except Exception:
        logger.exception("Failed to check LLM (Ollama) status")
        return {
            "available": False,
            "error": "llm_unavailable",
        }


# Include new route modules
app.include_router(health_routes.router)
app.include_router(ratelimit.router)
app.include_router(notifications.router)
app.include_router(export_routes.router)
app.include_router(ws_routes.router)
app.include_router(arbitrage_routes.router)
app.include_router(dossier_routes.router)
app.include_router(ai_routes.router)
app.include_router(portfolio.router)
app.include_router(watchlist.router)
app.include_router(trade_history.router)
app.include_router(alerts_routes.router)
app.include_router(backtest_routes.router)
app.include_router(smoke_routes.router)
app.include_router(execution_routes.router)
app.include_router(forecast_routes.router)
app.include_router(wallet_routes.router)
