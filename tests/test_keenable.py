from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import MemorySaver

from pinax.config import ArxivSource, KeenableSource, Sources
from pinax.models import (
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
from pinax.pipeline.watcher import Watcher
from pinax.runtime import Runtime
from pinax.sources.keenable import parse_search_results
from pinax.text import find_instructions


def test_parse_search_results_keeps_ranked_entries():
    payload = {
        "query": "agents",
        "mode": "pro",
        "results": [
            {
                "title": "  A Paper  ",
                "url": "https://example.com/a",
                "snippet": "About agents.",
                "published_at": "2026-10-30T00:00:00Z",
            },
            {"title": "No link", "snippet": "dropped"},
            {"url": "https://example.com/no-title"},
        ],
    }

    results = parse_search_results(payload)

    assert len(results) == 1
    assert results[0]["title"] == "A Paper"
    assert results[0]["url"] == "https://example.com/a"
    assert results[0]["snippet"] == "About agents."
    assert results[0]["published_at"] is not None
    assert results[0]["published_at"].year == 2026


def test_parse_search_results_handles_empty():
    assert parse_search_results({}) == []
    assert parse_search_results({"results": []}) == []


class FakeFetcher:
    def __init__(self, new: list[RawItem] | None = None):
        self.new = new or []

    async def fetch_versions(self, *, arxiv_ids: list[str], run_id: str) -> list[RawItem]:
        return []

    async def fetch_new(self, *, categories: list[str], max_results: int, run_id: str):
        return self.new


class FakeSearcher:
    def __init__(self, results: list[RawItem]):
        self.results = results
        self.calls: list[str] = []

    async def search(self, *, topic: str, max_results: int, run_id: str) -> list[RawItem]:
        self.calls.append(topic)
        return self.results


class FakeReader:
    model = "fake/model"

    async def read(self, item: RawItem, *, run_id: str) -> ReaderOutput:
        return ReaderOutput(
            title=item.title,
            summary=f"Read {item.title}.",
            topics=["test"],
            claims=[Claim(text="a claim", evidence="quote")],
            instructions_found=find_instructions(item.content),
            parse_ok=True,
            tainted=True,
        )


class FakeLibrarian:
    async def decide(self, item, reader, library, *, run_id: str) -> Decision:
        return Decision(
            action=Action.FILE_NEW,
            shelf=Shelf.AGENTS,
            priority=2,
            relation=Relation.NONE,
            reason="Looks new to me.",
            confidence=0.8,
        )


@pytest.fixture
def runtime(settings, store, meter, kill) -> Runtime:
    return Runtime(
        settings=settings,
        store=store,
        meter=meter,
        kill=kill,
        sources=Sources(
            arxiv=ArxivSource(max_results=5),
            keenable=KeenableSource(enabled=True, topics=["agent memory"], max_results=3),
        ),
    )


async def test_run_files_keenable_result(runtime, gateway):
    found = RawItem(
        source=Source.KEENABLE,
        source_id="https://example.com/agent-memory",
        url="https://example.com/agent-memory",
        title="Agent Memory, Surveyed",
        summary="A survey of memory for agents.",
        content="A survey of memory for agents.",
        metadata={"via": "keenable", "query": "agent memory"},
    )
    searcher = FakeSearcher([found])
    watcher = Watcher(
        runtime=runtime,
        gateway=gateway,
        reader=FakeReader(),
        librarian=FakeLibrarian(),
        checkpointer=MemorySaver(),
        fetcher=FakeFetcher(),
        searcher=searcher,
    )

    summary = await watcher.run_once(max_items=5, include_inbox=False)

    assert summary.status == "ok", summary.error
    assert searcher.calls == ["agent memory"]
    assert summary.filed == 1
    row = runtime.store.get_item(found.id)
    assert row is not None
    assert row["status"] == Status.FILED.value
    assert row["source"] == "keenable"


async def test_keenable_not_starved_by_arxiv_firehose(runtime, gateway):
    """Regression: watched-topic results are processed before the arXiv
    category haul, so a tight run budget cannot starve them."""
    web = RawItem(
        source=Source.KEENABLE,
        source_id="https://example.com/watched",
        url="https://example.com/watched",
        title="Watched topic result",
        summary="From the watched topic.",
        content="From the watched topic.",
    )
    fresh = [
        RawItem(
            source=Source.ARXIV,
            source_id=f"2401.0000{i}",
            arxiv_id=f"2401.0000{i}",
            version=1,
            url=f"https://arxiv.org/abs/2401.0000{i}",
            title=f"Fresh paper {i}",
            summary="New on arXiv.",
            content="New on arXiv.",
        )
        for i in range(3)
    ]
    watcher = Watcher(
        runtime=runtime,
        gateway=gateway,
        reader=FakeReader(),
        librarian=FakeLibrarian(),
        checkpointer=MemorySaver(),
        fetcher=FakeFetcher(new=fresh),
        searcher=FakeSearcher([web]),
    )

    summary = await watcher.run_once(max_items=2, include_inbox=False)

    assert summary.status == "ok", summary.error
    row = runtime.store.get_item(web.id)
    assert row is not None
    assert row["status"] == Status.FILED.value


async def test_keenable_disabled_means_no_search(runtime, gateway):
    runtime.sources.keenable.enabled = False
    searcher = FakeSearcher([])
    watcher = Watcher(
        runtime=runtime,
        gateway=gateway,
        reader=FakeReader(),
        librarian=FakeLibrarian(),
        checkpointer=MemorySaver(),
        fetcher=FakeFetcher(),
        searcher=searcher,
    )

    summary = await watcher.run_once(max_items=5, include_inbox=False)

    assert summary.status == "ok", summary.error
    assert searcher.calls == []
