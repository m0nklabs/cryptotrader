"""Tests for the AI portfolio context loader (issue #511)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from api.routes.ai import _load_portfolio_context


def _mock_db(row: dict | None) -> AsyncMock:
    mapping = MagicMock()
    mapping.first.return_value = row
    result = MagicMock()
    result.mappings.return_value = mapping
    db = AsyncMock()
    db.execute.return_value = result
    return db


@pytest.mark.asyncio
async def test_load_portfolio_context_reads_the_migration_005_shape() -> None:
    """The loader queries the account-wide shape and maps it to the context payload."""
    db = _mock_db(
        {
            "total_equity": 50000.0,
            "cash_balance": 30000.0,
            "position_value": 20000.0,
            "unrealized_pnl": 1500.0,
            "realized_pnl": 500.0,
            "timestamp": datetime(2026, 12, 16, 12, 0, 0),
        }
    )

    portfolio, as_of = await _load_portfolio_context(db)

    sql = str(db.execute.await_args.args[0])
    assert "total_equity" in sql
    assert "position_value" in sql
    assert "timestamp" in sql
    assert "total_value" not in sql
    assert "exchange" not in sql
    assert portfolio == {
        "total_value": 50000.0,
        "cash_balance": 30000.0,
        "positions_value": 20000.0,
        "unrealized_pnl": 1500.0,
        "realized_pnl": 500.0,
    }
    assert as_of == datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_load_portfolio_context_without_rows_returns_empty() -> None:
    db = _mock_db(None)

    portfolio, as_of = await _load_portfolio_context(db)

    assert portfolio == {}
    assert as_of is None
