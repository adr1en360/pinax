from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .models import AuditEvent, RawItem, Status, utcnow_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  source_id TEXT NOT NULL,
  url TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  authors TEXT NOT NULL DEFAULT '[]',
  summary TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL,
  arxiv_id TEXT,
  version INTEGER,
  status TEXT NOT NULL,
  shelf TEXT,
  priority INTEGER,
  reminder_date TEXT,
  quarantine_reason TEXT,
  revision_of TEXT,
  run_id TEXT,
  reader_json TEXT,
  decision_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_arxiv ON items(arxiv_id);
CREATE INDEX IF NOT EXISTS idx_items_shelf ON items(shelf);

CREATE TABLE IF NOT EXISTS edges (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_id TEXT NOT NULL,
  to_id TEXT NOT NULL,
  type TEXT NOT NULL,
  evidence TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE(from_id, to_id, type)
);
CREATE INDEX IF NOT EXISTS idx_edges_from ON edges(from_id);
CREATE INDEX IF NOT EXISTS idx_edges_to ON edges(to_id);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  error TEXT
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  item_id TEXT,
  step TEXT NOT NULL,
  tool TEXT NOT NULL,
  capability TEXT NOT NULL,
  rule_id TEXT NOT NULL,
  status TEXT NOT NULL,
  args_redacted TEXT NOT NULL DEFAULT '{}',
  args_hash TEXT NOT NULL DEFAULT '',
  result_summary TEXT NOT NULL DEFAULT '',
  result_hash TEXT NOT NULL DEFAULT '',
  cost_usd REAL NOT NULL DEFAULT 0,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);

CREATE TABLE IF NOT EXISTS llm_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  item_id TEXT,
  step TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ok',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_llm_run ON llm_calls(run_id, id);
CREATE INDEX IF NOT EXISTS idx_llm_created ON llm_calls(created_at);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def _json(value: Any) -> str:
    return json.dumps(value, default=str, ensure_ascii=False)


def _item_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["authors"] = json.loads(data.get("authors") or "[]")
    reader_json = data.pop("reader_json", None)
    decision_json = data.pop("decision_json", None)
    data["reader"] = json.loads(reader_json) if reader_json else None
    data["decision"] = json.loads(decision_json) if decision_json else None
    return data


def _event_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["args_redacted"] = json.loads(data.get("args_redacted") or "{}")
    return data


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    # Items -----------------------------------------------------------------

    def upsert_item(self, item: RawItem, run_id: str | None = None) -> bool:
        now = utcnow_iso()
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO items
                (id, source, source_id, url, title, authors, summary, content_hash,
                 arxiv_id, version, status, run_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.source.value,
                    item.source_id,
                    item.url,
                    item.title,
                    _json(item.authors),
                    item.summary,
                    item.content_hash,
                    item.arxiv_id,
                    item.version,
                    Status.DISCOVERED.value,
                    run_id,
                    now,
                    now,
                ),
            )
            return cur.rowcount == 1

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return _item_row(row) if row else None

    def find_by_source(self, source: str, source_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM items WHERE source = ? AND source_id = ?",
                (source, source_id),
            ).fetchone()
        return _item_row(row) if row else None

    def latest_arxiv(self, arxiv_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM items WHERE arxiv_id = ?
                ORDER BY COALESCE(version, 0) DESC, created_at DESC LIMIT 1
                """,
                (arxiv_id,),
            ).fetchone()
        return _item_row(row) if row else None

    def list_items(
        self,
        status: str | None = None,
        shelf: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if shelf:
            clauses.append("shelf = ?")
            params.append(shelf)
        sql = "SELECT * FROM items"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_item_row(row) for row in rows]

    def update_item(self, item_id: str, **fields: Any) -> None:
        allowed = {
            "status",
            "shelf",
            "priority",
            "reminder_date",
            "quarantine_reason",
            "revision_of",
            "run_id",
            "reader_json",
            "decision_json",
            "title",
            "summary",
            "url",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        encoded: dict[str, Any] = {}
        for key, value in updates.items():
            if key in {"reader_json", "decision_json"}:
                if hasattr(value, "model_dump_json"):
                    value = value.model_dump_json()
                elif isinstance(value, (dict, list)):
                    value = _json(value)
            elif isinstance(value, (datetime, date)):
                value = value.isoformat()
            encoded[key] = value
        encoded["updated_at"] = utcnow_iso()
        assignments = ", ".join(f"{key} = ?" for key in encoded)
        with self._conn() as conn:
            conn.execute(
                f"UPDATE items SET {assignments} WHERE id = ?",
                (*encoded.values(), item_id),
            )

    def held_arxiv_ids(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT i.id, i.arxiv_id, i.version
                FROM items i
                JOIN (
                  SELECT arxiv_id, MAX(version) AS version
                  FROM items
                  WHERE arxiv_id IS NOT NULL AND status = ?
                  GROUP BY arxiv_id
                ) latest
                ON i.arxiv_id = latest.arxiv_id AND i.version = latest.version
                WHERE i.status = ?
                """,
                (Status.FILED.value, Status.FILED.value),
            ).fetchall()
        return [dict(row) for row in rows]

    def library_index(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT id, title, arxiv_id, version, shelf, priority, reader_json
                FROM items WHERE status = ?
                ORDER BY COALESCE(priority, 5), created_at DESC
                """,
                (Status.FILED.value,),
            ).fetchall()
        index: list[dict[str, Any]] = []
        for row in rows:
            reader = json.loads(row["reader_json"]) if row["reader_json"] else {}
            index.append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "year": reader.get("year"),
                    "arxiv_id": row["arxiv_id"],
                    "version": row["version"],
                    "shelf": row["shelf"],
                    "priority": row["priority"],
                    "claims": [claim.get("text", "") for claim in reader.get("claims", [])][:5],
                }
            )
        return index

    # Edges -----------------------------------------------------------------

    def add_edge(self, from_id: str, to_id: str, edge_type: str, evidence: str = "") -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO edges (from_id, to_id, type, evidence, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (from_id, to_id, edge_type, evidence, utcnow_iso()),
            )
            return cur.rowcount == 1

    def list_edges(self, item_id: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            if item_id:
                rows = conn.execute(
                    "SELECT * FROM edges WHERE from_id = ? OR to_id = ? ORDER BY created_at",
                    (item_id, item_id),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM edges ORDER BY created_at").fetchall()
        return [dict(row) for row in rows]

    # Runs and audit --------------------------------------------------------

    def create_run(self, run_id: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO runs (id, started_at, status) VALUES (?, ?, ?)",
                (run_id, utcnow_iso(), "running"),
            )

    def finish_run(self, run_id: str, status: str, error: str | None = None) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE runs SET finished_at = ?, status = ?, error = ? WHERE id = ?",
                (utcnow_iso(), status, error, run_id),
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def recent_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def log_event(self, event: AuditEvent) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO events
                (run_id, item_id, step, tool, capability, rule_id, status,
                 args_redacted, args_hash, result_summary, result_hash,
                 cost_usd, duration_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.run_id,
                    event.item_id,
                    event.step,
                    event.tool,
                    event.capability,
                    event.rule_id,
                    event.status,
                    _json(event.args_redacted),
                    event.args_hash,
                    event.result_summary,
                    event.result_hash,
                    event.cost_usd,
                    event.duration_ms,
                    event.created_at.isoformat(),
                ),
            )
            return int(cur.lastrowid)

    def recent_events(
        self,
        run_id: str | None = None,
        after_id: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses = ["id > ?"]
        params: list[Any] = [after_id]
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        params.append(limit)
        sql = f"SELECT * FROM events WHERE {' AND '.join(clauses)} ORDER BY id ASC LIMIT ?"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_event_row(row) for row in rows]

    def run_cost(self, run_id: str) -> float:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) AS cost FROM events WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        return float(row["cost"])

    # AI meter --------------------------------------------------------------

    def record_llm_call(
        self,
        *,
        run_id: str,
        item_id: str | None,
        step: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str = "ok",
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO llm_calls
                (run_id, item_id, step, model, prompt_tokens, completion_tokens,
                 cost_usd, latency_ms, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    item_id,
                    step,
                    model,
                    prompt_tokens,
                    completion_tokens,
                    cost_usd,
                    latency_ms,
                    status,
                    utcnow_iso(),
                ),
            )
            return int(cur.lastrowid)

    def llm_run_cost(self, run_id: str) -> float:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) AS cost FROM llm_calls WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        return float(row["cost"])

    def llm_day_cost(self, day: str) -> float:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(cost_usd), 0) AS cost FROM llm_calls
                WHERE substr(created_at, 1, 10) = ?
                """,
                (day,),
            ).fetchone()
        return float(row["cost"])

    def llm_snapshot(self, run_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS calls,
                       COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                       COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd,
                       COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
                       COALESCE(MAX(latency_ms), 0) AS max_latency_ms
                FROM llm_calls WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        data = dict(row)
        data["total_tokens"] = data["prompt_tokens"] + data["completion_tokens"]
        return data

    def recent_llm_calls(self, run_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if run_id:
            sql = "SELECT * FROM llm_calls WHERE run_id = ? ORDER BY id DESC LIMIT ?"
            params: tuple[Any, ...] = (run_id, limit)
        else:
            sql = "SELECT * FROM llm_calls ORDER BY id DESC LIMIT ?"
            params = (limit,)
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    # Meta and counts -------------------------------------------------------

    def set_meta(self, key: str, value: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_meta(self, key: str) -> str | None:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def counts(self) -> dict[str, Any]:
        with self._conn() as conn:
            status_rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM items GROUP BY status"
            ).fetchall()
            shelf_rows = conn.execute(
                "SELECT shelf, COUNT(*) AS n FROM items WHERE shelf IS NOT NULL GROUP BY shelf"
            ).fetchall()
        return {
            "by_status": {row["status"]: row["n"] for row in status_rows},
            "by_shelf": {row["shelf"]: row["n"] for row in shelf_rows},
        }
