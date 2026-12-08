"""PostgreSQL integration tests (Layer 2–3 enforcement via real engine).

Skipped unless SAFE_SQL_TEST_POSTGRES_URL is set, e.g.:
    SAFE_SQL_TEST_POSTGRES_URL=postgresql://postgres:postgres@localhost:5432/ecommerce_test
"""

from __future__ import annotations

import os

import pytest

from safe_sql_mcp.db import PostgresReadOnlyConnection, QueryError, QueryTimeoutError

_URL = os.environ.get("SAFE_SQL_TEST_POSTGRES_URL", "")

pytestmark = pytest.mark.skipif(
    not _URL,
    reason="SAFE_SQL_TEST_POSTGRES_URL not set — start Docker Compose to run these tests",
)


@pytest.fixture(scope="module")
def pg() -> PostgresReadOnlyConnection:
    return PostgresReadOnlyConnection(_URL)


# ---------------------------------------------------------------------------
# (a) Valid SELECT / JOIN / max_rows truncation
# ---------------------------------------------------------------------------


def test_simple_select(pg: PostgresReadOnlyConnection) -> None:
    result = pg.execute_query("SELECT id, name FROM customers ORDER BY id")
    assert result.columns == ["id", "name"]
    assert result.row_count >= 1
    assert result.truncated is False


def test_join_customers_orders(pg: PostgresReadOnlyConnection) -> None:
    result = pg.execute_query(
        "SELECT c.name, o.total_amount "
        "FROM customers c "
        "JOIN orders o ON o.customer_id = c.id "
        "ORDER BY o.total_amount DESC"
    )
    assert "name" in result.columns
    assert "total_amount" in result.columns
    assert result.row_count >= 1


def test_max_rows_truncation(pg: PostgresReadOnlyConnection) -> None:
    # There are 8 order_items in the seed; ask for only 3.
    result = pg.execute_query("SELECT id FROM order_items ORDER BY id", max_rows=3)
    assert result.row_count == 3
    assert result.truncated is True


def test_max_rows_no_truncation_when_within_limit(pg: PostgresReadOnlyConnection) -> None:
    result = pg.execute_query("SELECT id FROM customers ORDER BY id", max_rows=100)
    assert result.row_count == 5  # seed inserts 5 customers
    assert result.truncated is False


# ---------------------------------------------------------------------------
# (b) Read-only session rejects writes at the engine level
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO customers (name, email, tier) VALUES ('Evil', 'evil@x.com', 'bronze')",
        "UPDATE customers SET tier = 'gold'",
        "DELETE FROM customers",
        "DROP TABLE customers",
    ],
)
def test_write_rejected_by_postgres_engine(
    pg: PostgresReadOnlyConnection, sql: str
) -> None:
    with pytest.raises(QueryError):
        pg.execute_query(sql)


# ---------------------------------------------------------------------------
# (c) Statement timeout via pg_sleep
# ---------------------------------------------------------------------------


def test_pg_sleep_raises_timeout_error(pg: PostgresReadOnlyConnection) -> None:
    with pytest.raises(QueryTimeoutError):
        pg.execute_query("SELECT pg_sleep(5)", timeout_sec=0.5)
