"""Tests for the migration runner's error hints (issue #518)."""

from __future__ import annotations

from scripts.apply_migrations import OWNERSHIP_HINT, migration_error_hint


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
