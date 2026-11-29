from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..gateway import Gateway
from ..models import (
    Action,
    Claim,
    Decision,
    RawItem,
    ReaderOutput,
    Relation,
    Shelf,
    Source,
    Status,
)
from ..policy.capabilities import Capability
from ..runtime import Runtime
from .apply import render_library_note

SEED_RUN_PREFIX = "seed"


def load_seed(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get("items", payload) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise ValueError(f"{path} does not contain a list of seed items")  # noqa: TRY004
    return entries


def _item_from_seed(entry: dict[str, Any]) -> RawItem:
    arxiv_id = str(entry["arxiv_id"])
    version = int(entry.get("version", 1))
    return RawItem(
        source=Source.ARXIV,
        source_id=f"{arxiv_id}v{version}",
        arxiv_id=arxiv_id,
        version=version,
        url=f"https://arxiv.org/abs/{arxiv_id}v{version}",
        title=str(entry["title"]),
        authors=list(entry.get("authors", [])),
        summary=str(entry.get("summary", "")),
        content=str(entry.get("summary", "")),
        content_type="text/plain",
        metadata={"seeded": True},
    )


def _reader_from_seed(entry: dict[str, Any]) -> ReaderOutput:
    return ReaderOutput(
        title=str(entry["title"]),
        authors=list(entry.get("authors", [])),
        summary=str(entry.get("summary", "")),
        topics=list(entry.get("topics", [])),
        claims=[Claim(**claim) for claim in entry.get("claims", [])],
        year=entry.get("year"),
        identifiers={"arxiv": str(entry["arxiv_id"])},
        parse_ok=True,
        tainted=False,
    )


def _decision_from_seed(entry: dict[str, Any]) -> Decision:
    return Decision(
        action=Action.FILE_NEW,
        shelf=Shelf(str(entry.get("shelf", "other"))),
        priority=int(entry.get("priority", 3)),
        relation=Relation.NONE,
        reason="Seeded library entry: held before this run.",
        confidence=1.0,
    )


async def seed_library(
    *,
    runtime: Runtime,
    gateway: Gateway,
    path: Path | None = None,
) -> dict[str, int]:
    """Load the starting library. Seeding is trusted config, not fetched content.

    It is still written through the Gateway so the audit trail covers it.
    """
    settings = runtime.settings
    entries = load_seed(path or settings.seed_path)
    run_id = f"{SEED_RUN_PREFIX}_{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"
    if not runtime.store.get_run(run_id):
        runtime.store.create_run(run_id)

    added = skipped = 0
    for entry in entries:
        item = _item_from_seed(entry)
        if runtime.store.get_item(item.id):
            skipped += 1
            continue
        reader = _reader_from_seed(entry)
        decision = _decision_from_seed(entry)
        runtime.store.upsert_item(item, run_id)
        path_out = settings.library_dir / decision.shelf.value / f"{item.id}.md"
        note = render_library_note(item, reader, decision, run_id)

        async def write(target: Path = path_out, text: str = note) -> str:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            return str(target)

        await gateway.call(
            capability=Capability.FS_WRITE_LIBRARY,
            tool="file.write",
            args={"path": str(path_out), "chars": len(note)},
            fn=write,
            run_id=run_id,
            step="seed",
            item_id=item.id,
            tainted=True,
        )
        runtime.store.set_status(
            item.id,
            Status.FILED,
            run_id=run_id,
            reason="seed",
            reader_json=reader,
            decision_json=decision,
            shelf=decision.shelf.value,
            priority=decision.priority,
            reminder_date=decision.reminder_date,
            revision_of=None,
            quarantine_reason=None,
            error=None,
        )
        added += 1

    runtime.store.finish_run(run_id, "ok")
    return {"added": added, "skipped": skipped, "total": len(entries)}
