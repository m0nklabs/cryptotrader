"""Evaluation context and fail-closed behaviour (issue #432).

The Multi-Brain UI used to send only a symbol and a timeframe, so role output
could look actionable while carrying no market structure, holdings or risk
limits. These tests pin the two guarantees that make that impossible:

* no current market series -> the providers are never called and the answer is
  ``NEUTRAL`` with the reasons recorded;
* no current portfolio or risk limits -> roles may run, but the consensus is
  clamped to ``NEUTRAL`` and marked ``abstained``.

Both are asserted at the HTTP boundary, plus the pure classifier in
:mod:`core.ai.context`.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi.testclient import TestClient

from core.ai.context import CONTEXT_VERSION, build_evaluation_context
from core.ai.types import ConsensusDecision, ProviderName, RoleName, RoleVerdict

_BUDGET_OK = {
    "exceeded": False,
    "daily_exceeded": False,
    "monthly_exceeded": False,
    "daily_limit": 10.0,
    "monthly_limit": 100.0,
    "daily_spent": 0.0,
    "monthly_spent": 0.0,
}

_NOW = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)


def _candles(count: int = 3, *, close_time: datetime | None = None) -> list[dict]:
    """Build closed candles whose last close time is ``close_time``."""
    close_time = close_time or _NOW
    candles = []
    for index in range(count):
        bar_close = close_time - timedelta(hours=count - 1 - index)
        candles.append(
            {
                "open_time": (bar_close - timedelta(hours=1)).isoformat(),
                "close_time": bar_close.isoformat(),
                "open": 100.0 + index,
                "high": 101.0 + index,
                "low": 99.0 + index,
                "close": 100.5 + index,
                "volume": 10.0,
            }
        )
    return candles


# ---------------------------------------------------------------------------
# Unit tests - classifier
# ---------------------------------------------------------------------------


def test_fresh_context_is_executable() -> None:
    """Current market data, portfolio and risk limits permit a real verdict."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 10000.0, "available_balance": 5000.0},
        portfolio_as_of=_NOW - timedelta(minutes=1),
        risk_limits={"max_order_notional": 1000.0},
    )

    assert context.version == CONTEXT_VERSION
    assert context.can_run is True
    assert context.executable_ready is True
    assert context.abstain_reasons == []
    assert [item.name for item in context.inputs] == ["candles", "portfolio", "risk_limits"]


def test_missing_candles_block_the_evaluation() -> None:
    """No market series -> the pipeline has nothing to reason about."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=[],
        portfolio={"total_equity": 1.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": 1.0},
    )

    assert context.can_run is False
    assert context.executable_ready is False
    assert context.missing == ["candles"]
    assert any("candles" in reason for reason in context.abstain_reasons)


def test_stale_candles_block_the_evaluation() -> None:
    """A series older than the freshness budget is not evidence."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        max_age_seconds=3600,
        candles=_candles(close_time=_NOW - timedelta(hours=5)),
        candles_as_of=_NOW - timedelta(hours=5),
        portfolio={"total_equity": 1.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": 1.0},
    )

    assert context.can_run is False
    assert "candles" in context.stale
    assert any("stale" in reason for reason in context.abstain_reasons)


def test_undated_candles_are_not_trusted() -> None:
    """Freshness cannot be proven without a timestamp -> fail closed."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=None,
    )

    assert context.can_run is False
    assert any("timestamp" in reason for reason in context.abstain_reasons)


def test_future_timestamp_is_rejected() -> None:
    """A clock-skewed timestamp is unusable evidence."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW + timedelta(hours=2),
    )

    assert context.can_run is False
    assert any("future" in reason for reason in context.abstain_reasons)


def test_missing_portfolio_degrades_but_does_not_block() -> None:
    """Roles may still be asked, but the consensus cannot be executable."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio=None,
        risk_limits={"max_order_notional": 1.0},
    )

    assert context.can_run is True
    assert context.executable_ready is False
    assert context.missing == ["portfolio"]


def test_missing_risk_limits_degrades_but_does_not_block() -> None:
    """Risk limits are configuration; without them no executable verdict."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1.0},
        portfolio_as_of=_NOW,
        risk_limits={},
    )

    assert context.can_run is True
    assert context.executable_ready is False
    assert context.missing == ["risk_limits"]


def test_risk_limits_need_no_timestamp() -> None:
    """Configuration carries no observation time and must not be flagged stale."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": 500.0},
        risk_limits_as_of=None,
    )

    assert context.executable_ready is True


def test_snapshot_serialises_to_json() -> None:
    """The snapshot travels in the HTTP response, so it must be JSON-safe."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1.0},
        portfolio_as_of=_NOW,
    )

    payload = json.loads(json.dumps(context.to_dict()))

    assert payload["version"] == CONTEXT_VERSION
    assert payload["executableReady"] is False
    assert {item["name"] for item in payload["inputs"]} == {"candles", "portfolio", "risk_limits"}
    # The payload is served as-is (FastAPI does not alias a plain dict), so the
    # camelCase keys are the API contract the frontend types read.
    assert {"builtAt", "maxAgeSeconds", "marketSymbol", "dataAgeSeconds", "canRun", "executableReady"} <= set(payload)
    assert all({"asOf", "ageSeconds", "missingReason"} <= set(item) for item in payload["inputs"])


# ---------------------------------------------------------------------------
# API tests - fail-closed behaviour at the HTTP boundary
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _mock_budget_check():
    """Budget lookups must not need a database."""
    with patch(
        "api.routes.ai.ai_crud.check_budget_exceeded",
        new_callable=AsyncMock,
        return_value=_BUDGET_OK,
    ):
        yield


@pytest.fixture
def client():
    from api.main import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def mock_ai_router():
    """LLMRouter double that always answers BUY."""

    async def mock_evaluate(symbol, timeframe, **kwargs):
        return ConsensusDecision(
            final_action="BUY",
            final_confidence=0.75,
            verdicts=[
                RoleVerdict(
                    role=RoleName.SCREENER,
                    action="BUY",
                    confidence=0.8,
                    reasoning="mock",
                )
            ],
            reasoning="mock evaluation",
            total_cost_usd=0.01,
            total_latency_ms=120.0,
        )

    router = Mock()
    router.evaluate_opportunity = AsyncMock(side_effect=mock_evaluate)
    router.get_usage_log.return_value = []
    router.clear_usage_log.return_value = None
    return router


@pytest.fixture
def crud_mocks():
    """Patch decision persistence and expose the log mock."""

    async def mock_log_decision(db, **kwargs):  # noqa: ANN001 - mirrors the CRUD signature
        return Mock(created_at=datetime.now(timezone.utc))

    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("api.routes.ai._get_session_factory", return_value=lambda: session),
        patch(
            "api.routes.ai.ai_crud.log_decision_with_usage",
            side_effect=mock_log_decision,
        ) as log_decision,
    ):
        yield log_decision


def _post_evaluate(client: TestClient, mock_ai_router: Mock, payload: dict):
    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        return client.post("/api/ai/evaluate", json=payload)


def test_abstains_without_market_data(client, mock_ai_router, crud_mocks) -> None:
    """Empty candle store -> NEUTRAL, no provider call, reasons recorded."""
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=([], None),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, _NOW),
        ),
    ):
        response = _post_evaluate(client, mock_ai_router, {"symbol": "BTC/USD", "timeframe": "1h"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["finalAction"] == "NEUTRAL"
    assert body["finalConfidence"] == 0.0
    assert body["abstained"] is True
    assert body["verdicts"] == []
    assert any("candles" in reason for reason in body["abstainReasons"])
    assert body["context"]["canRun"] is False
    mock_ai_router.evaluate_opportunity.assert_not_called()


def test_stale_market_data_never_reaches_a_provider(client, mock_ai_router, crud_mocks) -> None:
    """A stale series is refused exactly like a missing one."""
    stale = _NOW - timedelta(days=3)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=stale), stale),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, _NOW),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {"symbol": "BTC/USD", "timeframe": "1h", "maxContextAgeS": 3600},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["finalAction"] == "NEUTRAL"
    assert body["abstained"] is True
    assert "candles" in body["context"]["stale"]
    mock_ai_router.evaluate_opportunity.assert_not_called()


def test_missing_risk_limits_clamp_the_consensus(client, mock_ai_router, crud_mocks) -> None:
    """Roles may answer, but a BUY without risk limits is not executable."""
    now = datetime.now(timezone.utc)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(client, mock_ai_router, {"symbol": "BTC/USD", "timeframe": "1h"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["finalAction"] == "NEUTRAL"
    assert body["finalConfidence"] == 0.0
    assert body["abstained"] is True
    assert any("risk_limits" in reason for reason in body["abstainReasons"])
    assert "Abstained" in body["reasoning"]
    mock_ai_router.evaluate_opportunity.assert_called_once()


def test_complete_context_keeps_an_executable_verdict(client, mock_ai_router, crud_mocks) -> None:
    """All inputs current: the provider's BUY survives."""
    now = datetime.now(timezone.utc)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {
                "symbol": "BTC/USD",
                "timeframe": "1h",
                "riskLimits": {"max_order_notional": 500.0},
            },
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["finalAction"] == "BUY"
    assert body["abstained"] is False
    assert body["abstainReasons"] == []
    assert body["context"]["executableReady"] is True
    assert body["context"]["marketSymbol"] == "BTCUSD"


def test_server_context_reaches_the_router(client, mock_ai_router, crud_mocks) -> None:
    """The assembled snapshot, not the request body, feeds the pipeline."""
    now = datetime.now(timezone.utc)
    candles = _candles(close_time=now)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(candles, now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 42.0}, now),
        ),
    ):
        _post_evaluate(
            client,
            mock_ai_router,
            {
                "symbol": "BTC/USD",
                "timeframe": "1h",
                "riskLimits": {"max_order_notional": 500.0},
                "candles": [{"close": 1.0}],
            },
        )

    call_kwargs = mock_ai_router.evaluate_opportunity.call_args.kwargs
    assert call_kwargs["candles"] == candles
    assert call_kwargs["portfolio"] == {"total_equity": 42.0}


def test_client_indicators_are_not_forwarded_with_a_server_context(client, mock_ai_router, crud_mocks) -> None:
    """Indicators have no authoritative source, so they may not slip past it.

    ``buildContext: true`` promises an evaluation built from verified evidence.
    Client-supplied indicators are neither replaced from a trusted source nor
    recorded in the snapshot, so they must not reach the roles at all.
    """
    now = datetime.now(timezone.utc)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {
                "symbol": "BTC/USD",
                "timeframe": "1h",
                "riskLimits": {"max_order_notional": 500.0},
                "indicators": {"rsi": 1.0},
            },
        )

    assert response.status_code == 200, response.text
    assert mock_ai_router.evaluate_opportunity.call_args.kwargs["indicators"] is None


def test_client_indicators_survive_the_legacy_path(client, mock_ai_router, crud_mocks) -> None:
    """With assembly disabled the pass-through contract still forwards them."""
    response = _post_evaluate(
        client,
        mock_ai_router,
        {
            "symbol": "BTC/USD",
            "timeframe": "1h",
            "buildContext": False,
            "indicators": {"rsi": 1.0},
        },
    )

    assert response.status_code == 200, response.text
    assert mock_ai_router.evaluate_opportunity.call_args.kwargs["indicators"] == {"rsi": 1.0}


def test_freshness_budget_is_server_capped(client, mock_ai_router, crud_mocks) -> None:
    """A caller cannot widen the freshness window until stale data looks fresh."""
    response = _post_evaluate(
        client,
        mock_ai_router,
        {"symbol": "BTC/USD", "timeframe": "1h", "maxContextAgeS": 1000000000000},
    )

    assert response.status_code == 422, response.text
    assert mock_ai_router.evaluate_opportunity.await_count == 0


def test_legacy_path_without_context_build_is_unchanged(client, mock_ai_router, crud_mocks) -> None:
    """Explicit opt-out keeps the old contract and reports no snapshot."""
    response = _post_evaluate(
        client,
        mock_ai_router,
        {
            "symbol": "BTC/USD",
            "timeframe": "1h",
            "buildContext": False,
            "riskLimits": {"max_order_notional": 500.0},
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["finalAction"] == "BUY"
    assert body["context"] is None
    assert body["abstained"] is False


def test_role_failures_are_reported(client, mock_ai_router, crud_mocks) -> None:
    """A failed role is visible in the response instead of vanishing."""
    now = datetime.now(timezone.utc)
    mock_ai_router.get_usage_log.return_value = [
        Mock(
            role=RoleName.SCREENER,
            provider=ProviderName.DEEPSEEK,
            model="deepseek-chat",
            tokens_in=10,
            tokens_out=5,
            cost_usd=0.0,
            latency_ms=10.0,
            symbol="BTCUSD",
            success=False,
            error="timeout",
        )
    ]
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {
                "symbol": "BTC/USD",
                "timeframe": "1h",
                "riskLimits": {"max_order_notional": 500.0},
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["roleFailures"] == [
        {
            "role": "screener",
            "provider": "deepseek",
            "model": "deepseek-chat",
            "error": "timeout",
        }
    ]


# ---------------------------------------------------------------------------
# Closed-candle guard - the store has no closed-candle guarantee
# ---------------------------------------------------------------------------


class _FakeResult:
    """Minimal stand-in for a SQLAlchemy result with mapping rows."""

    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    """Records the statement and parameters it is asked to execute."""

    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = rows or []
        self.statement = ""
        self.params: dict = {}

    async def execute(self, statement, params):  # noqa: ANN001 - mirrors AsyncSession.execute
        self.statement = str(statement)
        self.params = dict(params)
        return _FakeResult(self._rows)


@pytest.mark.asyncio
async def test_market_query_excludes_unclosed_candles() -> None:
    """The forming bar must not be selected, or it can support a verdict.

    The candle write path persists whatever it is handed, so nothing stops the
    store from holding the current unfinished candle. Selecting it would either
    mark the series stale (its close time lies ahead) or, inside the clock-skew
    tolerance, let an unfinished bar count as evidence.
    """
    from api.routes import ai as ai_routes

    session = _FakeSession()
    candles, as_of = await ai_routes._load_market_context(session, exchange="bitfinex", symbol="BTCUSD", timeframe="1h")

    assert candles == []
    assert as_of is None
    assert "close_time <=" in session.statement
    bound = session.params["closed_before"]
    assert bound.tzinfo is None, "candles.close_time is a naive UTC TIMESTAMP"
    age = (datetime.now(timezone.utc).replace(tzinfo=None) - bound).total_seconds()
    assert -1 <= age < 60, f"closed_before bound is {age}s from now"


# ---------------------------------------------------------------------------
# Audit trail - the snapshot must survive the HTTP response
# ---------------------------------------------------------------------------


def _logged_snapshot(log_mock) -> dict:
    """Extract the embedded context snapshot from the persisted reasoning."""
    reasoning = log_mock.call_args.kwargs["reasoning"]
    assert "Context snapshot:" in reasoning
    return json.loads(reasoning.split("Context snapshot: ", 1)[1])


def test_abstention_persists_the_context_snapshot(client, mock_ai_router, crud_mocks) -> None:
    """An abstention must leave the evidence behind, not only in the response."""
    with (
        patch("api.routes.ai._load_market_context", new_callable=AsyncMock, return_value=([], None)),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, _NOW),
        ),
    ):
        response = _post_evaluate(client, mock_ai_router, {"symbol": "BTC/USD", "timeframe": "1h"})

    assert response.status_code == 200, response.text
    payload = _logged_snapshot(crud_mocks)
    snapshot = payload["snapshot"]
    assert snapshot["version"] == CONTEXT_VERSION
    assert snapshot["canRun"] is False
    assert "candles" in snapshot["missing"]


def test_evaluated_decision_persists_the_context_snapshot(client, mock_ai_router, crud_mocks) -> None:
    """The evaluated path needs the same audit metadata as the abstention path."""
    now = datetime.now(timezone.utc)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {"symbol": "BTC/USD", "timeframe": "1h", "riskLimits": {"max_order_notional": 500.0}},
        )

    assert response.status_code == 200, response.text
    assert _logged_snapshot(crud_mocks)["snapshot"]["executableReady"] is True


def test_legacy_path_persists_no_snapshot(client, mock_ai_router, crud_mocks) -> None:
    """With assembly disabled there is no snapshot, so none may be recorded."""
    response = _post_evaluate(client, mock_ai_router, {"symbol": "BTC/USD", "timeframe": "1h", "buildContext": False})

    assert response.status_code == 200, response.text
    assert "Context snapshot:" not in crud_mocks.call_args.kwargs["reasoning"]


# ---------------------------------------------------------------------------
# An absent value is not evidence
# ---------------------------------------------------------------------------


def test_risk_limits_containing_only_nulls_are_missing() -> None:
    """A limit that is None carries no limit, so it cannot enable a verdict."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1000.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": None},
    )

    assert context.can_run is True
    assert context.executable_ready is False
    assert "risk_limits" in context.missing


def test_portfolio_containing_only_nulls_is_missing() -> None:
    """The same rule applies to the portfolio snapshot."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": None, "available_balance": None},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": 500.0},
    )

    assert context.executable_ready is False
    assert "portfolio" in context.missing


def test_zero_limit_still_counts_as_evidence() -> None:
    """Zero is a real limit (it blocks every order); only an absent value is missing."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1000.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": 0.0},
    )

    assert context.executable_ready is True


def test_persisted_audit_records_the_evaluated_values(client, mock_ai_router, crud_mocks) -> None:
    """Metadata alone cannot answer "which cap"; the values have to be recorded.

    Risk limits arrive only in the request, so a cap that moved from 500 to
    100000 would otherwise leave no trace an audit could find.
    """
    now = datetime.now(timezone.utc)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {"symbol": "BTC/USD", "timeframe": "1h", "riskLimits": {"max_order_notional": 500.0}},
        )

    assert response.status_code == 200, response.text
    evidence = _logged_snapshot(crud_mocks)["evidence"]
    assert evidence["risk_limits"] == {"max_order_notional": 500.0}
    assert evidence["portfolio"]["total_equity"] == 1000.0
    # The series is summarized rather than stored bar by bar.
    assert evidence["candles"]["count"] == 3
    assert evidence["candles"]["last_close"] is not None
    assert "first_close_time" in evidence["candles"]


# ---------------------------------------------------------------------------
# Only a usable number is a usable cap
# ---------------------------------------------------------------------------


def test_non_numeric_risk_limits_are_not_evidence() -> None:
    """ "not configured" is a string, not a cap: it must not enable a verdict."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1000.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": "not configured"},
    )

    assert context.can_run is True
    assert context.executable_ready is False
    assert "risk_limits" in context.missing


def test_non_finite_risk_limits_are_not_evidence() -> None:
    """NaN and infinity are numbers by type and useless as caps."""
    for value in (float("nan"), float("inf")):
        context = build_evaluation_context(
            symbol="BTC/USD",
            timeframe="1h",
            now=_NOW,
            candles=_candles(),
            candles_as_of=_NOW,
            portfolio={"total_equity": 1000.0},
            portfolio_as_of=_NOW,
            risk_limits={"max_order_notional": value},
        )
        assert context.executable_ready is False, value


def test_boolean_risk_limits_are_not_evidence() -> None:
    """``True`` is an ``int`` in Python but never a limit."""
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1000.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": True},
    )

    assert context.executable_ready is False


def test_huge_integer_limit_abstains_instead_of_erroring(client, mock_ai_router, crud_mocks) -> None:
    """A JSON integer can be arbitrarily long; the API must abstain, not 500.

    ``float()`` raises ``OverflowError`` on a 401-digit integer, and that used to
    escape context assembly as an HTTP 500 instead of classifying the unusable
    cap as missing evidence.
    """
    now = datetime.now(timezone.utc)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {"symbol": "BTC/USD", "timeframe": "1h", "riskLimits": {"max_order_notional": 10**400}},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["finalAction"] == "NEUTRAL"
    assert body["abstained"] is True
    assert any("risk_limits" in reason for reason in body["abstainReasons"])
    mock_ai_router.evaluate_opportunity.assert_called_once()


def test_unrecognised_numeric_keys_are_not_limits() -> None:
    """A stray numeric key must not stand in for a cap.

    ``{"max_order_notional": null, "version": 2}`` would otherwise satisfy the
    gate on a schema version and keep a provider BUY executable.
    """
    context = build_evaluation_context(
        symbol="BTC/USD",
        timeframe="1h",
        now=_NOW,
        candles=_candles(),
        candles_as_of=_NOW,
        portfolio={"total_equity": 1000.0},
        portfolio_as_of=_NOW,
        risk_limits={"max_order_notional": None, "version": 2},
    )

    assert context.can_run is True
    assert context.executable_ready is False
    assert "risk_limits" in context.missing


def test_recognised_cap_names_still_count() -> None:
    """Every name the risk layer reads must satisfy the gate."""
    from core.ai.context import RISK_LIMIT_KEYS

    for key in ("max_risk_per_trade_pct", "max_positions", "max_exposure_pct"):
        assert key in RISK_LIMIT_KEYS
        context = build_evaluation_context(
            symbol="BTC/USD",
            timeframe="1h",
            now=_NOW,
            candles=_candles(),
            candles_as_of=_NOW,
            portfolio={"total_equity": 1000.0},
            portfolio_as_of=_NOW,
            risk_limits={key: 1},
        )
        assert context.executable_ready is True, key


def test_unknown_limits_abstain_at_the_http_boundary(client, mock_ai_router, crud_mocks) -> None:
    """HTTP regression for the gate above."""
    now = datetime.now(timezone.utc)
    with (
        patch(
            "api.routes.ai._load_market_context",
            new_callable=AsyncMock,
            return_value=(_candles(close_time=now), now),
        ),
        patch(
            "api.routes.ai._load_portfolio_context",
            new_callable=AsyncMock,
            return_value=({"total_equity": 1000.0}, now),
        ),
    ):
        response = _post_evaluate(
            client,
            mock_ai_router,
            {
                "symbol": "BTC/USD",
                "timeframe": "1h",
                "riskLimits": {"max_order_notional": None, "version": 2},
            },
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["finalAction"] == "NEUTRAL"
    assert body["abstained"] is True
    assert any("risk_limits" in reason for reason in body["abstainReasons"])
