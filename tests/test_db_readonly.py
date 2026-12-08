import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from safe_sql_mcp.db import QueryError, QueryTimeoutError, SQLiteReadOnlyConnection

WRITE_STATEMENTS = [
    "INSERT INTO items (id, name) VALUES (100, 'x')",
    "UPDATE items SET name = 'x'",
    "DELETE FROM items",
    "DROP TABLE items",
    "CREATE TABLE evil (id INTEGER)",
]


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "test.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.executemany(
            "INSERT INTO items VALUES (?, ?)", [(i, f"item-{i}") for i in range(1, 11)]
        )
    return path


@pytest.fixture
def db(db_path: Path) -> SQLiteReadOnlyConnection:
    return SQLiteReadOnlyConnection(db_path)


def test_select(db: SQLiteReadOnlyConnection) -> None:
    result = db.execute_query("SELECT id, name FROM items ORDER BY id")
    assert result.columns == ["id", "name"]
    assert result.rows[0] == [1, "item-1"]
    assert result.row_count == 10
    assert result.truncated is False
    assert result.duration_ms >= 0


@pytest.mark.parametrize(("max_rows", "truncated"), [(3, True), (9, True), (10, False)])
def test_row_limit(db: SQLiteReadOnlyConnection, max_rows: int, truncated: bool) -> None:
    result = db.execute_query("SELECT * FROM items", max_rows=max_rows)
    assert result.row_count == len(result.rows) == max_rows
    assert result.truncated is truncated


@pytest.mark.parametrize("sql", WRITE_STATEMENTS)
def test_write_rejected(db: SQLiteReadOnlyConnection, db_path: Path, sql: str) -> None:
    before = db_path.read_bytes()
    with pytest.raises(QueryError):
        db.execute_query(sql)
    assert db_path.read_bytes() == before


@pytest.mark.parametrize("sql", WRITE_STATEMENTS)
def test_write_rejected_without_authorizer(db: SQLiteReadOnlyConnection, sql: str) -> None:
    """mode=ro and query_only must hold on their own."""
    with db._connect() as conn, pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute(sql)


def test_mode_ro_holds_without_query_only(db: SQLiteReadOnlyConnection) -> None:
    with db._connect() as conn:
        conn.execute("PRAGMA query_only = OFF")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM items")


@pytest.mark.parametrize(
    "sql",
    [
        "ATTACH DATABASE '{target}' AS other",
        "VACUUM INTO '{target}'",
        "PRAGMA query_only = OFF",
        "CREATE TEMP TABLE scratch (id INTEGER)",
    ],
)
def test_escape_attempts_rejected(db: SQLiteReadOnlyConnection, tmp_path: Path, sql: str) -> None:
    target = tmp_path / "escape.db"
    with pytest.raises(QueryError):
        db.execute_query(sql.format(target=target))
    assert not target.exists()


def test_multiple_statements_rejected(db: SQLiteReadOnlyConnection) -> None:
    with pytest.raises(QueryError):
        db.execute_query("SELECT 1; DELETE FROM items")


def test_oversized_value_rejected(db: SQLiteReadOnlyConnection) -> None:
    with pytest.raises(QueryError):
        db.execute_query("SELECT zeroblob(100000000)")


@pytest.mark.parametrize(
    "sql",
    [
        # Never produces a row.
        "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT count(*) FROM c",
        # Produces one row quickly, then spins while fetching the next one.
        "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) "
        "SELECT x FROM c WHERE x = 1",
    ],
)
def test_timeout(db: SQLiteReadOnlyConnection, sql: str) -> None:
    started = time.monotonic()
    with pytest.raises(QueryTimeoutError):
        db.execute_query(sql, timeout_sec=0.3)
    assert time.monotonic() - started < 2.0


def test_missing_database(tmp_path: Path) -> None:
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        SQLiteReadOnlyConnection(missing)
    assert not missing.exists()


def test_database_removed_after_open(db: SQLiteReadOnlyConnection, db_path: Path) -> None:
    db_path.unlink()
    with pytest.raises(FileNotFoundError):
        db.execute_query("SELECT 1")
    assert not db_path.exists()


def test_uri_characters_in_file_name(db_path: Path) -> None:
    odd = db_path.rename(db_path.with_name("odd?mode=rwc#.db"))
    db = SQLiteReadOnlyConnection(odd)
    assert db.execute_query("SELECT count(*) FROM items").rows == [[10]]
    with db._connect() as conn, pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM items")


def test_schema_summary(db: SQLiteReadOnlyConnection) -> None:
    assert db.get_schema_summary() == [
        {
            "table": "items",
            "columns": [{"name": "id", "type": "INTEGER"}, {"name": "name", "type": "TEXT"}],
            "row_count": 10,
        }
    ]
