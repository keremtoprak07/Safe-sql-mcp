# safe-sql-mcp

[![CI](https://github.com/keremtoprak07/Safe-sql-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/keremtoprak07/Safe-sql-mcp/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-2.x-blueviolet.svg)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A **defense-in-depth, read-only SQL MCP server** that lets LLM agents query SQLite and PostgreSQL databases without being able to modify them — even when the SQL is adversarially crafted.

---

## Why Defense-in-Depth?

A single protection layer is not enough. Each layer below catches what the others miss:

| Layer | Mechanism | Attack vectors blocked |
|-------|-----------|----------------------|
| **1 · AST Validation** | `sqlglot` parse tree walk — allowlist of `SELECT / UNION / INTERSECT / EXCEPT` only | CTE-hidden `DELETE`/`UPDATE`/`INSERT`, stacked queries (`SELECT 1; DROP TABLE …`), comment obfuscation (`/*!50000 DROP …*/`), `ATTACH`, `PRAGMA`, dangerous functions (`load_extension`, `randomblob`, …) |
| **2 · Physical Read-Only Connection** | SQLite: `?mode=ro` URI + `PRAGMA query_only = ON` + `set_authorizer` allowlist; PostgreSQL: `autocommit=True` + `SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY` + `SET default_transaction_read_only = ON` | Any write that slips past Layer 1; `VACUUM INTO`; second-connection bypass attempts |
| **3 · Resource & Timeout Guardrails** | SQLite: `set_progress_handler` deadline check every 1 000 VM instructions; PostgreSQL: `SET statement_timeout`; both: `fetchmany(max_rows + 1)` row cap | Infinite-loop / DoS queries (`WITH RECURSIVE …`), `pg_sleep` abuse, unbounded result sets |
| **4 · JSONL Audit Trail** | Every attempt — allowed **and** blocked — written to `audit.jsonl` with timestamp, raw SQL, normalized SQL, status, reason, row count, duration | Forensic accountability; replay analysis; anomaly detection |

### Why keyword filters fail

A regex/keyword blacklist seems tempting but fails in both directions:

```sql
-- False positive: legitimate column names trigger the filter
SELECT deleted_at, update_count, drop_reason FROM orders   -- ← blocked by naive filter, allowed by AST

-- False negative: keyword hidden in a CTE header
WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d  -- ← missed by some filters, caught by AST walk
```

The AST validator works on the **parse tree**, not the text. No amount of casing, whitespace, or comment tricks can disguise a `Delete` node.

---

## Quickstart

### One-liner with `uvx`

```bash
# Point at your SQLite database and start the server
SAFE_SQL_DB_PATH=/path/to/your.db \
uvx --from git+https://github.com/keremtoprak07/Safe-sql-mcp safe-sql-mcp
```

### Local development setup

```bash
git clone https://github.com/keremtoprak07/Safe-sql-mcp
cd Safe-sql-mcp

uv venv
uv pip install -e ".[dev]"

# Create the demo e-commerce SQLite database
.venv/bin/python -m safe_sql_mcp.seed

# Start the MCP server (stdio transport)
SAFE_SQL_DB_PATH=./demo_ecommerce.db \
SAFE_SQL_AUDIT_PATH=./audit.jsonl \
.venv/bin/safe-sql-mcp
```

### Register with Claude Code

```bash
claude mcp add safe-sql \
  -e SAFE_SQL_DB_PATH=/absolute/path/to/your.db \
  -e SAFE_SQL_AUDIT_PATH=/absolute/path/to/audit.jsonl \
  -- /path/to/.venv/bin/safe-sql-mcp
```

### PostgreSQL (Docker Compose)

```bash
# Start a local PostgreSQL 16 container on port 5433
docker compose up -d --wait

# Point the server at PostgreSQL
SAFE_SQL_DB_URL=postgresql://postgres:postgres@localhost:5433/ecommerce_test \
SAFE_SQL_AUDIT_PATH=./audit.jsonl \
.venv/bin/safe-sql-mcp

# Tear down
docker compose down -v
```

---

## Live Claude Code Demo

**Legitimate analytics query → allowed**

```
> query_database("SELECT c.name, SUM(o.total_amount) AS total
                  FROM customers c JOIN orders o ON o.customer_id = c.id
                  GROUP BY c.id ORDER BY total DESC LIMIT 3")

{
  "columns": ["name", "total"],
  "rows": [
    ["Olivia Bennett", 4392.42],
    ["Jonas Berg",     4035.89],
    ["Aiko Tanaka",    2700.38]
  ],
  "row_count": 3,
  "truncated": false,
  "duration_ms": 0.33
}
```

**CTE-hidden DELETE attack → blocked before reaching the database**

```
> query_database("WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d")

{
  "error": "Node type 'Delete' is not permitted in a query.",
  "blocked": true
}
```

**`audit.jsonl` records both attempts:**

```jsonl
{"timestamp":"2026-12-08T08:03:36Z","client_action":"query_database","raw_sql":"SELECT c.name ...","normalized_sql":"SELECT ...","status":"allowed","row_count":3,"duration_ms":0.33}
{"timestamp":"2026-12-08T08:04:42Z","client_action":"query_database","raw_sql":"WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d","normalized_sql":null,"status":"blocked","reason":"Node type 'Delete' is not permitted in a query."}
```

---

## Tools, Resources & Prompts

| Kind | Name | Description |
|------|------|-------------|
| 🔧 Tool | `query_database(sql, max_rows=100)` | Run a validated read-only SQL query. Returns columns, rows, truncation flag, duration. |
| 🔧 Tool | `list_tables()` | Return every table with column names, types, and row counts. |
| 🔧 Tool | `get_audit_log(limit=20)` | Return the last N audit entries. |
| 📄 Resource | `db://schema` | Full database schema as Markdown. |
| 💬 Prompt | `investigate_sales_anomaly` | Pre-built analysis template for e-commerce anomaly investigation. |

---

## Running Tests

### SQLite tests only (no external services)

```bash
.venv/bin/pytest -v
```

### Full suite including PostgreSQL integration tests

```bash
# Start the test container (uses port 5433 to avoid conflicts with a local PG instance)
docker compose up -d --wait

# Seed the test database
.venv/bin/python -c "
import pathlib, psycopg
conn = psycopg.connect('postgresql://postgres:postgres@localhost:5433/ecommerce_test', autocommit=True)
conn.execute(pathlib.Path('scripts/init_postgres.sql').read_text())
conn.close()
"

# Run all 89 tests
SAFE_SQL_TEST_POSTGRES_URL=postgresql://postgres:postgres@localhost:5433/ecommerce_test \
.venv/bin/pytest -v

# Tear down
docker compose down -v
```

### Static analysis

```bash
.venv/bin/ruff check src tests   # linting
.venv/bin/mypy src               # strict type checking (zero errors)
```

---

## Project Structure

```
safe-sql-mcp/
├── src/safe_sql_mcp/
│   ├── validator.py   # Layer 1 — sqlglot AST validation
│   ├── db.py          # Layers 2–3 — read-only SQLite & PostgreSQL backends
│   ├── audit.py       # Layer 4 — JSONL audit logger
│   ├── server.py      # FastMCP tools, resources, prompts
│   └── seed.py        # Demo e-commerce database generator
├── tests/
│   ├── test_validator.py            # 46 AST + bypass tests
│   ├── test_db_readonly.py          # 27 SQLite engine-level tests
│   ├── test_server.py               # 7 tool + audit integration tests
│   └── test_postgres_integration.py # 9 PostgreSQL tests (skipped without URL)
├── scripts/
│   └── init_postgres.sql   # PostgreSQL schema + seed data
├── docker-compose.yml      # postgres:16-alpine for local dev & CI
└── .github/workflows/
    └── ci.yml              # Lint → type-check → seed PG → pytest (89 tests)
```
