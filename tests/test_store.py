from __future__ import annotations

import pytest

from pinax.meter import Meter, MeterReading
from pinax.models import AuditEvent, RawItem, ReaderOutput, Source, Status
from pinax.store import Store


def _item(source_id: str = "2501.00001v1") -> RawItem:
    return RawItem(
        source=Source.ARXIV,
        source_id=source_id,
        title="A test paper",
        content="A short abstract about filing papers.",
        arxiv_id="2501.00001",
        version=1,
    )


def test_upsert_is_idempotent(store: Store) -> None:
    item = _item()
    assert store.upsert_item(item, "run-1") is True
    assert store.upsert_item(item, "run-1") is False
    row = store.get_item(item.id)
    assert row is not None
    assert row["title"] == "A test paper"
    assert row["status"] == Status.DISCOVERED.value


def test_update_and_edges(store: Store) -> None:
    item = _item()
    store.upsert_item(item)
    reader = ReaderOutput(
        title=item.title,
        summary="Files papers.",
        claims=[{"text": "It files papers.", "evidence": "abstract"}],
        year=2026,
    )
    store.update_item(
        item.id,
        status=Status.FILED.value,
        shelf="agents",
        priority=2,
        reader_json=reader,
    )
    row = store.get_item(item.id)
    assert row is not None
    assert row["status"] == Status.FILED.value
    assert row["reader"]["claims"][0]["text"] == "It files papers."

    assert store.add_edge(item.id, "held-1", "adds_to", "same topic") is True
    assert store.add_edge(item.id, "held-1", "adds_to", "same topic") is False
    edges = store.list_edges(item.id)
    assert len(edges) == 1
    assert edges[0]["type"] == "adds_to"


def test_held_arxiv_and_library_index(store: Store) -> None:
    item = _item()
    store.upsert_item(item)
    reader = ReaderOutput(
        title=item.title,
        summary="Files papers.",
        claims=[{"text": "It files papers."}],
        year=2026,
    )
    store.update_item(
        item.id,
        status=Status.FILED.value,
        shelf="agents",
        priority=1,
        reader_json=reader,
    )
    held = store.held_arxiv_ids()
    assert held == [{"id": item.id, "arxiv_id": "2501.00001", "version": 1}]
    index = store.library_index()
    assert index[0]["id"] == item.id
    assert index[0]["claims"] == ["It files papers."]


def test_audit_and_meter(store: Store, meter: Meter) -> None:
    store.create_run("run-1")
    store.log_event(
        AuditEvent(
            run_id="run-1",
            step="read",
            tool="fake",
            capability="llm.read",
            rule_id="R-ALLOW",
            status="ok",
            cost_usd=0.01,
        )
    )
    assert store.run_cost("run-1") == pytest.approx(0.01)

    meter.record(
        MeterReading(
            run_id="run-1",
            step="read",
            model="test-model",
            prompt_tokens=10,
            completion_tokens=5,
            cost_usd=0.01,
            latency_ms=120,
        )
    )
    snapshot = meter.snapshot("run-1")
    assert snapshot["calls"] == 1
    assert snapshot["total_tokens"] == 15
    assert snapshot["cost_usd"] == pytest.approx(0.01)
    assert snapshot["avg_latency_ms"] == pytest.approx(120)
    assert len(meter.recent("run-1")) == 1
