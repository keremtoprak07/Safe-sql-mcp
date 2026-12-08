"""Audit logging (Layer 4).

Appends a JSONL record for every query attempt — allowed, blocked, or errored —
so the full history of what was asked and what was rejected is always available.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel


class AuditEntry(BaseModel):
    """Single immutable audit record."""

    timestamp: str  # UTC ISO-8601
    client_action: str
    raw_sql: str
    normalized_sql: str | None = None
    status: Literal["allowed", "blocked", "error"]
    reason: str | None = None
    row_count: int | None = None
    duration_ms: float | None = None


class AuditLogger:
    """Appends :class:`AuditEntry` records to a JSONL file and reads them back."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def log(self, entry: AuditEntry) -> None:
        """Append *entry* as a single JSON line."""
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(entry.model_dump_json() + "\n")

    def tail(self, limit: int = 20) -> list[AuditEntry]:
        """Return the last *limit* entries (oldest first within the slice)."""
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8")
        non_empty = [ln for ln in text.splitlines() if ln.strip()]
        return [AuditEntry.model_validate_json(ln) for ln in non_empty[-limit:]]
