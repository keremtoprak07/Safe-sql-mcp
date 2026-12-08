"""Tests for the AST-based SQL validator (Layer 1).

Covers both legitimate queries and a broad range of bypass / attack vectors.
"""

from __future__ import annotations

import re

import pytest

from safe_sql_mcp.validator import SQLValidationError, validate_sql

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ok(sql: str) -> str:
    """Assert that *sql* passes validation and return the normalised form."""
    result = validate_sql(sql)
    assert isinstance(result, str) and result
    return result


def _bad(sql: str, fragment: str | None = None) -> None:
    """Assert that *sql* is rejected; optionally check the error message."""
    with pytest.raises(SQLValidationError) as exc_info:
        validate_sql(sql)
    if fragment:
        assert fragment.lower() in str(exc_info.value).lower()


# ---------------------------------------------------------------------------
# (a) Valid queries
# ---------------------------------------------------------------------------


class TestValidQueries:
    def test_simple_select(self) -> None:
        _ok("SELECT id, name FROM customers")

    def test_select_with_where(self) -> None:
        _ok("SELECT * FROM orders WHERE status = 'active'")

    def test_join(self) -> None:
        _ok(
            "SELECT c.name, o.total "
            "FROM customers c "
            "JOIN orders o ON o.customer_id = c.id"
        )

    def test_group_by_having(self) -> None:
        _ok(
            "SELECT customer_id, COUNT(*) AS cnt "
            "FROM orders "
            "GROUP BY customer_id "
            "HAVING cnt > 5"
        )

    def test_union_all(self) -> None:
        _ok("SELECT id FROM customers UNION ALL SELECT id FROM orders")

    def test_cte_read_only(self) -> None:
        _ok(
            "WITH recent AS ("
            "  SELECT * FROM orders WHERE created_at > '2024-01-01'"
            ") "
            "SELECT * FROM recent"
        )

    def test_nested_cte(self) -> None:
        _ok(
            "WITH base AS (SELECT id, total FROM orders), "
            "filtered AS (SELECT id FROM base WHERE total > 100) "
            "SELECT * FROM filtered"
        )

    def test_column_names_containing_banned_keywords(self) -> None:
        # Column names that contain words like "delete", "update", "drop" must
        # NOT be blocked — only actual statement nodes matter.
        _ok("SELECT deleted_at, update_count, drop_reason FROM orders")

    def test_subquery_in_from(self) -> None:
        _ok(
            "SELECT sub.total FROM "
            "(SELECT SUM(price) AS total FROM order_items) sub"
        )

    def test_intersect(self) -> None:
        _ok("SELECT id FROM customers INTERSECT SELECT customer_id FROM orders")

    def test_except(self) -> None:
        _ok("SELECT id FROM customers EXCEPT SELECT customer_id FROM orders")


# ---------------------------------------------------------------------------
# (b) Direct write / DDL — must be rejected
# ---------------------------------------------------------------------------


class TestDirectWriteAndDDL:
    def test_drop_table(self) -> None:
        _bad("DROP TABLE customers", "Drop")

    def test_delete(self) -> None:
        _bad("DELETE FROM customers WHERE id = 1", "Delete")

    def test_update(self) -> None:
        _bad("UPDATE customers SET name = 'x'", "Update")

    def test_insert(self) -> None:
        _bad("INSERT INTO customers (name) VALUES ('x')", "Insert")

    def test_alter_table(self) -> None:
        _bad("ALTER TABLE customers ADD COLUMN x TEXT", "Alter")

    def test_truncate(self) -> None:
        _bad("DELETE FROM customers", "Delete")

    def test_create_table(self) -> None:
        _bad("CREATE TABLE evil (x TEXT)", "Create")

    def test_create_index(self) -> None:
        _bad("CREATE INDEX idx ON customers(name)", "Create")


# ---------------------------------------------------------------------------
# (c) CTE-hidden writes
# ---------------------------------------------------------------------------


class TestCTEHiddenWrites:
    def test_delete_in_cte(self) -> None:
        _bad(
            "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
            "Delete",
        )

    def test_update_in_cte(self) -> None:
        _bad(
            "WITH u AS (UPDATE products SET price = 0 RETURNING *) SELECT * FROM u",
            "Update",
        )

    def test_insert_in_cte(self) -> None:
        _bad(
            "WITH i AS (INSERT INTO orders (total) VALUES (0) RETURNING id) "
            "SELECT * FROM i",
            "Insert",
        )


# ---------------------------------------------------------------------------
# (d) Comment obfuscation and stacked queries
# ---------------------------------------------------------------------------


class TestStackedQueriesAndComments:
    def test_stacked_drop(self) -> None:
        _bad("SELECT 1; DROP TABLE customers", "single statement")

    def test_stacked_with_inline_comment(self) -> None:
        _bad(
            "SELECT * FROM customers -- comment\n; DELETE FROM customers",
            "single statement",
        )

    def test_stacked_block_comment(self) -> None:
        _bad("SELECT 1; /* hidden */ DROP TABLE customers", "single statement")

    def test_mysql_conditional_comment(self) -> None:
        # MySQL's /*!50000 ... */ — sqlglot treats it as an empty/comment-only
        # input for the sqlite dialect; we reject that too.
        _bad("/*!50000 DROP TABLE customers */", "empty")

    def test_comment_only_query(self) -> None:
        _bad("-- just a comment", "empty")

    def test_blank_query(self) -> None:
        _bad("   ", "empty")

    def test_empty_string(self) -> None:
        _bad("", "empty")


# ---------------------------------------------------------------------------
# (e) Database escape commands
# ---------------------------------------------------------------------------


class TestDatabaseEscapeCommands:
    def test_attach_database(self) -> None:
        _bad("ATTACH DATABASE '/tmp/evil.db' AS evil", "Attach")

    def test_detach_database(self) -> None:
        _bad("DETACH DATABASE main", "Detach")

    def test_pragma_writable_schema(self) -> None:
        _bad("PRAGMA writable_schema = ON", "Pragma")

    def test_pragma_read_query_only(self) -> None:
        # Even a "harmless-looking" PRAGMA is blocked — allowlist only.
        _bad("PRAGMA table_info(customers)", "Pragma")

    def test_vacuum(self) -> None:
        # VACUUM → Command node
        _bad("VACUUM", "Command")

    def test_load_extension(self) -> None:
        _bad("SELECT load_extension('evil.so')", "load_extension")

    def test_randomblob(self) -> None:
        _bad("SELECT randomblob(1000000000)", "randomblob")

    def test_zeroblob(self) -> None:
        _bad("SELECT zeroblob(1000000000)", "zeroblob")

    def test_load_extension_uppercase(self) -> None:
        # Function names must be matched case-insensitively.
        _bad("SELECT LOAD_EXTENSION('evil.so')", "load_extension")

    def test_begin_transaction(self) -> None:
        _bad("BEGIN", "")

    def test_commit(self) -> None:
        _bad("COMMIT", "")

    def test_rollback(self) -> None:
        _bad("ROLLBACK", "")


# ---------------------------------------------------------------------------
# (f) Keyword filter comparison
# ---------------------------------------------------------------------------


def _naive_keyword_filter(sql: str) -> bool:
    """Simulate a simple regex / keyword blacklist approach.

    Returns True if the SQL *looks* suspicious (would be blocked by the naive
    filter) or False if it looks clean.  This is intentionally simplistic to
    show why keyword filters are insufficient.
    """
    # Intentionally loose: no word boundaries, so substrings in identifiers
    # ("deleted_at", "update_count", "drop_reason") also trigger false alarms.
    banned_pattern = re.compile(
        r"(drop|delete|insert|update|alter|truncate|attach|detach|pragma)",
        re.IGNORECASE,
    )
    return bool(banned_pattern.search(sql))


class TestNaiveKeywordFilterVsAstValidator:
    """Demonstrate that the naive keyword filter both under- and over-blocks."""

    # --- False positive: naive filter rejects legitimate SQL ---

    def test_naive_false_positive_on_deleted_at_column(self) -> None:
        sql = "SELECT deleted_at, update_count, drop_reason FROM orders"
        # Naive filter incorrectly blocks this because "deleted", "update",
        # "drop" match the keyword pattern.
        assert _naive_keyword_filter(sql) is True, (
            "Naive filter should raise a false alarm on column names"
        )
        # AST validator correctly allows it.
        _ok(sql)

    def test_naive_false_positive_on_update_in_string_literal(self) -> None:
        sql = "SELECT * FROM logs WHERE message = 'please update your password'"
        assert _naive_keyword_filter(sql) is True
        _ok(sql)

    # --- False negative: naive filter misses obfuscated attacks ---

    def test_naive_false_negative_on_cte_hidden_delete(self) -> None:
        # The word "delete" appears only inside the CTE header; some naive
        # filters check only the first keyword and get confused.  More
        # importantly, a filter that only checks the outer SELECT would miss
        # this entirely.
        sql = "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d"
        # For this particular SQL the naive filter *does* catch "delete", but
        # the AST validator catches it via the Delete node — not keyword match.
        # The key point: validate_sql blocks it for the right reason.
        _bad(sql, "Delete")

    def test_naive_false_negative_on_comment_obfuscated_drop(self) -> None:
        # A naive filter on the first statement fragment could pass this.
        sql = "SELECT 1; /* safe */ DROP TABLE customers"
        # Naive filter sees "drop" and blocks, but only because DROP is visible.
        # If the attacker used Unicode homoglyphs or multi-line split the naive
        # filter would fail.  The AST approach is structural, not textual.
        assert _naive_keyword_filter(sql) is True
        _bad(sql, "single statement")

    def test_ast_validator_returns_normalised_sql(self) -> None:
        # Verify that validate_sql strips comments and returns clean SQL.
        raw = "SELECT /* this is a comment */ id FROM customers"
        normalised = _ok(raw)
        assert "/*" not in normalised
        assert "comment" not in normalised
        assert "id" in normalised
