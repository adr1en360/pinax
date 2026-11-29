from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pinax.pipeline.brief import render_brief

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)


def test_empty_run_still_says_it_was_empty():
    text = render_brief(
        run_id="r", rows=[], held_count=12, cost_usd=0.0, status="ok", now=NOW
    )
    assert "real empty result" in text
    assert "Discovery failed" not in text


def test_failed_discovery_is_never_reported_as_an_empty_result():
    text = render_brief(
        run_id="r",
        rows=[],
        held_count=12,
        cost_usd=0.0,
        status="degraded",
        now=NOW,
        discovery_error="arXiv discovery failed: TimeoutError",
    )
    assert "## Discovery failed" in text
    assert "TimeoutError" in text
    assert "not an empty result" in text
    assert "real empty result" not in text
    assert "degraded" in text


def test_discovery_error_is_ignored_when_items_were_processed():
    row = {
        "id": "itm_1",
        "title": "A paper",
        "status": "filed",
        "summary": "",
        "reader": {"summary": "s"},
        "decision": {"action": "file_new", "shelf": "agents", "priority": 2},
        "quarantine_reason": None,
        "error": None,
    }
    text = render_brief(
        run_id="r",
        rows=[row],
        held_count=13,
        cost_usd=0.001,
        status="degraded",
        now=NOW,
        discovery_error="revision watch failed: TimeoutError",
    )
    assert "## Filed" in text
    assert "## Discovery failed" not in text
