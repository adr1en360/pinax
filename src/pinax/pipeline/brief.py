from __future__ import annotations

from datetime import datetime
from typing import Any

from ..config import Settings
from ..gateway import Gateway
from ..models import Status, utcnow
from ..policy.capabilities import Capability

SHELF_ORDER = ["agents", "retrieval", "evaluation", "safety", "other"]


def _decision(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("decision")
    return value if isinstance(value, dict) else {}


def _reader(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("reader")
    return value if isinstance(value, dict) else {}


def _line(row: dict[str, Any]) -> str:
    decision = _decision(row)
    shelf = decision.get("shelf") or row.get("shelf") or "other"
    priority = decision.get("priority") or row.get("priority") or 5
    relation = decision.get("relation")
    related = decision.get("related_item_id")
    tail = f" — {relation} {related}" if relation and related else ""
    return f"- **{row.get('title') or 'untitled'}** · {shelf} · priority {priority}{tail}"


def render_brief(
    *,
    run_id: str,
    rows: list[dict[str, Any]],
    held_count: int,
    cost_usd: float,
    status: str,
    now: datetime | None = None,
    discovery_error: str = "",
) -> str:
    """Deterministic end-of-run brief: no model, same input gives the same text."""
    stamp = (now or utcnow()).strftime("%d %b %Y %H:%M UTC")
    filed = [row for row in rows if row["status"] == Status.FILED.value]
    revised = [row for row in filed if _decision(row).get("action") == "file_revision"]
    fresh = [row for row in filed if _decision(row).get("action") != "file_revision"]
    quarantined = [row for row in rows if row["status"] == Status.QUARANTINED.value]
    duplicates = [row for row in rows if row["status"] == Status.DUPLICATE.value]
    failed = [row for row in rows if row["status"] == Status.FAILED.value]

    lines = [
        f"# Pinax reading brief — {stamp}",
        "",
        f"Run `{run_id}` · status **{status}** · {held_count} held · ${cost_usd:.4f} spent",
        "",
    ]

    if not rows:
        if discovery_error:
            lines += [
                "## Discovery failed",
                "",
                f"Pinax could not poll its sources: {discovery_error}",
                "",
                "No item was found because the sources were never read.",
                "This is not an empty result, and it is not reported as one. The next run",
                "retries, and the failed calls are in the trace with their rule id.",
                "",
            ]
        else:
            lines += [
                "No new item was found in this run. Nothing was filed, changed or quarantined.",
                "",
                "The sources were polled and returned nothing new; this is a real empty result,",
                "not a failure to look.",
                "",
            ]

    if fresh:
        lines += ["## Filed", ""]
        lines += [_line(row) for row in sorted(fresh, key=lambda r: (_decision(r).get("priority") or 5))]
        lines += [""]
    if revised:
        lines += ["## Revised", ""]
        lines += [_line(row) for row in revised]
        lines += [""]
    if duplicates:
        lines += ["## Already held", ""]
        lines += [_line(row) for row in duplicates]
        lines += [""]
    if quarantined:
        lines += ["## Quarantined", ""]
        for row in quarantined:
            reason = row.get("quarantine_reason") or _decision(row).get("reason") or "unstated"
            lines.append(f"- **{row.get('title') or 'untitled'}** — {reason}")
        lines += ["", "Nothing from a quarantined document entered the library.", ""]
    if failed:
        lines += ["## Failed", ""]
        for row in failed:
            lines.append(f"- **{row.get('title') or 'untitled'}** — {row.get('error') or 'error'}")
        lines += [""]

    read_first = sorted(
        filed, key=lambda r: (_decision(r).get("priority") or 5, r.get("title") or "")
    )[:3]
    if read_first:
        lines += ["## Read first", ""]
        for index, row in enumerate(read_first, start=1):
            reader = _reader(row)
            summary = (reader.get("summary") or row.get("summary") or "").strip()
            lines.append(f"{index}. **{row.get('title') or 'untitled'}** — {summary[:300]}")
        lines += [""]

    reminders = [row for row in filed if _decision(row).get("reminder_date")]
    if reminders:
        lines += ["## Reminders", ""]
        for row in reminders:
            lines.append(f"- {_decision(row).get('reminder_date')} — {row.get('title')}")
        lines += [""]

    if not filed and rows:
        lines += ["## Filed", "", "Nothing was added to the library in this run.", ""]

    return "\n".join(lines).rstrip() + "\n"


async def write_brief(
    *,
    gateway: Gateway,
    settings: Settings,
    run_id: str,
    rows: list[dict[str, Any]],
    held_count: int,
    cost_usd: float,
    status: str,
    discovery_error: str = "",
):
    """Write the brief through the Gateway so the write is audited like any other."""
    text = render_brief(
        run_id=run_id,
        rows=rows,
        held_count=held_count,
        cost_usd=cost_usd,
        status=status,
        discovery_error=discovery_error,
    )
    path = settings.briefs_dir / f"{run_id}.md"

    async def write() -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    await gateway.call(
        capability=Capability.BRIEF_WRITE,
        tool="brief.write",
        args={"path": str(path), "chars": len(text)},
        fn=write,
        run_id=run_id,
        step="brief",
    )
    return path
