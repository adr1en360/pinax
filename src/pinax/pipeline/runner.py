from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver

from ..models import TERMINAL_STATUSES, RawItem, Status
from ..policy.errors import CostCapExceeded, KillSwitchTripped
from .graph import GraphDeps, build_item_graph, run_item


async def process_item(
    *,
    deps: GraphDeps,
    item: RawItem,
    checkpointer: BaseCheckpointSaver,
) -> dict[str, Any]:
    """Run one item and classify failures without destroying resumable state.

    A kill or a cost cap leaves the item pending: the run stops, the item can
    resume. Any other error marks the item failed, but never over a terminal
    state written by a late apply.
    """
    row = deps.store.get_item(item.id)
    if row and row["status"] in TERMINAL_STATUSES:
        return {
            "item": item.model_dump(mode="json"),
            "reader": row.get("reader"),
            "decision": row.get("decision"),
        }

    graph = build_item_graph(deps, checkpointer)
    try:
        return await run_item(graph, item)
    except (KillSwitchTripped, CostCapExceeded):
        raise
    except Exception as exc:
        row = deps.store.get_item(item.id)
        if not row or row["status"] not in TERMINAL_STATUSES:
            deps.store.set_status(
                item.id,
                Status.FAILED,
                run_id=deps.run_id,
                reason="error",
                error=f"{type(exc).__name__}: {exc}",
            )
        raise
