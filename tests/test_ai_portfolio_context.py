"""Tests for the AI portfolio context loader (issues #511, #517)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from api.routes.ai import _load_portfolio_context
from core.ai.roles.base import format_portfolio_state
from core.ai.roles.strategist import StrategistRole


def _mock_db(row: dict | None) -> AsyncMock:
    mapping = MagicMock()
    mapping.first.return_value = row
    result = MagicMock()
    result.mappings.return_value = mapping
    db = AsyncMock()
    db.execute.return_value = result
    return db


def _snapshot_row() -> dict:
    return {
        "total_equity": 50000.0,
        "cash_balance": 30000.0,
        "position_value": 20000.0,
        "unrealized_pnl": 1500.0,
        "realized_pnl": 500.0,
        "total_pnl": 2000.0,
        "quote_currency": "USDT",
        "timestamp": datetime(2026, 12, 16, 12, 0, 0),
    }


@pytest.mark.asyncio
async def test_load_portfolio_context_reads_the_migration_005_shape() -> None:
    """The loader queries the account-wide shape and maps it to the role payload."""
    db = _mock_db(_snapshot_row())

    portfolio, as_of = await _load_portfolio_context(db)

    sql = str(db.execute.await_args.args[0])
    assert "total_equity" in sql
    assert "position_value" in sql
    assert "timestamp" in sql
    assert "total_value" not in sql
    assert "exchange" not in sql
    assert portfolio == {
        "total_equity": 50000.0,
        "available_balance": 30000.0,
        "position_value": 20000.0,
        "unrealized_pnl": 1500.0,
        "realized_pnl": 500.0,
        "total_pnl": 2000.0,
        "quote_currency": "USDT",
    }
    assert as_of == datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_loaded_portfolio_is_what_the_strategist_reads() -> None:
    """The strategist's hard risk check sees real equity and balance (issue #517)."""
    db = _mock_db(_snapshot_row())
    portfolio, _ = await _load_portfolio_context(db)

    state = format_portfolio_state([], portfolio["total_equity"], portfolio["available_balance"])
    assert state["total_equity"] == 50000.0
    assert state["available_balance"] == 30000.0

    strategist = StrategistRole()
    should_veto, reason = strategist._check_risk_limits(
        {"size": 200.0, "entry_price": 100.0, "stop_loss": 90.0},
        state,
        {"max_risk_per_trade_pct": 0.02},
    )

    assert should_veto
    assert "exceeds limit" in reason


@pytest.mark.asyncio
async def test_load_portfolio_context_without_rows_returns_empty() -> None:
    db = _mock_db(None)

    portfolio, as_of = await _load_portfolio_context(db)

    assert portfolio == {}
    assert as_of is None
