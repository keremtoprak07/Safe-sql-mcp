"""Physically read-only database access (Layers 2 and 3).

Nothing here inspects SQL text. Every restriction is enforced by the database engine.
"""

import sqlite3
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from pydantic import BaseModel

# Number of SQLite VM instructions between two deadline checks.
_PROGRESS_INTERVAL = 1000

# Upper bound for a single string or BLOB; the row limit alone does not bound memory.
_MAX_VALUE_BYTES = 10_000_000

# Authorizer allowlist: everything else (writes, DDL, ATTACH, PRAGMA, ...) is denied.
_ALLOWED_ACTIONS = frozenset(
    {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
)


class QueryError(Exception):
    """The database rejected or failed to run a query."""


class QueryTimeoutError(QueryError):
    """The query exceeded its time budget and was interrupted."""


class QueryResult(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    duration_ms: float


class ReadOnlyDatabase(ABC):
    """Backend-independent contract for read-only database access."""

    @abstractmethod
    def execute_query(self, sql: str, max_rows: int = 100, timeout_sec: float = 2.0) -> QueryResult:
        """Run a single statement under a row limit and a time limit."""

    @abstractmethod
    def get_schema_summary(self) -> list[dict[str, Any]]:
        """Describe each table: name, columns with types, and row count."""


def _authorize(action: int, *_: str | None) -> int:
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


class SQLiteReadOnlyConnection(ReadOnlyDatabase):
    """Read-only SQLite backend.

    A fresh connection is opened for every call, so no statement can leave state
    (pragmas, attached databases, temp tables) behind for the next one.
    """

    def __init__(self, path: Path | str) -> None:
        resolved = Path(path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"database file not found: {resolved}")
        self.path = resolved
        # as_uri() percent-encodes '?' and '#', so a file name cannot override mode=ro.
        self._uri = f"{resolved.as_uri()}?mode=ro"
        with self._connect():
            pass

    @contextmanager
    def _connect(self, busy_timeout: float = 2.0) -> Iterator[sqlite3.Connection]:
        if not self.path.is_file():
            raise FileNotFoundError(f"database file not found: {self.path}")
        conn = sqlite3.connect(self._uri, uri=True, timeout=busy_timeout, isolation_level=None)
        with closing(conn):
            conn.execute("PRAGMA query_only = ON")
            yield conn

    def execute_query(self, sql: str, max_rows: int = 100, timeout_sec: float = 2.0) -> QueryResult:
        if max_rows < 1:
            raise ValueError("max_rows must be at least 1")
        if not timeout_sec > 0:
            raise ValueError("timeout_sec must be positive")

        with self._connect(busy_timeout=timeout_sec) as conn:
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX_VALUE_BYTES)
            conn.set_authorizer(_authorize)

            started = time.monotonic()
            deadline = started + timeout_sec
            timed_out = False

            def check_deadline() -> int:
                nonlocal timed_out
                timed_out = time.monotonic() >= deadline
                return int(timed_out)  # non-zero interrupts the statement

            conn.set_progress_handler(check_deadline, _PROGRESS_INTERVAL)
            try:
                with closing(conn.execute(sql)) as cursor:
                    columns = [column[0] for column in cursor.description or ()]
                    fetched = cursor.fetchmany(max_rows + 1)
            except sqlite3.Error as exc:
                if timed_out:
                    raise QueryTimeoutError(f"query exceeded {timeout_sec}s") from exc
                raise QueryError(str(exc)) from exc
            duration_ms = (time.monotonic() - started) * 1000

        rows = [list(row) for row in fetched[:max_rows]]
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=len(fetched) > max_rows,
            duration_ms=duration_ms,
        )

    def get_schema_summary(self) -> list[dict[str, Any]]:
        # Runs only the fixed statements below, so no authorizer is installed here.
        with self._connect() as conn:
            tables = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_schema "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite!_%' ESCAPE '!' ORDER BY name"
                )
            ]
            summary: list[dict[str, Any]] = []
            for table in tables:
                columns = conn.execute(
                    "SELECT name, type FROM pragma_table_info(?)", (table,)
                ).fetchall()
                quoted = '"' + table.replace('"', '""') + '"'
                (row_count,) = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()
                summary.append(
                    {
                        "table": table,
                        "columns": [{"name": name, "type": type_} for name, type_ in columns],
                        "row_count": row_count,
                    }
                )
        return summary
