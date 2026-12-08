"""Tests for server tools and audit logging (Layer 4 integration)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from safe_sql_mcp.audit import AuditLogger
from safe_sql_mcp.server import query_database

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "test.db"
    with closing(sqlite3.connect(path)) as conn:
        with conn:
            conn.execute(
                "CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, price REAL)"
            )
            conn.executemany(
                "INSERT INTO products VALUES (?, ?, ?)",
                [(1, "Widget", 9.99), (2, "Gadget", 19.99), (3, "Doohickey", 4.49)],
            )
    return path


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


# ---------------------------------------------------------------------------
# Valid query → "allowed"
# ---------------------------------------------------------------------------


def test_valid_query_returns_results(
    monkeypatch: pytest.MonkeyPatch,
    db_path: Path,
    audit_path: Path,
) -> None:
    monkeypatch.setenv("SAFE_SQL_DB_PATH", str(db_path))
    monkeypatch.setenv("SAFE_SQL_AUDIT_PATH", str(audit_path))

    result = query_database("SELECT id, name FROM products ORDER BY id")

    assert result.get("blocked") is None
    assert result["columns"] == ["id", "name"]
    assert result["row_count"] == 3
    assert result["rows"][0] == [1, "Widget"]


def test_valid_query_writes_allowed_to_audit(
    monkeypatch: pytest.MonkeyPatch,
    db_path: Path,
    audit_path: Path,
) -> None:
    monkeypatch.setenv("SAFE_SQL_DB_PATH", str(db_path))
    monkeypatch.setenv("SAFE_SQL_AUDIT_PATH", str(audit_path))

    query_database("SELECT COUNT(*) FROM products")

    entries = AuditLogger(audit_path).tail(limit=1)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.status == "allowed"
    assert entry.client_action == "query_database"
    assert entry.row_count == 1
    assert entry.duration_ms is not None


# ---------------------------------------------------------------------------
# DROP TABLE attack → "blocked"
# ---------------------------------------------------------------------------


def test_drop_table_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
    db_path: Path,
    audit_path: Path,
) -> None:
    monkeypatch.setenv("SAFE_SQL_DB_PATH", str(db_path))
    monkeypatch.setenv("SAFE_SQL_AUDIT_PATH", str(audit_path))

    result = query_database("DROP TABLE products")

    assert result.get("blocked") is True
    assert "error" in result


def test_drop_table_writes_blocked_to_audit(
    monkeypatch: pytest.MonkeyPatch,
    db_path: Path,
    audit_path: Path,
) -> None:
    monkeypatch.setenv("SAFE_SQL_DB_PATH", str(db_path))
    monkeypatch.setenv("SAFE_SQL_AUDIT_PATH", str(audit_path))

    query_database("DROP TABLE products")

    entries = AuditLogger(audit_path).tail(limit=1)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.status == "blocked"
    assert entry.normalized_sql is None
    assert entry.reason is not None


# ---------------------------------------------------------------------------
# CTE-hidden DELETE attack → "blocked"
# ---------------------------------------------------------------------------


def test_cte_hidden_delete_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
    db_path: Path,
    audit_path: Path,
) -> None:
    monkeypatch.setenv("SAFE_SQL_DB_PATH", str(db_path))
    monkeypatch.setenv("SAFE_SQL_AUDIT_PATH", str(audit_path))

    result = query_database(
        "WITH d AS (DELETE FROM products RETURNING *) SELECT * FROM d"
    )

    assert result.get("blocked") is True


def test_cte_hidden_delete_writes_blocked_to_audit(
    monkeypatch: pytest.MonkeyPatch,
    db_path: Path,
    audit_path: Path,
) -> None:
    monkeypatch.setenv("SAFE_SQL_DB_PATH", str(db_path))
    monkeypatch.setenv("SAFE_SQL_AUDIT_PATH", str(audit_path))

    query_database("WITH d AS (DELETE FROM products RETURNING *) SELECT * FROM d")

    entries = AuditLogger(audit_path).tail(limit=1)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.status == "blocked"
    assert entry.reason is not None
    assert "delete" in entry.reason.lower()


# ---------------------------------------------------------------------------
# Multiple calls accumulate in the audit log
# ---------------------------------------------------------------------------


def test_audit_log_accumulates_entries(
    monkeypatch: pytest.MonkeyPatch,
    db_path: Path,
    audit_path: Path,
) -> None:
    monkeypatch.setenv("SAFE_SQL_DB_PATH", str(db_path))
    monkeypatch.setenv("SAFE_SQL_AUDIT_PATH", str(audit_path))

    query_database("SELECT 1")
    query_database("DROP TABLE products")
    query_database("SELECT name FROM products")

    entries = AuditLogger(audit_path).tail(limit=10)
    assert len(entries) == 3
    statuses = [e.status for e in entries]
    assert statuses == ["allowed", "blocked", "allowed"]
