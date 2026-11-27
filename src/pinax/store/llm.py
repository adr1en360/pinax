from __future__ import annotations

from typing import Any

from ..models import utcnow_iso
from .db import BaseStore


class LLMMixin(BaseStore):
    """The AI meter's durable record: one row per model call."""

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

    def recent_llm_calls(
        self, run_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        if run_id:
            sql = "SELECT * FROM llm_calls WHERE run_id = ? ORDER BY id DESC LIMIT ?"
            params: tuple[Any, ...] = (run_id, limit)
        else:
            sql = "SELECT * FROM llm_calls ORDER BY id DESC LIMIT ?"
            params = (limit,)
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
