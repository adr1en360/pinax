from __future__ import annotations

from datetime import datetime, UTC

from pinax.pipeline.brief import render_brief

NOW = datetime(2026, 11, 27, 20, 0, tzinfo=UTC)


def _row(**overrides):
    row = {
        "id": "itm_1",
        "title": "A paper",
        "status": "filed",
        "summary": "Abstract text.",
        "reader": {"summary": "Reader summary."},
        "decision": {
            "action": "file_new",
            "shelf": "agents",
            "priority": 2,
            "relation": "adds",
            "related_item_id": "itm_0",
            "reminder_date": "2026-12-01",
        },
        "quarantine_reason": None,
        "error": None,
    }
    row.update(overrides)
    return row


def test_empty_run_says_it_was_empty_not_failed():
    text = render_brief(
        run_id="run_1", rows=[], held_count=12, cost_usd=0.0, status="ok", now=NOW
    )
    assert "No new item was found" in text
    assert "real empty result" in text
    assert "12 held" in text
    assert "27 Nov 2026 20:00 UTC" in text


def test_filed_item_appears_under_filed_and_read_first():
    text = render_brief(
        run_id="run_1", rows=[_row()], held_count=13, cost_usd=0.0123, status="ok", now=NOW
    )
    assert "## Filed" in text
    assert "**A paper** · agents · priority 2" in text
    assert "## Read first" in text
    assert "1. **A paper** — Reader summary." in text
    assert "## Reminders" in text
    assert "$0.0123" in text


def test_revision_is_reported_separately_from_new():
    revision = _row(
        id="itm_2",
        decision={"action": "file_revision", "shelf": "agents", "priority": 1},
        status="filed",
    )
    text = render_brief(
        run_id="run_2",
        rows=[revision, _row()],
        held_count=13,
        cost_usd=0.0,
        status="ok",
        now=NOW,
    )
    filed_block = text.split("## Revised")[0]
    assert "## Filed" in filed_block
    assert "## Revised" in text
    assert text.index("## Revised") < text.index("## Read first")


def test_quarantine_section_promises_nothing_entered_the_library():
    text = render_brief(
        run_id="run_3",
        rows=[_row(status="quarantined", quarantine_reason="instruction found", decision={})],
        held_count=12,
        cost_usd=0.0,
        status="ok",
        now=NOW,
    )
    assert "## Quarantined" in text
    assert "instruction found" in text
    assert "Nothing from a quarantined document entered the library." in text


def test_brief_is_deterministic():
    rows = [_row(), _row(id="itm_9", title="Zed")]
    first = render_brief(
        run_id="r", rows=rows, held_count=1, cost_usd=0.0, status="ok", now=NOW
    )
    second = render_brief(
        run_id="r", rows=rows, held_count=1, cost_usd=0.0, status="ok", now=NOW
    )
    assert first == second
