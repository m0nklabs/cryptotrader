"""Tests for the migration runner's error hints (issue #518)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from scripts.apply_migrations import OWNERSHIP_HINT, apply_migration, migration_error_hint


def test_ownership_error_gets_the_hint() -> None:
    exc = RuntimeError("must be owner of table system_prompts")

    assert migration_error_hint(exc) == OWNERSHIP_HINT
    assert "docs/OPERATIONS.md" in OWNERSHIP_HINT


def test_permission_denied_error_gets_the_hint() -> None:
    exc = RuntimeError("permission denied for table trades")

    assert migration_error_hint(exc) == OWNERSHIP_HINT


def test_other_errors_get_no_hint() -> None:
    exc = RuntimeError('syntax error at or near "SELECT"')

    assert migration_error_hint(exc) is None


def test_apply_migration_prints_hint_and_rolls_back_on_ownership_error(tmp_path, capsys) -> None:
    migration = tmp_path / "001_test.sql"
    migration.write_text("ALTER TABLE system_prompts ADD COLUMN x integer;", encoding="utf-8")
    cursor = MagicMock()
    cursor.execute.side_effect = RuntimeError("must be owner of table system_prompts")
    raw = MagicMock()
    raw.cursor.return_value = cursor
    engine = MagicMock()
    engine.raw_connection.return_value = raw

    with pytest.raises(RuntimeError, match="must be owner"):
        apply_migration(migration, engine)

    raw.rollback.assert_called_once()
    raw.close.assert_called_once()
    out = capsys.readouterr().out
    assert "failed: must be owner" in out
    assert "docs/OPERATIONS.md" in out


def test_apply_migration_hints_only_for_ownership_errors(tmp_path, capsys) -> None:
    migration = tmp_path / "001_test.sql"
    migration.write_text("SELECT 1;", encoding="utf-8")
    cursor = MagicMock()
    cursor.execute.side_effect = RuntimeError('syntax error at or near "SELECT"')
    raw = MagicMock()
    raw.cursor.return_value = cursor
    engine = MagicMock()
    engine.raw_connection.return_value = raw

    with pytest.raises(RuntimeError, match="syntax error"):
        apply_migration(migration, engine)

    raw.rollback.assert_called_once()
    out = capsys.readouterr().out
    assert "failed: syntax error" in out
    assert "docs/OPERATIONS.md" not in out
