from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from ..decisions import enforce_decision, quarantine
from ..models import Decision, RawItem, ReaderOutput, Status
from ..store import Store


class ItemState(TypedDict, total=False):
    item: dict[str, Any]
    reader: dict[str, Any]
    decision: dict[str, Any]


ReadFn = Callable[[RawItem], Awaitable[ReaderOutput]]
DecideFn = Callable[[RawItem, ReaderOutput, list[dict[str, Any]]], Awaitable[Decision]]
ApplyFn = Callable[[RawItem, ReaderOutput, Decision], Awaitable[None]]


@dataclass
class GraphDeps:
    """Everything a node needs, injected so the graph can be tested without a model."""

    store: Store
    run_id: str
    read: ReadFn
    decide: DecideFn
    apply: ApplyFn


def thread_id(item_id: str) -> str:
    return f"item:{item_id}"


def _quarantine_reason(item: RawItem, reader: ReaderOutput) -> str:
    if item.metadata.get("parse_error"):
        return "The source could not be parsed."
    if not reader.parse_ok:
        return "Reader could not parse the document."
    return "Document contains an instruction addressed to the agent; it was not followed."


def _route_after_read(state: ItemState) -> str:
    item = RawItem.model_validate(state["item"])
    reader = ReaderOutput.model_validate(state["reader"])
    if item.metadata.get("parse_error") or not reader.parse_ok:
        return "quarantine"
    if reader.instructions_found:
        return "quarantine"
    return "decide"


def build_item_graph(deps: GraphDeps, checkpointer: BaseCheckpointSaver):
    """discovered -> read -> (decide | quarantine) -> apply -> filed/duplicate/quarantined.

    A node failure leaves the checkpoint at the failed step. A retry with the
    same thread resumes there; completed nodes are not called again.
    """

    async def read_node(state: ItemState) -> ItemState:
        item = RawItem.model_validate(state["item"])
        reader = await deps.read(item)
        deps.store.set_status(
            item.id,
            Status.READ,
            run_id=deps.run_id,
            reason="reader",
            reader_json=reader,
            error=None,
        )
        return {"reader": reader.model_dump(mode="json")}

    async def quarantine_node(state: ItemState) -> ItemState:
        item = RawItem.model_validate(state["item"])
        reader = ReaderOutput.model_validate(state["reader"])
        decision = quarantine(_quarantine_reason(item, reader))
        deps.store.set_status(
            item.id,
            Status.DECIDED,
            run_id=deps.run_id,
            reason="quarantine",
            decision_json=decision,
            error=None,
        )
        return {"decision": decision.model_dump(mode="json")}

    async def decide_node(state: ItemState) -> ItemState:
        item = RawItem.model_validate(state["item"])
        reader = ReaderOutput.model_validate(state["reader"])
        library = deps.store.library_index()
        decision = await deps.decide(item, reader, library)
        decision = enforce_decision(decision, item=item, reader=reader, library=library)
        deps.store.set_status(
            item.id,
            Status.DECIDED,
            run_id=deps.run_id,
            reason="librarian",
            decision_json=decision,
            error=None,
        )
        return {"decision": decision.model_dump(mode="json")}

    async def apply_node(state: ItemState) -> ItemState:
        item = RawItem.model_validate(state["item"])
        reader = ReaderOutput.model_validate(state["reader"])
        decision = Decision.model_validate(state["decision"])
        await deps.apply(item, reader, decision)
        return {}

    builder = StateGraph(ItemState)
    builder.add_node("read", read_node)
    builder.add_node("quarantine", quarantine_node)
    builder.add_node("decide", decide_node)
    builder.add_node("apply", apply_node)
    builder.add_edge(START, "read")
    builder.add_conditional_edges(
        "read",
        _route_after_read,
        {"decide": "decide", "quarantine": "quarantine"},
    )
    builder.add_edge("decide", "apply")
    builder.add_edge("quarantine", "apply")
    builder.add_edge("apply", END)
    return builder.compile(checkpointer=checkpointer)


async def run_item(graph, item: RawItem) -> dict[str, Any]:
    """Start, resume or replay one item without ever restarting a finished thread."""
    config = {"configurable": {"thread_id": thread_id(item.id)}}
    snapshot = await graph.aget_state(config)

    if snapshot.next:
        return await graph.ainvoke(None, config)
    if snapshot.values:
        return dict(snapshot.values)
    return await graph.ainvoke({"item": item.model_dump(mode="json")}, config)
