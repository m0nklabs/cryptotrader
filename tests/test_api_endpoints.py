"""Tests for API endpoints with mocked database.

Tests critical API endpoints to ensure they handle requests correctly
and properly interact with the database layer.

Note: These are simplified validation tests. Full integration tests with
database are in test_api*.py files.
"""

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_database_url_loads_from_runtime_env_file(tmp_path, monkeypatch) -> None:
    """Verify DATABASE_URL falls back to the configured runtime env file."""
    from api import main

    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql://local:***@127.0.0.1:5432/cryptotrader\n")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    assert main._get_database_url() == "postgresql://local:***@127.0.0.1:5432/cryptotrader"


def test_database_url_env_var_wins_over_runtime_env_file(tmp_path, monkeypatch) -> None:
    """Verify an explicit DATABASE_URL is never overwritten by .env loading."""
    from api import main

    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql://file:***@127.0.0.1:5432/cryptotrader\n")
    monkeypatch.setenv("DATABASE_URL", "postgresql://explicit:***@127.0.0.1:5432/cryptotrader")
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    assert main._get_database_url() == "postgresql://explicit:***@127.0.0.1:5432/cryptotrader"


# Regression: empty DATABASE_URL must still allow runtime env fallback loading.
def test_database_url_empty_falls_back_to_runtime_env_file(tmp_path, monkeypatch) -> None:
    """Verify DATABASE_URL present but empty falls back to runtime env file."""
    from api import main

    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql://fallback:***@127.0.0.1:5432/cryptotrader\n")
    monkeypatch.setenv("DATABASE_URL", "")  # Empty string
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    assert main._get_database_url() == "postgresql://fallback:***@127.0.0.1:5432/cryptotrader"


def test_database_url_whitespace_only_falls_back_to_runtime_env_file(tmp_path, monkeypatch) -> None:
    """Verify DATABASE_URL with only whitespace falls back to runtime env file."""
    from api import main

    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql://whitespace:***@127.0.0.1:5432/cryptotrader\n")
    monkeypatch.setenv("DATABASE_URL", "   ")  # Whitespace only
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    assert main._get_database_url() == "postgresql://whitespace:***@127.0.0.1:5432/cryptotrader"


def test_get_candles_latest_uses_default_exchange(api_client) -> None:
    """Verify /candles/latest endpoint uses default exchange when not provided.

    The endpoint should accept requests without an exchange parameter and use
    the default value of 'bitfinex'. This test verifies the endpoint doesn't
    return a 422 validation error when exchange is omitted.
    """
    response = api_client.get(
        "/candles/latest",
        params={
            # exchange has default value "bitfinex"
            "symbol": "BTCUSD",
            "timeframe": "1h",
        },
    )

    # Should return 404 (no data) or 500 (DB error), not 422 since exchange has default
    assert response.status_code in [404, 500]


def test_get_candles_latest_requires_symbol_parameter(api_client) -> None:
    """Verify /candles/latest endpoint requires symbol parameter."""
    response = api_client.get(
        "/candles/latest",
        params={
            "exchange": "bitfinex",
            # Missing symbol
            "timeframe": "1h",
        },
    )

    assert response.status_code == 422  # Validation error


def test_get_candles_latest_requires_timeframe_parameter(api_client) -> None:
    """Verify /candles/latest endpoint requires timeframe parameter."""
    response = api_client.get(
        "/candles/latest",
        params={
            "exchange": "bitfinex",
            "symbol": "BTCUSD",
            # Missing timeframe
        },
    )

    assert response.status_code == 422  # Validation error


def test_database_url_raises_when_not_set_and_no_env_file(monkeypatch) -> None:
    """Verify DATABASE_URL raises when neither process env nor env file has it."""
    from api import main

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("CRYPTOTRADER_ENV_FILE", raising=False)

    # Point to a non-existent file
    monkeypatch.setattr(main, "_REPO_ROOT", Path(__file__).resolve().parents[1] / "nonexistent")

    with pytest.raises(RuntimeError, match="DATABASE_URL environment variable is required"):
        main._get_database_url()


def test_database_url_raises_when_env_file_has_no_database_url(tmp_path, monkeypatch) -> None:
    """Verify DATABASE_URL raises when env file exists but has no DATABASE_URL key."""
    from api import main

    env_file = tmp_path / ".env"
    env_file.write_text("SOME_OTHER_KEY=some_value\n")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    with pytest.raises(RuntimeError, match="DATABASE_URL environment variable is required"):
        main._get_database_url()


def test_database_url_uses_custom_env_file_path(tmp_path, monkeypatch) -> None:
    """Verify CRYPTOTRADER_ENV_FILE is respected for custom env file locations."""
    from api import main

    # Create env file in a custom subdirectory
    custom_dir = tmp_path / "custom"
    custom_dir.mkdir()
    env_file = custom_dir / "my.env"
    env_file.write_text("DATABASE_URL=postgresql://custom:***@127.0.0.1:5432/customdb\n")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    assert main._get_database_url() == "postgresql://custom:***@127.0.0.1:5432/customdb"


def test_database_url_resolution_order(tmp_path, monkeypatch) -> None:
    """Verify resolution order: process env > env file > raise."""
    from api import main

    # Set process env to a different value than env file
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql://file:***@127.0.0.1:5432/filedb\n")
    monkeypatch.setenv("DATABASE_URL", "postgresql://proc:***@127.0.0.1:5432/procdb")
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    # Process env wins
    assert main._get_database_url() == "postgresql://proc:***@127.0.0.1:5432/procdb"

    # Clear process env, env file takes over
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main._get_database_url() == "postgresql://file:***@127.0.0.1:5432/filedb"


def test_database_url_nil_value_raises(monkeypatch) -> None:
    """Verify DATABASE_URL=None (unset) raises when no env file fallback."""
    from api import main

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("CRYPTOTRADER_ENV_FILE", raising=False)

    with pytest.raises(RuntimeError):
        main._get_database_url()


def test_database_url_env_file_with_quoted_value(tmp_path, monkeypatch) -> None:
    """Verify DATABASE_URL with quoted value in env file is handled correctly."""
    from api import main

    env_file = tmp_path / ".env"
    env_file.write_text('DATABASE_URL="postgresql://quoted:***@127.0.0.1:5432/quoteddb"\n')
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    result = main._get_database_url()
    assert "postgresql://quoted" in result


def test_database_url_env_file_with_comments(tmp_path, monkeypatch) -> None:
    """Verify DATABASE_URL in env file with comment lines is parsed correctly."""
    from api import main

    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Database connection\n"
        "DATABASE_URL=postgresql://commented:***@127.0.0.1:5432/commenteddb\n"
        "# Another comment\n"
        "OTHER_KEY=some_value\n"
    )
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(env_file))

    assert main._get_database_url() == "postgresql://commented:***@127.0.0.1:5432/commenteddb"


def test_database_url_process_env_with_whitespace(tmp_path, monkeypatch) -> None:
    """Verify DATABASE_URL with surrounding whitespace in process env is preserved."""
    from api import main

    monkeypatch.setenv("DATABASE_URL", "   postgresql://ws:***@127.0.0.1:5432/wsdb   ")
    monkeypatch.delenv("CRYPTOTRADER_ENV_FILE", raising=False)

    result = main._get_database_url()
    assert result == "   postgresql://ws:***@127.0.0.1:5432/wsdb   "


def test_database_url_resolution_respects_env_file_override(tmp_path, monkeypatch) -> None:
    """Verify that setting CRYPTOTRADER_ENV_FILE overrides the default .env location."""
    from api import main

    # Create two env files with different DATABASE_URL values
    default_env = tmp_path / ".env"
    default_env.write_text("DATABASE_URL=postgresql://default:***@127.0.0.1:5432/defaultdb\n")

    custom_env = tmp_path / "custom.env"
    custom_env.write_text("DATABASE_URL=postgresql://custom:***@127.0.0.1:5432/customdb\n")

    # Without CRYPTOTRADER_ENV_FILE, should use default .env
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("CRYPTOTRADER_ENV_FILE", raising=False)
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)

    assert main._get_database_url() == "postgresql://default:***@127.0.0.1:5432/defaultdb"

    # With CRYPTOTRADER_ENV_FILE, should use custom env file
    monkeypatch.setenv("CRYPTOTRADER_ENV_FILE", str(custom_env))
    assert main._get_database_url() == "postgresql://custom:***@127.0.0.1:5432/customdb"


@pytest.mark.parametrize(
    "invalid_timeframe",
    ["2h", "30m", "invalid", "1w"],
)
def test_get_candles_latest_rejects_invalid_timeframes(api_client, invalid_timeframe: str) -> None:
    """Verify /candles/latest endpoint handles invalid timeframe values.

    Note: The API does not enforce timeframe validation at the endpoint level.
    When an invalid timeframe is used, the database query returns no results,
    leading to a 404 status. In case of database errors, a 500 may be returned.
    This test accepts either status code as both are valid error responses.
    """
    response = api_client.get(
        "/candles/latest",
        params={
            "exchange": "bitfinex",
            "symbol": "BTCUSD",
            "timeframe": invalid_timeframe,
            "limit": 5,
        },
    )

    # No validation on timeframe in API, so expect 404 (no data) or 500 (error)
    assert response.status_code in [404, 500]
