"""Smoke/E2E tests for AI API endpoints.

Contract tests to ensure API changes don't silently break the frontend.
Tests validate status codes and response schemas without calling real providers.

Part of issue #205 - Multi-Brain AI implementation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi.testclient import TestClient

from core.ai.types import ConsensusDecision, ProviderName, RoleName, RoleVerdict

# Budget status that allows evaluation (not exceeded)
_BUDGET_OK = {
    "exceeded": False,
    "daily_exceeded": False,
    "monthly_exceeded": False,
    "daily_limit": 10.0,
    "monthly_limit": 100.0,
    "daily_spent": 0.0,
    "monthly_spent": 0.0,
}


@pytest.fixture(autouse=True)
def _mock_budget_check():
    """Auto-mock budget check so evaluate tests don't need a real DB."""
    with patch(
        "api.routes.ai.ai_crud.check_budget_exceeded",
        new_callable=AsyncMock,
        return_value=_BUDGET_OK,
    ):
        yield


@pytest.fixture(autouse=True)
def _executable_context():
    """Serve an executable context snapshot (issue #432).

    Since #432 the server assembles the evaluation context itself and clamps
    the consensus to NEUTRAL when it is missing or stale. These contract tests
    are about the pass-through contract of an evaluation that *does* have its
    evidence, so the assembly is stubbed here. The fail-closed behaviour has
    its own suite: tests/test_ai_evaluation_context.py.
    """
    from core.ai.context import build_evaluation_context

    now = datetime.now(timezone.utc)
    snapshot = build_evaluation_context(
        symbol="BTCUSD",
        timeframe="1h",
        now=now,
        candles=[{"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10.0}],
        candles_as_of=now,
        portfolio={"total_equity": 10000.0},
        portfolio_as_of=now,
        risk_limits={"max_order_notional": 1000.0},
    )

    with patch(
        "api.routes.ai._build_evaluation_context",
        new_callable=AsyncMock,
        return_value=snapshot,
    ):
        yield snapshot


@pytest.fixture
def client():
    """Create a test client for AI API endpoints."""
    from api.main import app

    # Disable raise_server_exceptions so we can test error responses
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def mock_ai_router():
    """Mock LLMRouter that returns deterministic responses without calling real providers."""
    router = Mock()

    # Create a mock evaluate_opportunity method that returns a deterministic ConsensusDecision
    async def mock_evaluate(symbol, timeframe, **kwargs):
        """Return a mock ConsensusDecision with realistic structure."""
        return ConsensusDecision(
            final_action="BUY",
            final_confidence=0.75,
            reasoning="Mock evaluation: Technical indicators show bullish trend",
            verdicts=[
                RoleVerdict(
                    role=RoleName.SCREENER,
                    action="BUY",
                    confidence=0.8,
                    reasoning="Mock screener: Strong momentum signals",
                    metrics={"rsi": 65, "macd": "bullish"},
                ),
                RoleVerdict(
                    role=RoleName.TACTICAL,
                    action="BUY",
                    confidence=0.7,
                    reasoning="Mock tactical: Entry point confirmed",
                    metrics={"support": 40000, "resistance": 45000},
                ),
            ],
            vetoed_by=None,
            total_cost_usd=0.034,
            total_latency_ms=250.5,
        )

    router.evaluate_opportunity = AsyncMock(side_effect=mock_evaluate)

    # Mock usage log
    router.get_usage_log.return_value = [
        Mock(
            role=RoleName.SCREENER,
            provider=ProviderName.DEEPSEEK,
            model="deepseek-chat",
            tokens_in=1500,
            tokens_out=300,
            cost_usd=0.017,
            latency_ms=120.0,
            symbol="BTCUSD",
            success=True,
        ),
        Mock(
            role=RoleName.TACTICAL,
            provider=ProviderName.OPENAI,
            model="gpt-4o-mini",
            tokens_in=1600,
            tokens_out=320,
            cost_usd=0.017,
            latency_ms=130.5,
            symbol="BTCUSD",
            success=True,
        ),
    ]
    router.clear_usage_log.return_value = None

    return router


@pytest.fixture
def ai_crud_mocks():
    """Mock database session factory and AI CRUD functions.

    Returns:
        tuple: (mock_session_factory, mock_log_decision, mock_usage_summary)
    """
    # Create async context manager mock
    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)

    # Mock decision logging
    async def mock_log_decision(**kwargs):
        """Return a mock logged decision."""
        return Mock(
            symbol=kwargs.get("symbol", "BTCUSD"),
            timeframe=kwargs.get("timeframe", "1h"),
            final_action=kwargs.get("final_action", "BUY"),
            final_confidence=kwargs.get("final_confidence", 0.75),
            created_at=datetime.now(timezone.utc),
        )

    # Mock usage summary
    async def mock_usage_summary(db, start_date, end_date):
        """Return a mock usage summary."""
        return {
            "total_requests": 42,
            "total_cost_usd": 1.25,
            "total_tokens_in": 50000,
            "total_tokens_out": 10000,
            "by_role": {
                "screener": {
                    "cost_usd": 0.5,
                    "requests": 20,
                    "avg_latency_ms": 120.0,
                },
                "tactical": {
                    "cost_usd": 0.75,
                    "requests": 22,
                    "avg_latency_ms": 130.0,
                },
            },
            "by_provider": {
                "deepseek": {
                    "cost_usd": 0.6,
                    "requests": 25,
                },
                "openai": {
                    "cost_usd": 0.65,
                    "requests": 17,
                },
            },
        }

    # Create mock session factory
    def mock_session_factory():
        """Return the mock session."""
        return session

    return mock_session_factory, mock_log_decision, mock_usage_summary


# =============================================================================
# POST /api/ai/evaluate - Happy Path
# =============================================================================


def test_evaluate_happy_path_returns_200(client, mock_ai_router, ai_crud_mocks):
    """Test POST /api/ai/evaluate returns 200 with valid request."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                response = client.post(
                    "/api/ai/evaluate",
                    json={
                        "symbol": "BTCUSD",
                        "timeframe": "1h",
                    },
                )

    assert response.status_code == 200, f"Expected 200 but got {response.status_code}: {response.text}"


def test_evaluate_response_schema(client, mock_ai_router, ai_crud_mocks):
    """Test POST /api/ai/evaluate returns correct response schema."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                response = client.post(
                    "/api/ai/evaluate",
                    json={
                        "symbol": "BTCUSD",
                        "timeframe": "1h",
                    },
                )

    assert response.status_code == 200
    data = response.json()

    # Validate top-level schema
    assert "symbol" in data, "Response missing 'symbol'"
    assert "timeframe" in data, "Response missing 'timeframe'"
    assert "finalAction" in data, "Response missing 'finalAction'"
    assert "finalConfidence" in data, "Response missing 'finalConfidence'"
    assert "reasoning" in data, "Response missing 'reasoning'"
    assert "verdicts" in data, "Response missing 'verdicts'"
    assert "vetoedBy" in data, "Response missing 'vetoedBy' (optional field, may be null)"
    assert "totalCostUsd" in data, "Response missing 'totalCostUsd'"
    assert "totalLatencyMs" in data, "Response missing 'totalLatencyMs'"
    assert "createdAt" in data, "Response missing 'createdAt'"

    # Validate data types
    assert data["symbol"] == "BTCUSD"
    assert data["timeframe"] == "1h"
    assert data["finalAction"] in ["BUY", "SELL", "HOLD", "NEUTRAL"]
    assert isinstance(data["finalConfidence"], (int, float))
    assert 0.0 <= data["finalConfidence"] <= 1.0
    assert isinstance(data["reasoning"], str)
    assert isinstance(data["verdicts"], list)
    assert len(data["verdicts"]) > 0
    assert isinstance(data["totalCostUsd"], (int, float))
    assert isinstance(data["totalLatencyMs"], (int, float))

    # Validate verdict structure
    verdict = data["verdicts"][0]
    assert "role" in verdict
    assert "action" in verdict
    assert "confidence" in verdict
    assert "reasoning" in verdict


def test_evaluate_with_roles_filter(client, mock_ai_router, ai_crud_mocks):
    """Test POST /api/ai/evaluate accepts roles filter."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                response = client.post(
                    "/api/ai/evaluate",
                    json={
                        "symbol": "ETHUSDT",
                        "timeframe": "4h",
                        "roles": ["screener", "tactical"],
                    },
                )

    assert response.status_code == 200
    data = response.json()
    assert data["symbol"] == "ETHUSDT"
    assert data["timeframe"] == "4h"

    # Verify router was called with correct roles
    mock_ai_router.evaluate_opportunity.assert_called_once()
    call_kwargs = mock_ai_router.evaluate_opportunity.call_args.kwargs
    assert call_kwargs["symbol"] == "ETHUSDT"
    assert call_kwargs["timeframe"] == "4h"
    assert call_kwargs["roles"] == [RoleName.SCREENER, RoleName.TACTICAL]


def test_evaluate_with_context_data(client, mock_ai_router, ai_crud_mocks):
    """Caller-supplied context still reaches the router when it opts out of assembly.

    With ``buildContext: false`` the caller owns the snapshot; the server
    records ``context: null`` instead of vouching for data it never checked.
    """
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    request_payload = {
        "symbol": "BTCUSD",
        "timeframe": "1h",
        "buildContext": False,
        "candles": [{"open": 40000, "close": 40500, "high": 40600, "low": 39900}],
        "indicators": {"rsi": 65, "macd": "bullish"},
        "portfolio": {"btc_balance": 0.5, "usd_balance": 10000},
        "risk_limits": {"max_position_size": 5000},
    }

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                response = client.post("/api/ai/evaluate", json=request_payload)

    assert response.status_code == 200

    # Verify router received all context data
    call_kwargs = mock_ai_router.evaluate_opportunity.call_args.kwargs
    assert call_kwargs["candles"] == request_payload["candles"]
    assert call_kwargs["indicators"] == request_payload["indicators"]
    assert call_kwargs["portfolio"] == request_payload["portfolio"]
    assert call_kwargs["risk_limits"] == request_payload["risk_limits"]


def test_evaluate_passes_positions_and_proposed_trade(client, mock_ai_router, ai_crud_mocks):
    """Caller-supplied positions and trade reach the router even with server context (#520)."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    positions = [
        {
            "symbol": "BTCUSD",
            "side": "long",
            "quantity": 0.01,
            "avg_entry_price": 50000.0,
            "unrealized_pnl": 0.0,
            "notional": 500.0,
        }
    ]
    proposed_trade = {"size": 2.0, "entry_price": 50000.0, "stop_loss": 49000.0}
    request_payload = {
        "symbol": "BTCUSD",
        "timeframe": "1h",
        "riskLimits": {"max_risk_per_trade_pct": 0.01},
        "positions": positions,
        "proposedTrade": proposed_trade,
    }

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                response = client.post("/api/ai/evaluate", json=request_payload)

    assert response.status_code == 200
    call_kwargs = mock_ai_router.evaluate_opportunity.call_args.kwargs
    assert call_kwargs["positions"] == positions
    assert call_kwargs["proposed_trade"] == proposed_trade


def test_evaluate_single_passes_positions_and_proposed_trade(client, mock_ai_router, ai_crud_mocks):
    """The single-role route forwards the trade proposal too (#520)."""
    mock_session_factory, _, _ = ai_crud_mocks

    positions = [{"symbol": "BTCUSD", "side": "long", "quantity": 0.01, "notional": 500.0}]
    proposed_trade = {"size": 2.0, "entry_price": 50000.0, "stop_loss": 49000.0}
    request_payload = {
        "symbol": "BTCUSD",
        "timeframe": "1h",
        "roles": ["tactical"],
        "positions": positions,
        "proposedTrade": proposed_trade,
    }

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            response = client.post("/api/ai/evaluate/single", json=request_payload)

    assert response.status_code == 200
    call_kwargs = mock_ai_router.evaluate_opportunity.call_args.kwargs
    assert call_kwargs["positions"] == positions
    assert call_kwargs["proposed_trade"] == proposed_trade
    assert call_kwargs["roles"] == [RoleName.TACTICAL]


def _strategist_request(**overrides):
    payload = {
        "symbol": "BTCUSD",
        "timeframe": "1h",
        "buildContext": False,
        "roles": ["strategist"],
        "portfolio": {"total_equity": 10000.0, "available_balance": 10000.0},
        "riskLimits": {},
        "positions": [],
        "proposedTrade": {},
    }
    payload.update(overrides)
    return payload


def _post_with_real_strategist(client, mock_session_factory, mock_log_decision, payload):
    """POST /evaluate with the real LLMRouter and StrategistRole, only externals mocked."""
    from core.ai.consensus import ConsensusEngine
    from core.ai.roles.base import RoleRegistry
    from core.ai.roles.strategist import DEFAULT_STRATEGIST_CONFIG, StrategistRole
    from core.ai.router import LLMRouter

    original_roles = RoleRegistry._roles.copy()
    RoleRegistry.clear()
    RoleRegistry.register(StrategistRole(DEFAULT_STRATEGIST_CONFIG))
    try:
        router = LLMRouter(consensus_engine=ConsensusEngine(), min_roles_required=1)
        with patch("api.routes.ai._get_router", return_value=router):
            with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
                with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                    with patch(
                        "core.ai.prompts.registry.PromptRegistry.get_active",
                        return_value=Mock(content="test"),
                    ):
                        return client.post("/api/ai/evaluate", json=payload)
    finally:
        RoleRegistry.clear()
        for role in original_roles.values():
            RoleRegistry.register(role)


def test_evaluate_surfaces_strategist_veto_on_max_positions(client, ai_crud_mocks):
    """A position at the max-positions limit yields a hard VETO through the HTTP route (#520)."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks
    payload = _strategist_request(
        riskLimits={"max_positions": 1},
        positions=[{"symbol": "BTCUSD", "side": "long", "quantity": 0.01, "notional": 500.0}],
    )

    response = _post_with_real_strategist(client, mock_session_factory, mock_log_decision, payload)

    assert response.status_code == 200
    data = response.json()
    assert data["vetoedBy"] == "strategist"
    assert data["verdicts"][0]["action"] == "VETO"
    assert "Max positions limit reached: 1/1" in data["reasoning"]
    assert data["finalAction"] == "NEUTRAL"


def test_evaluate_surfaces_strategist_veto_on_trade_risk(client, ai_crud_mocks):
    """An over-limit proposed trade yields a hard VETO through the HTTP route (#520)."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks
    payload = _strategist_request(
        riskLimits={"max_risk_per_trade_pct": 0.01},
        proposedTrade={"size": 2.0, "entry_price": 50000.0, "stop_loss": 49000.0},
    )

    response = _post_with_real_strategist(client, mock_session_factory, mock_log_decision, payload)

    assert response.status_code == 200
    data = response.json()
    assert data["vetoedBy"] == "strategist"
    assert data["verdicts"][0]["action"] == "VETO"
    assert "Trade risk 20.00% exceeds limit 1.00%" in data["reasoning"]
    assert data["finalAction"] == "NEUTRAL"


def test_evaluate_rejects_malformed_trade_proposal(client):
    """Malformed numeric trade fields are a 422, not a crashed strategist role (#520 review)."""
    payload = _strategist_request(
        proposedTrade={"size": "2.0", "entry_price": 50000.0, "stop_loss": 49000.0},
    )

    response = client.post("/api/ai/evaluate", json=payload)

    assert response.status_code == 422
    assert "proposedTrade.size must be a finite number" in response.text


def test_evaluate_rejects_malformed_position_numeric_fields(client):
    payload = _strategist_request(positions=[{"symbol": "BTCUSD", "notional": None}])

    response = client.post("/api/ai/evaluate", json=payload)

    assert response.status_code == 422
    assert "positions[0].notional must be a finite number" in response.text

    payload = _strategist_request(positions=[{"symbol": "BTCUSD", "quantity": True}])
    response = client.post("/api/ai/evaluate", json=payload)
    assert response.status_code == 422


def test_evaluate_rejects_overflowing_integer_numerics(client):
    """A JSON integer too large for float is a 422, not an OverflowError 500 (#520 review)."""
    payload = _strategist_request(proposedTrade={"size": 10**400})
    response = client.post("/api/ai/evaluate", json=payload)
    assert response.status_code == 422
    assert "proposedTrade.size must be a finite number" in response.text

    payload = _strategist_request(positions=[{"symbol": "BTCUSD", "notional": 10**400}])
    response = client.post("/api/ai/evaluate", json=payload)
    assert response.status_code == 422
    assert "positions[0].notional must be a finite number" in response.text


# =============================================================================
# POST /api/ai/evaluate - Error Cases
# =============================================================================


def test_evaluate_missing_symbol_returns_422(client):
    """Test POST /api/ai/evaluate returns 422 when symbol is missing."""
    response = client.post(
        "/api/ai/evaluate",
        json={
            "timeframe": "1h",
        },
    )

    assert response.status_code == 422, f"Expected 422 but got {response.status_code}: {response.text}"


def test_evaluate_invalid_role_returns_400(client, mock_ai_router, ai_crud_mocks):
    """Test POST /api/ai/evaluate returns 400 for invalid role names."""
    mock_session_factory, _, _ = ai_crud_mocks

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            response = client.post(
                "/api/ai/evaluate",
                json={
                    "symbol": "BTCUSD",
                    "timeframe": "1h",
                    "roles": ["screener", "invalid_role", "tactical"],
                },
            )

    assert response.status_code == 400, f"Expected 400 but got {response.status_code}: {response.text}"
    data = response.json()
    assert "detail" in data
    assert "invalid" in data["detail"].lower() or "role" in data["detail"].lower()


def test_evaluate_handles_router_failure_gracefully(client, ai_crud_mocks):
    """Test POST /api/ai/evaluate handles router failures gracefully.

    When the router raises an exception, FastAPI's default error handler
    will catch it and return a 500 Internal Server Error.
    """
    mock_session_factory, _, _ = ai_crud_mocks

    mock_router = Mock()
    mock_router.evaluate_opportunity = AsyncMock(side_effect=Exception("Provider timeout"))

    with patch("api.routes.ai._get_router", return_value=mock_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            response = client.post(
                "/api/ai/evaluate",
                json={
                    "symbol": "BTCUSD",
                    "timeframe": "1h",
                },
            )

    # FastAPI will catch the exception and return 500
    # (The endpoint itself doesn't have specific error handling for router failures)
    assert response.status_code == 500, f"Expected 500 but got {response.status_code}: {response.text}"


# =============================================================================
# GET /api/ai/usage - Happy Path
# =============================================================================


def test_usage_summary_returns_200(client, ai_crud_mocks):
    """Test GET /api/ai/usage returns 200 with valid response."""
    mock_session_factory, _, mock_usage_summary = ai_crud_mocks

    with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
        with patch("api.routes.ai.ai_crud.get_usage_summary", side_effect=mock_usage_summary):
            response = client.get("/api/ai/usage")

    assert response.status_code == 200, f"Expected 200 but got {response.status_code}: {response.text}"


def test_usage_summary_response_schema(client, ai_crud_mocks):
    """Test GET /api/ai/usage returns correct response schema."""
    mock_session_factory, _, mock_usage_summary = ai_crud_mocks

    with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
        with patch("api.routes.ai.ai_crud.get_usage_summary", side_effect=mock_usage_summary):
            response = client.get("/api/ai/usage")

    assert response.status_code == 200
    data = response.json()

    # Validate top-level schema
    assert "totalRequests" in data, "Response missing 'totalRequests'"
    assert "totalCostUsd" in data, "Response missing 'totalCostUsd'"
    assert "totalTokensIn" in data, "Response missing 'totalTokensIn'"
    assert "totalTokensOut" in data, "Response missing 'totalTokensOut'"
    assert "byRole" in data, "Response missing 'byRole'"
    assert "byProvider" in data, "Response missing 'byProvider'"

    # Validate data types
    assert isinstance(data["totalRequests"], int)
    assert isinstance(data["totalCostUsd"], (int, float))
    assert isinstance(data["totalTokensIn"], int)
    assert isinstance(data["totalTokensOut"], int)
    assert isinstance(data["byRole"], dict)
    assert isinstance(data["byProvider"], dict)

    # Validate byRole structure (includes avgLatencyMs)
    if data["byRole"]:
        first_role = list(data["byRole"].values())[0]
        assert "cost" in first_role
        assert "requests" in first_role
        assert "avgLatencyMs" in first_role
        assert isinstance(first_role["cost"], (int, float))
        assert isinstance(first_role["requests"], int)
        assert isinstance(first_role["avgLatencyMs"], (int, float))

    # Validate byProvider structure (no avgLatencyMs in provider stats)
    if data["byProvider"]:
        first_provider = list(data["byProvider"].values())[0]
        assert "cost" in first_provider
        assert "requests" in first_provider
        assert isinstance(first_provider["cost"], (int, float))
        assert isinstance(first_provider["requests"], int)


def test_usage_summary_with_date_range(client, ai_crud_mocks):
    """Test GET /api/ai/usage accepts date range parameters."""
    mock_session_factory, _, mock_usage_summary = ai_crud_mocks

    with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
        with patch("api.routes.ai.ai_crud.get_usage_summary", side_effect=mock_usage_summary) as mock_summary:
            response = client.get(
                "/api/ai/usage",
                params={
                    "start_date": "2026-01-01T00:00:00Z",
                    "end_date": "2026-02-01T00:00:00Z",
                },
            )

    assert response.status_code == 200

    # Verify the CRUD function was called with parsed datetime objects
    mock_summary.assert_called_once()
    call_kwargs = mock_summary.call_args.kwargs
    assert "start_date" in call_kwargs
    assert "end_date" in call_kwargs
    assert isinstance(call_kwargs["start_date"], datetime)
    assert isinstance(call_kwargs["end_date"], datetime)


def test_usage_summary_defaults_to_30_days(client, ai_crud_mocks):
    """Test GET /api/ai/usage defaults to 30-day range when no params provided."""
    mock_session_factory, _, mock_usage_summary = ai_crud_mocks

    with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
        with patch("api.routes.ai.ai_crud.get_usage_summary", side_effect=mock_usage_summary) as mock_summary:
            response = client.get("/api/ai/usage")

    assert response.status_code == 200

    # Verify default date range was applied
    mock_summary.assert_called_once()
    call_kwargs = mock_summary.call_args.kwargs
    assert "start_date" in call_kwargs
    assert "end_date" in call_kwargs

    # Verify it's approximately 30 days (use total_seconds for robustness in CI)
    time_range = call_kwargs["end_date"] - call_kwargs["start_date"]
    days = time_range.total_seconds() / 86400
    assert 28 <= days <= 32, f"Expected ~30 day range but got {days:.1f} days"


# =============================================================================
# Determinism and No External Network Calls
# =============================================================================


def test_evaluate_does_not_call_real_providers(client, mock_ai_router, ai_crud_mocks):
    """Test that /api/ai/evaluate does not make real provider API calls."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    # Use mocks and verify no real HTTP clients are created
    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                # This should complete quickly without network calls
                response = client.post(
                    "/api/ai/evaluate",
                    json={
                        "symbol": "BTCUSD",
                        "timeframe": "1h",
                    },
                )

    assert response.status_code == 200

    # Verify mock was called (not real provider)
    mock_ai_router.evaluate_opportunity.assert_called_once()


def test_multiple_evaluate_calls_are_deterministic(client, mock_ai_router, ai_crud_mocks):
    """Test that repeated calls to /api/ai/evaluate return consistent results."""
    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    with patch("api.routes.ai._get_router", return_value=mock_ai_router):
        with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
            with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                # Make two identical requests
                response1 = client.post(
                    "/api/ai/evaluate",
                    json={"symbol": "BTCUSD", "timeframe": "1h"},
                )
                response2 = client.post(
                    "/api/ai/evaluate",
                    json={"symbol": "BTCUSD", "timeframe": "1h"},
                )

    assert response1.status_code == 200
    assert response2.status_code == 200

    data1 = response1.json()
    data2 = response2.json()

    # Key fields should be consistent (excluding timestamps)
    assert data1["symbol"] == data2["symbol"]
    assert data1["timeframe"] == data2["timeframe"]
    assert data1["finalAction"] == data2["finalAction"]
    assert data1["finalConfidence"] == data2["finalConfidence"]
    assert len(data1["verdicts"]) == len(data2["verdicts"])

    # Verify the router was invoked for each request (no caching/skipping)
    assert mock_ai_router.evaluate_opportunity.call_count == 2


# =============================================================================
# Authentication Tests
# =============================================================================


def test_evaluate_requires_api_key_when_configured(client):
    """Test POST /api/ai/evaluate returns 401 when AI_API_KEY is set but not provided."""
    import os

    with patch.dict(os.environ, {"AI_API_KEY": "test-secret-key"}):
        response = client.post(
            "/api/ai/evaluate",
            json={"symbol": "BTCUSD", "timeframe": "1h"},
        )

    assert response.status_code == 401, f"Expected 401 but got {response.status_code}: {response.text}"
    data = response.json()
    assert "detail" in data
    assert "api key" in data["detail"].lower() or "invalid" in data["detail"].lower()


def test_evaluate_accepts_valid_api_key(client, mock_ai_router, ai_crud_mocks):
    """Test POST /api/ai/evaluate returns 200 when valid API key is provided."""
    import os

    mock_session_factory, mock_log_decision, _ = ai_crud_mocks

    with patch.dict(os.environ, {"AI_API_KEY": "test-secret-key"}):
        with patch("api.routes.ai._get_router", return_value=mock_ai_router):
            with patch("api.routes.ai._get_session_factory", return_value=mock_session_factory):
                with patch("api.routes.ai.ai_crud.log_decision_with_usage", side_effect=mock_log_decision):
                    response = client.post(
                        "/api/ai/evaluate",
                        json={"symbol": "BTCUSD", "timeframe": "1h"},
                        headers={"X-API-Key": "test-secret-key"},
                    )

    assert response.status_code == 200, f"Expected 200 but got {response.status_code}: {response.text}"


def test_usage_requires_api_key_when_configured(client):
    """Test GET /api/ai/usage returns 401 when AI_API_KEY is set but not provided."""
    import os

    with patch.dict(os.environ, {"AI_API_KEY": "test-secret-key"}):
        response = client.get("/api/ai/usage")

    assert response.status_code == 401, f"Expected 401 but got {response.status_code}: {response.text}"
    data = response.json()
    assert "detail" in data
    assert "api key" in data["detail"].lower() or "invalid" in data["detail"].lower()
