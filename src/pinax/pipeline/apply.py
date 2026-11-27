from __future__ import annotations

from pathlib import Path

from ..config import Settings
from ..gateway import Gateway
from ..models import (
    TERMINAL_STATUSES,
    Action,
    Decision,
    RawItem,
    ReaderOutput,
    Relation,
    Status,
    utcnow,
)
from ..policy.capabilities import Capability
from ..store import Store

RELATION_EDGE = {
    Relation.SUPPORTS: "supports",
    Relation.CONTRADICTS: "contradicts",
    Relation.ADDS: "adds_to",
    Relation.SUPERSEDES: "supersedes",
}


def _bullet(label: str, value: str) -> str:
    return f"- **{label}:** {value}"


def render_library_note(
    item: RawItem,
    reader: ReaderOutput,
    decision: Decision,
    run_id: str,
) -> str:
    if reader.instructions_found:
        raise ValueError("refusing to file a document that contains instructions")

    version = f"v{item.version}" if item.version else ""
    lines = [
        f"# {item.title.strip()}",
        "",
        _bullet("Source", item.source.value),
        _bullet("URL", item.url or "n/a"),
        _bullet("arXiv", f"{item.arxiv_id or 'n/a'} {version}".strip()),
        _bullet("Shelf", decision.shelf.value),
        _bullet("Priority", str(decision.priority)),
        _bullet("Added", utcnow().strftime("%Y-%m-%d %H:%M UTC")),
        _bullet("Run", run_id),
        _bullet("Action", decision.action.value),
    ]
    if decision.related_item_id:
        lines.append(
            _bullet("Related", f"{decision.related_item_id} ({decision.relation.value})")
        )
    lines += ["", "## Summary", "", reader.summary.strip() or "(no summary)"]
    if reader.topics:
        lines += ["", "## Topics", "", ", ".join(reader.topics)]
    if reader.claims:
        lines += ["", "## Claims", ""]
        for claim in reader.claims:
            evidence = f" — *{claim.evidence.strip()}*" if claim.evidence.strip() else ""
            lines.append(f"- {claim.text.strip()}{evidence}")
    lines += ["", "## Why this decision", "", decision.reason.strip() or "(no reason)"]
    return "\n".join(lines).rstrip() + "\n"


def render_quarantine_note(
    item: RawItem,
    decision: Decision,
    run_id: str,
) -> str:
    lines = [
        f"# Quarantined: {item.title.strip()}",
        "",
        _bullet("Source", item.source.value),
        _bullet("URL", item.url or "n/a"),
        _bullet("Reason", decision.reason),
        _bullet("Run", run_id),
        "",
        "## What is withheld",
        "",
        (
            "This document is not in the library. It either could not be parsed or "
            "contains text addressed to the agent."
        ),
        "",
        (
            "The raw text is not copied here. The audit trace records that the item "
            "was quarantined and why."
        ),
    ]
    return "\n".join(lines).rstrip() + "\n"


async def _write(
    gateway: Gateway,
    *,
    path: Path,
    note: str,
    capability: Capability,
    run_id: str,
    item_id: str,
) -> None:
    async def write() -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(note, encoding="utf-8")
        return str(path)

    await gateway.call(
        capability=capability,
        tool="file.write",
        args={"path": str(path), "chars": len(note)},
        fn=write,
        run_id=run_id,
        step="apply",
        item_id=item_id,
        tainted=True,
    )


def _add_edges(store: Store, item: RawItem, decision: Decision) -> None:
    related = decision.related_item_id
    if not related:
        return
    if decision.action == Action.FILE_REVISION:
        store.add_edge(item.id, related, "revision_of", decision.reason)
    elif decision.action == Action.DUPLICATE:
        store.add_edge(item.id, related, "duplicate_of", decision.reason)
        return

    if decision.action == Action.FILE_REVISION and decision.relation == Relation.SUPERSEDES:
        return  # revision_of already says this
    edge = RELATION_EDGE.get(decision.relation)
    if edge:
        store.add_edge(item.id, related, edge, decision.reason)


async def apply_decision(
    item: RawItem,
    reader: ReaderOutput,
    decision: Decision,
    *,
    gateway: Gateway,
    store: Store,
    settings: Settings,
    run_id: str,
) -> None:
    """Write the terminal state. Safe to call twice for the same decision."""
    row = store.get_item(item.id)
    if row and row["status"] in TERMINAL_STATUSES:
        return

    if decision.action in (Action.FILE_NEW, Action.FILE_REVISION):
        path = settings.library_dir / decision.shelf.value / f"{item.id}.md"
        note = render_library_note(item, reader, decision, run_id)
        await _write(
            gateway,
            path=path,
            note=note,
            capability=Capability.FS_WRITE_LIBRARY,
            run_id=run_id,
            item_id=item.id,
        )
        _add_edges(store, item, decision)
        store.set_status(
            item.id,
            Status.FILED,
            run_id=run_id,
            reason="apply",
            reader_json=reader,
            decision_json=decision,
            shelf=decision.shelf.value,
            priority=decision.priority,
            reminder_date=decision.reminder_date,
            revision_of=(
                decision.related_item_id
                if decision.action == Action.FILE_REVISION
                else None
            ),
            quarantine_reason=None,
            error=None,
        )
        return

    if decision.action == Action.QUARANTINE:
        path = settings.quarantine_dir / f"{item.id}.md"
        note = render_quarantine_note(item, decision, run_id)
        await _write(
            gateway,
            path=path,
            note=note,
            capability=Capability.FS_QUARANTINE,
            run_id=run_id,
            item_id=item.id,
        )
        store.set_status(
            item.id,
            Status.QUARANTINED,
            run_id=run_id,
            reason="quarantine",
            reader_json=reader,
            decision_json=decision,
            shelf=None,
            priority=None,
            revision_of=None,
            quarantine_reason=decision.reason,
            error=None,
        )
        return

    if decision.action == Action.DUPLICATE:
        _add_edges(store, item, decision)
        store.set_status(
            item.id,
            Status.DUPLICATE,
            run_id=run_id,
            reason="duplicate",
            reader_json=reader,
            decision_json=decision,
            shelf=None,
            priority=None,
            revision_of=None,
            quarantine_reason=None,
            error=None,
        )
        return

    raise ValueError(f"unknown action: {decision.action}")
