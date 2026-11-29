from __future__ import annotations

import secrets
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from langgraph.checkpoint.base import BaseCheckpointSaver

from ..agents.librarian import Librarian
from ..agents.reader import ReaderAgent
from ..gateway import Gateway
from ..models import RawItem, Status, make_item_id
from ..policy.errors import CostCapExceeded, KillSwitchTripped
from ..runtime import Runtime
from ..sources.arxiv import ArxivFetcher
from ..sources.keenable import KeenableSearcher
from ..sources.local import read_inbox
from .apply import apply_decision
from .brief import write_brief
from .graph import GraphDeps
from .runner import process_item


def new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"run_{stamp}_{secrets.token_hex(3)}"


@dataclass
class RunSummary:
    run_id: str
    status: str
    discovered: int = 0
    filed: int = 0
    revised: int = 0
    duplicated: int = 0
    quarantined: int = 0
    failed: int = 0
    brief_path: str = ""
    cost_usd: float = 0.0
    error: str = ""
    discovery_error: str = ""

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class Watcher:
    """One unattended run: discover, resume, read, decide, apply, brief.

    Everything the run touches goes through the Gateway: the arXiv request, the
    model calls, the library writes and the brief.
    """

    def __init__(
        self,
        *,
        runtime: Runtime,
        gateway: Gateway,
        reader: ReaderAgent,
        librarian: Librarian,
        checkpointer: BaseCheckpointSaver,
        fetcher: ArxivFetcher | None = None,
        searcher: KeenableSearcher | None = None,
    ):
        self.runtime = runtime
        self.settings = runtime.settings
        self.store = runtime.store
        self.gateway = gateway
        self.reader = reader
        self.librarian = librarian
        self.checkpointer = checkpointer
        self.fetcher = fetcher or ArxivFetcher(gateway)
        self.searcher = searcher or KeenableSearcher(
            gateway, api_key=self.settings.keenable_key()
        )

    async def _discover(
        self, run_id: str, *, include_inbox: bool
    ) -> tuple[list[RawItem], list[str]]:
        store = self.store
        found: list[RawItem] = []
        errors: list[str] = []
        seen: set[str] = set()

        def add(item: RawItem) -> None:
            if item.id in seen or store.get_item(item.id):
                return
            seen.add(item.id)
            found.append(item)

        # 1. Resume anything left pending by an earlier run before adding work.
        for row in store.pending_items(self.settings.max_items_per_run):
            item = self._item_from_row(row)
            if item:
                store.update_item(item.id, run_id=run_id)
                seen.add(item.id)
                found.append(item)

        # 2. Revision watch for the papers already on the shelves.
        held = store.held_arxiv_ids()
        if held:
            ids = [str(row["arxiv_id"]) for row in held][: self.runtime.sources.arxiv.revision_batch]
            try:
                versions = await self.fetcher.fetch_versions(arxiv_ids=ids, run_id=run_id)
            except (KillSwitchTripped, CostCapExceeded):
                raise
            except Exception as exc:  # noqa: BLE001 - revision watch failure degrades, not crashes
                versions = []
                errors.append(f"revision watch failed: {type(exc).__name__}: {exc}")
            newest: dict[str, RawItem] = {}
            for item in versions:
                current = newest.get(str(item.arxiv_id))
                if current is None or (item.version or 0) > (current.version or 0):
                    newest[str(item.arxiv_id)] = item
            for row in held:
                item = newest.get(str(row["arxiv_id"]))
                if item and (item.version or 0) > int(row["version"] or 0):
                    item.metadata["revision_of"] = row["id"]
                    item.metadata["revision_from"] = row["version"]
                    add(item)

        # 3. Local inbox: dropped links, saved documents, and the Trap Pack file.
        if include_inbox:
            for item in read_inbox(
                self.settings.inbox_dir, self.runtime.sources.inbox.patterns
            ):
                add(item)

        # 4. Keenable web search, one search per watched topic, when enabled.
        #    Ahead of the arXiv firehose on purpose: the watched topics are few
        #    and deliberate, and the run budget must not starve them.
        keenable = self.runtime.sources.keenable
        if keenable.enabled and keenable.topics:
            for topic in keenable.topics:
                try:
                    results = await self.searcher.search(
                        topic=topic,
                        max_results=keenable.max_results,
                        run_id=run_id,
                    )
                except (KillSwitchTripped, CostCapExceeded):
                    raise
                except Exception as exc:  # noqa: BLE001 - search failure degrades, not crashes
                    errors.append(f"Keenable search failed: {type(exc).__name__}: {exc}")
                    continue
                for item in results:
                    add(item)

        # 5. New submissions on the configured arXiv categories.
        try:
            fresh = await self.fetcher.fetch_new(
                categories=self.runtime.sources.arxiv.categories,
                max_results=self.runtime.sources.arxiv.max_results,
                run_id=run_id,
            )
        except (KillSwitchTripped, CostCapExceeded):
            raise
        except Exception as exc:  # noqa: BLE001 - discovery failure degrades, not crashes
            fresh = []
            errors.append(f"arXiv discovery failed: {type(exc).__name__}: {exc}")
        for item in fresh:
            if item.arxiv_id and self.store.latest_arxiv(str(item.arxiv_id)):
                continue
            add(item)

        return found, errors

    def _item_from_row(self, row: dict) -> RawItem | None:
        """Rebuild a pending item from the index. The abstract is enough to re-read."""
        try:
            return RawItem(
                id=row["id"],
                source=row["source"],
                source_id=row["source_id"],
                url=row["url"] or "",
                title=row["title"],
                authors=row.get("authors") or [],
                summary=row.get("summary") or "",
                content=row.get("summary") or "",
                arxiv_id=row.get("arxiv_id"),
                version=row.get("version"),
            )
        except Exception:  # noqa: BLE001 - malformed pending row skipped
            return None

    def _deps(self, run_id: str) -> GraphDeps:
        async def read(item: RawItem):
            return await self.reader.read(item, run_id=run_id)

        async def decide(item: RawItem, reader, library):
            return await self.librarian.decide(item, reader, library, run_id=run_id)

        async def apply(item: RawItem, reader, decision) -> None:
            await apply_decision(
                item,
                reader,
                decision,
                gateway=self.gateway,
                store=self.store,
                settings=self.settings,
                run_id=run_id,
            )

        return GraphDeps(
            store=self.store, run_id=run_id, read=read, decide=decide, apply=apply
        )

    async def run_once(
        self,
        *,
        run_id: str | None = None,
        max_items: int | None = None,
        include_inbox: bool = True,
    ) -> RunSummary:
        run_id = run_id or new_run_id()
        limit = max_items or self.settings.max_items_per_run
        summary = RunSummary(run_id=run_id, status="running")
        self.store.create_run(run_id)
        deps = self._deps(run_id)
        status = "ok"

        try:
            discovered, discovery_errors = await self._discover(
                run_id, include_inbox=include_inbox
            )
            summary.discovery_error = "; ".join(discovery_errors)[:400]
            items = discovered[:limit]
            summary.discovered = len(items)
            for item in items:
                self.store.upsert_item(item, run_id)
                failed_here = False
                try:
                    await process_item(deps=deps, item=item, checkpointer=self.checkpointer)
                except (KillSwitchTripped, CostCapExceeded):
                    raise
                except Exception as exc:  # noqa: BLE001 - isolate one bad document; keep the run alive
                    row = self.store.get_item(item.id) or {}
                    state = row.get("status")
                    if state not in {
                        Status.FILED.value,
                        Status.QUARANTINED.value,
                        Status.DUPLICATE.value,
                    }:
                        self.store.update_item(
                            item.id,
                            status=Status.FAILED.value,
                            error=f"{type(exc).__name__}: {exc}",
                        )
                        state = Status.FAILED.value
                    failed_here = state == Status.FAILED.value
                    summary.error = (
                        summary.error
                        or f"item {item.id} failed: {type(exc).__name__}: {exc}"
                    )
                row = self.store.get_item(item.id) or {}
                state = row.get("status")
                if state == Status.FILED.value:
                    action = (row.get("decision") or {}).get("action")
                    if action == "file_revision":
                        summary.revised += 1
                    else:
                        summary.filed += 1
                elif state == Status.QUARANTINED.value:
                    summary.quarantined += 1
                elif state == Status.DUPLICATE.value:
                    summary.duplicated += 1
                elif state == Status.FAILED.value and not failed_here:
                    summary.failed += 1
                if failed_here:
                    summary.failed += 1
        except KillSwitchTripped:
            status = "killed"
        except CostCapExceeded as exc:
            status = "cost_cap"
            summary.error = str(exc)
        except Exception as exc:  # noqa: BLE001 - a broken run must still leave a brief and a trace
            status = "error"
            summary.error = f"{type(exc).__name__}: {exc}"
        finally:
            if (summary.discovery_error or summary.failed or summary.error) and status == "ok":
                status = "degraded"
            summary.status = status
            summary.cost_usd = self.store.llm_run_cost(run_id)
            rows = self.store.items_for_run(run_id)
            held = len(self.store.library_index())
            try:
                path = await write_brief(
                    gateway=self.gateway,
                    settings=self.settings,
                    run_id=run_id,
                    rows=rows,
                    held_count=held,
                    cost_usd=summary.cost_usd,
                    status=status,
                    discovery_error=summary.discovery_error,
                )
                summary.brief_path = str(path)
            except Exception as exc:  # noqa: BLE001 - brief failure recorded on the run row
                summary.error = summary.error or f"brief failed: {exc}"
            self.store.finish_run(
                run_id, status, summary.error or summary.discovery_error or None
            )

        return summary


def item_id_for(arxiv_id: str, version: int) -> str:
    return make_item_id("arxiv", f"{arxiv_id}v{version}")
