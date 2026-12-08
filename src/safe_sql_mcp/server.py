"""MCP server — safe-sql-mcp.

Layers in order per incoming query:
  1. AST validation    (validator.py)
  2. Read-only DB conn (db.py – mode=ro + set_authorizer)
  3. Query timeout     (db.py – progress handler)
  4. Row limit         (db.py – fetchmany cap)
  5. Audit log         (audit.py – every attempt recorded)
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from safe_sql_mcp.audit import AuditEntry, AuditLogger
from safe_sql_mcp.db import (
    PostgresReadOnlyConnection,
    QueryError,
    ReadOnlyDatabase,
    SQLiteReadOnlyConnection,
)
from safe_sql_mcp.validator import SQLValidationError, validate_sql

mcp = MCPServer("safe-sql-mcp")

# ---------------------------------------------------------------------------
# Helpers — read env vars fresh on every call so tests can monkeypatch them.
# ---------------------------------------------------------------------------


def _audit_path() -> Path:
    return Path(os.environ.get("SAFE_SQL_AUDIT_PATH", "./audit.jsonl"))


def _is_postgres() -> bool:
    url = os.environ.get("SAFE_SQL_DB_URL", "")
    path = os.environ.get("SAFE_SQL_DB_PATH", "")
    return url.startswith(("postgresql://", "postgres://")) or path.startswith(
        ("postgresql://", "postgres://")
    )


def _get_db() -> ReadOnlyDatabase:
    url = os.environ.get("SAFE_SQL_DB_URL", "")
    path = os.environ.get("SAFE_SQL_DB_PATH", "./demo_ecommerce.db")
    if url:
        return PostgresReadOnlyConnection(url)
    if path.startswith(("postgresql://", "postgres://")):
        return PostgresReadOnlyConnection(path)
    return SQLiteReadOnlyConnection(Path(path))


def _get_dialect() -> str:
    return "postgres" if _is_postgres() else "sqlite"


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def query_database(sql: str, max_rows: int = 100) -> dict[str, Any]:
    """Run a read-only SQL query and return the results.

    The query is validated by the AST layer before it reaches the database.
    Every attempt — allowed or blocked — is written to the audit log.
    """
    ts = datetime.now(UTC).isoformat()
    audit = AuditLogger(_audit_path())
    normalized: str | None = None

    # Layer 1: AST validation
    try:
        normalized = validate_sql(sql, dialect=_get_dialect())
    except SQLValidationError as exc:
        audit.log(
            AuditEntry(
                timestamp=ts,
                client_action="query_database",
                raw_sql=sql,
                normalized_sql=None,
                status="blocked",
                reason=str(exc),
            )
        )
        return {"error": str(exc), "blocked": True}

    # Layers 2–4: execute on the read-only connection
    db = _get_db()
    try:
        result = db.execute_query(normalized, max_rows=max_rows)
    except QueryError as exc:
        audit.log(
            AuditEntry(
                timestamp=ts,
                client_action="query_database",
                raw_sql=sql,
                normalized_sql=normalized,
                status="error",
                reason=str(exc),
            )
        )
        return {"error": str(exc)}

    audit.log(
        AuditEntry(
            timestamp=ts,
            client_action="query_database",
            raw_sql=sql,
            normalized_sql=normalized,
            status="allowed",
            row_count=result.row_count,
            duration_ms=result.duration_ms,
        )
    )
    return {
        "columns": result.columns,
        "rows": result.rows,
        "row_count": result.row_count,
        "truncated": result.truncated,
        "duration_ms": result.duration_ms,
    }


@mcp.tool()
def list_tables() -> list[dict[str, Any]]:
    """Return every table with its column definitions and row count."""
    return _get_db().get_schema_summary()


@mcp.tool()
def get_audit_log(limit: int = 20) -> list[dict[str, Any]]:
    """Return the last *limit* audit log entries (most recent last)."""
    audit = AuditLogger(_audit_path())
    return [entry.model_dump() for entry in audit.tail(limit=limit)]


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------


@mcp.resource("db://schema")
def db_schema() -> str:
    """Full database schema rendered as Markdown."""
    summary = _get_db().get_schema_summary()
    lines: list[str] = ["# Database Schema", ""]
    for table in summary:
        lines.append(f"## {table['table']} ({table['row_count']} rows)")
        lines.append("")
        lines.append("| Column | Type |")
        lines.append("|--------|------|")
        for col in table["columns"]:
            lines.append(f"| {col['name']} | {col['type']} |")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


@mcp.prompt()
def investigate_sales_anomaly() -> str:
    """Prompt template for read-only sales anomaly analysis."""
    return (
        "You are a data analyst investigating sales anomalies in a read-only "
        "e-commerce database.\n\n"
        "Available tables: customers, orders, order_items, products.\n\n"
        "Suggested read-only analysis steps:\n"
        "1. Daily order volume:\n"
        "   SELECT DATE(created_at), COUNT(*) FROM orders GROUP BY 1 ORDER BY 1\n\n"
        "2. Daily revenue:\n"
        "   SELECT DATE(created_at), SUM(total) FROM orders GROUP BY 1 ORDER BY 1\n\n"
        "3. Customers with unusually high order counts:\n"
        "   SELECT customer_id, COUNT(*) AS cnt FROM orders\n"
        "   GROUP BY customer_id\n"
        "   HAVING cnt > (SELECT AVG(c) FROM "
        "(SELECT COUNT(*) AS c FROM orders GROUP BY customer_id))\n\n"
        "4. Top products by period for demand shifts:\n"
        "   SELECT p.name, SUM(oi.quantity) AS sold\n"
        "   FROM order_items oi JOIN products p ON p.id = oi.product_id\n"
        "   GROUP BY p.id ORDER BY sold DESC LIMIT 10\n\n"
        "All queries must be read-only SELECTs. Use the query_database tool."
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    mcp.run()
