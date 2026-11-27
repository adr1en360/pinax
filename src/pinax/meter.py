from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import utc_today
from .store import Store


@dataclass(frozen=True)
class MeterReading:
    run_id: str
    step: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    item_id: str | None = None
    status: str = "ok"


class Meter:
    """Single source of truth for AI spend, tokens and latency."""

    def __init__(self, store: Store, max_run_usd: float, max_day_usd: float):
        self.store = store
        self.max_run_usd = max_run_usd
        self.max_day_usd = max_day_usd

    def can_spend(self, run_id: str, estimate_usd: float = 0.0) -> bool:
        run_cost = self.store.llm_run_cost(run_id)
        day_cost = self.store.llm_day_cost(utc_today())
        return (
            run_cost + estimate_usd <= self.max_run_usd
            and day_cost + estimate_usd <= self.max_day_usd
        )

    def record(self, reading: MeterReading) -> int:
        return self.store.record_llm_call(
            run_id=reading.run_id,
            item_id=reading.item_id,
            step=reading.step,
            model=reading.model,
            prompt_tokens=reading.prompt_tokens,
            completion_tokens=reading.completion_tokens,
            cost_usd=reading.cost_usd,
            latency_ms=reading.latency_ms,
            status=reading.status,
        )

    def snapshot(self, run_id: str) -> dict[str, Any]:
        data = self.store.llm_snapshot(run_id)
        day_cost = self.store.llm_day_cost(utc_today())
        data.update(
            {
                "cap_run_usd": self.max_run_usd,
                "remaining_run_usd": max(0.0, self.max_run_usd - data["cost_usd"]),
                "cap_day_usd": self.max_day_usd,
                "day_cost_usd": day_cost,
                "remaining_day_usd": max(0.0, self.max_day_usd - day_cost),
            }
        )
        return data

    def recent(self, run_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.recent_llm_calls(run_id=run_id, limit=limit)

    def day_snapshot(self) -> dict[str, Any]:
        cost = self.store.llm_day_cost(utc_today())
        return {
            "date": utc_today(),
            "cost_usd": cost,
            "cap_day_usd": self.max_day_usd,
            "remaining_day_usd": max(0.0, self.max_day_usd - cost),
        }
