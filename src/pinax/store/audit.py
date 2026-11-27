from __future__ import annotations

from typing import Any

from ..models import AuditEvent, utcnow_iso
from .db import BaseStore, _event_row, _json


class AuditMixin(BaseStore):
    """Runs, the audit trail, cost rollups and small metadata keys."""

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

    def event_summary(self, run_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT rule_id, status, COUNT(*) AS n,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd
                FROM events WHERE run_id = ?
                GROUP BY rule_id, status
                ORDER BY rule_id, status
                """,
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    # Meta ------------------------------------------------------------------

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
