from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from ..models import TERMINAL_STATUSES, AuditEvent, RawItem, Status, utcnow_iso
from .db import BaseStore, _item_row, _json


class ItemsMixin(BaseStore):
    """Items, their state transitions, edges and library views."""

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
            "error",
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

    def set_status(
        self,
        item_id: str,
        status: Status,
        *,
        run_id: str,
        reason: str = "",
        **fields: Any,
    ) -> None:
        """Update status and append a state transition to the audit log.

        Terminal states are sticky: a late error cannot turn a filed item into a
        failed one. Only a human action outside the pipeline can move it again.
        """
        row = self.get_item(item_id)
        previous = row["status"] if row else ""
        if previous in TERMINAL_STATUSES and previous != status.value:
            raise ValueError(
                f"cannot move {item_id} from terminal state {previous} to {status.value}"
            )
        self.update_item(item_id, status=status.value, run_id=run_id, **fields)
        if previous != status.value:
            self.log_event(
                AuditEvent(
                    run_id=run_id,
                    item_id=item_id,
                    step="state",
                    tool="state.transition",
                    capability="state",
                    rule_id="R-STATE",
                    status="ok",
                    args_redacted={
                        "from": previous,
                        "to": status.value,
                        "reason": reason,
                    },
                )
            )

    def pending_items(
        self,
        limit: int = 20,
        *,
        include_failed: bool = False,
    ) -> list[dict[str, Any]]:
        statuses = [Status.DISCOVERED.value, Status.READ.value, Status.DECIDED.value]
        if include_failed:
            statuses.append(Status.FAILED.value)
        placeholders = ",".join("?" for _ in statuses)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM items WHERE status IN ({placeholders}) "
                "ORDER BY created_at ASC LIMIT ?",
                (*statuses, limit),
            ).fetchall()
        return [_item_row(row) for row in rows]

    def items_for_run(self, run_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM items WHERE run_id = ? ORDER BY created_at ASC LIMIT ?",
                (run_id, limit),
            ).fetchall()
        return [_item_row(row) for row in rows]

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

    # Counts ----------------------------------------------------------------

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
