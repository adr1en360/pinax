from __future__ import annotations

import pytest

from pinax.meter import Meter, MeterReading


def _reading(cost: float = 0.01) -> MeterReading:
    return MeterReading(
        run_id="run-1",
        step="read",
        model="test-model",
        prompt_tokens=10,
        completion_tokens=5,
        cost_usd=cost,
        latency_ms=100,
    )


def test_snapshot_and_remaining(meter: Meter) -> None:
    meter.record(_reading())
    snapshot = meter.snapshot("run-1")
    assert snapshot["calls"] == 1
    assert snapshot["total_tokens"] == 15
    assert snapshot["cost_usd"] == pytest.approx(0.01)
    assert snapshot["remaining_run_usd"] == pytest.approx(meter.max_run_usd - 0.01)
    assert meter.can_spend("run-1", 0.01)


def test_run_cap_blocks(meter: Meter) -> None:
    meter.record(_reading(meter.max_run_usd))
    assert not meter.can_spend("run-1", 0.01)


def test_day_snapshot(meter: Meter) -> None:
    meter.record(_reading())
    day = meter.day_snapshot()
    assert day["cost_usd"] == pytest.approx(0.01)
    assert day["remaining_day_usd"] == pytest.approx(meter.max_day_usd - 0.01)
