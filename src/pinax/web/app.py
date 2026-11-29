"""The Pinax monitor: one FastAPI app serving the live console, the shelf, and the API."""

from __future__ import annotations

import asyncio
import html
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from ..agents.librarian import Librarian
from ..agents.reader import ReaderAgent
from ..llm import LLMClient
from ..pipeline.watcher import RunSummary, Watcher, new_run_id
from ..runtime import Runtime

SHELF_ORDER = ["agents", "retrieval", "evaluation", "safety", "other"]
RELATION_LABEL = {
    "supersedes": "revises an earlier note",
    "supports": "supports a held note",
    "contradicts": "contradicts a held note",
    "adds": "adds to a held note",
}


@dataclass
class ConsoleState:
    runtime: Runtime
    task: asyncio.Task[Any] | None = None
    run_id: str = ""
    summary: RunSummary | None = None
    error: str = ""
    autostart: bool = field(default_factory=lambda: os.getenv("PINAX_AUTOSTART") == "1")

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()


def _run_view(row: dict[str, Any]) -> dict[str, Any]:
    run_id = str(row.get("run_id") or row.get("id") or "")
    started = str(row.get("started_at") or row.get("created_at") or "")
    when = ""
    if started:
        try:
            when = datetime.fromisoformat(started).strftime("%d %b, %H:%M")
        except ValueError:
            when = started[:16]
    is_seed = run_id.startswith("seed")
    return {
        "id": run_id,
        "short": run_id.replace("run_", "")[:15],
        "when": when or "unknown",
        "hash": "seed" if is_seed else run_id.rsplit("_", 1)[-1],
        "status": str(row.get("status") or "unknown"),
        "started": started[:19],
        "finished": str(row.get("finished_at") or "")[:19],
        "error": str(row.get("error") or ""),
    }


def _display_args(args: dict[str, Any]) -> dict[str, Any]:
    """Keep the audit evidence readable without putting a local path on screen."""
    shown: dict[str, Any] = {}
    for key, value in (args or {}).items():
        if key in {"path", "file", "target"} and isinstance(value, str):
            shown[key] = "…/" + Path(value).name
        elif isinstance(value, str) and len(value) > 160:
            shown[key] = value[:157] + "…"
        else:
            shown[key] = value
    return shown


def _event_view(row: dict[str, Any]) -> dict[str, Any]:
    summary = str(row.get("result_summary") or "")
    return {
        "id": int(row.get("id") or 0),
        "step": str(row.get("step") or ""),
        "tool": str(row.get("tool") or ""),
        "rule": str(row.get("rule_id") or ""),
        "status": str(row.get("status") or ""),
        "summary": summary[:400],
        "args": _display_args(row.get("args_redacted") or {}),
        "args_hash": str(row.get("args_hash") or ""),
        "result_hash": str(row.get("result_hash") or ""),
        "cost": float(row.get("cost_usd") or 0.0),
        "duration": int(row.get("duration_ms") or 0),
        "at": str(row.get("created_at") or "")[11:19],
        "item": str(row.get("item_id") or ""),
    }


def _item_view(row: dict[str, Any]) -> dict[str, Any]:
    reader = row.get("reader") or {}
    decision = row.get("decision") or {}
    item_id = str(row.get("id") or "")
    authors = [str(author) for author in (reader.get("authors") or []) if str(author).strip()]
    author_line = "Author not recorded"
    if authors:
        author_line = authors[0] + (" et al." if len(authors) > 1 else "")
    relation = str(decision.get("relation") or "")
    arxiv_id = str(row.get("arxiv_id") or "")
    url = str(row.get("url") or (f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else ""))
    return {
        "id": item_id,
        "title": str(row.get("title") or "untitled"),
        "shelf": str(row.get("shelf") or decision.get("shelf") or "other"),
        "priority": int(row.get("priority") or 5),
        "year": reader.get("year") or "",
        "version": int(row.get("version") or 0),
        "url": url,
        "authors": authors,
        "author_line": author_line,
        "claims": len(reader.get("claims") or []),
        "reason": str(row.get("quarantine_reason") or decision.get("reason") or ""),
        "status": str(row.get("status") or ""),
        "relation": relation,
        "relation_label": RELATION_LABEL.get(relation, ""),
        "related": str(decision.get("related_item_id") or ""),
        "is_revision": str(decision.get("action") or "") == "file_revision",
        "tone": sum(ord(char) for char in item_id) % 5,
    }


def _inline_markdown(text: str) -> str:
    value = html.escape(text)
    value = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", value)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", value)


def render_brief_markdown(text: str) -> str:
    """Render the brief's small, fixed markdown vocabulary without a dependency."""
    out: list[str] = []
    paragraph: list[str] = []
    items: list[str] = []
    list_tag = ""

    def flush_paragraph() -> None:
        if paragraph:
            body = " ".join(_inline_markdown(line.strip()) for line in paragraph)
            out.append(f"<p>{body}</p>")
            paragraph.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if items:
            body = "".join(f"<li>{_inline_markdown(item)}</li>" for item in items)
            out.append(f"<{list_tag}>{body}</{list_tag}>")
            items.clear()
            list_tag = ""

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush_paragraph()
            flush_list()
        elif line.startswith("## "):
            flush_paragraph()
            flush_list()
            out.append(f"<h2>{_inline_markdown(line[3:])}</h2>")
        elif line.startswith("# "):
            flush_paragraph()
            flush_list()
            out.append(f"<h1>{_inline_markdown(line[2:])}</h1>")
        elif line.startswith("- "):
            flush_paragraph()
            if list_tag and list_tag != "ul":
                flush_list()
            list_tag = "ul"
            items.append(line[2:])
        elif re.match(r"^\d+\.\s", line):
            flush_paragraph()
            if list_tag and list_tag != "ol":
                flush_list()
            list_tag = "ol"
            items.append(re.sub(r"^\d+\.\s+", "", line))
        else:
            flush_list()
            paragraph.append(line)
    flush_paragraph()
    flush_list()
    return "\n".join(out)


def create_app(runtime: Runtime | None = None) -> FastAPI:
    from ..runtime import build_runtime

    runtime = runtime or build_runtime()
    settings = runtime.settings
    state = ConsoleState(runtime=runtime)

    templates = Jinja2Templates(directory=str(settings.templates_dir))
    app = FastAPI(title="Pinax", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")

    def held_rows() -> list[dict[str, Any]]:
        """One row per work: the latest filed version wins."""
        best: dict[str, dict[str, Any]] = {}
        for row in runtime.store.list_items(status="filed", limit=500):
            key = str(row.get("arxiv_id") or row.get("id") or "")
            current = best.get(key)
            if current is None or int(row.get("version") or 0) > int(
                current.get("version") or 0
            ):
                best[key] = row
        return list(best.values())

    def quarantined_rows() -> list[dict[str, Any]]:
        return runtime.store.list_items(status="quarantined", limit=50)

    def latest_brief() -> tuple[str, str]:
        for row in runtime.store.recent_runs(50):
            run_id = str(row.get("id") or "")
            path = settings.briefs_dir / f"{run_id}.md"
            if run_id and path.exists():
                return run_id, path.read_text(encoding="utf-8")
        return "", ""

    def snapshot(run_id: str | None = None) -> dict[str, Any]:
        runs = [_run_view(row) for row in runtime.store.recent_runs(20)]
        selected = run_id or state.run_id or (runs[0]["id"] if runs else "")
        events = [
            _event_view(row) for row in runtime.store.recent_events(run_id=selected, limit=300)
        ]
        counts = runtime.store.counts()
        day = runtime.meter.day_snapshot()
        run_row = runtime.store.get_run(selected) if selected else None
        return {
            "runs": runs,
            "selected": selected,
            "events": events,
            "busy": state.busy,
            "killed": runtime.kill.is_set(),
            "counts": counts,
            "day": day,
            "run_cost": runtime.store.llm_run_cost(selected) if selected else 0.0,
            "error": state.error,
            "run_status": str((run_row or {}).get("status") or ""),
            "run_error": str((run_row or {}).get("error") or ""),
            "summary": state.summary.as_dict() if state.summary else None,
        }

    async def _run_once(run_id: str) -> None:
        gateway = runtime.gateway()
        llm = LLMClient(settings)
        reader = ReaderAgent(gateway, llm, max_chars=settings.reader_max_chars)
        librarian = Librarian(gateway, llm)
        try:
            async with AsyncSqliteSaver.from_conn_string(str(settings.checkpoints_path)) as saver:
                watcher = Watcher(
                    runtime=runtime,
                    gateway=gateway,
                    reader=reader,
                    librarian=librarian,
                    checkpointer=saver,
                )
                summary = await watcher.run_once(run_id=run_id)
            state.summary = summary
            state.run_id = summary.run_id
            state.error = summary.error
        except Exception as exc:  # noqa: BLE001 - the console must stay up when a run dies
            state.error = f"{type(exc).__name__}: {exc}"

    def start_run() -> str:
        if state.busy:
            return ""
        if runtime.kill.is_set():
            state.error = "Kill switch is set. Resume before starting a run."
            return ""
        state.error = ""
        state.summary = None
        run_id = new_run_id()
        state.run_id = run_id
        state.task = asyncio.create_task(_run_once(run_id))
        return run_id

    @app.on_event("startup")
    async def _startup() -> None:
        await runtime.kill.start()
        if state.autostart:
            await asyncio.sleep(1.5)
            start_run()

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        await runtime.kill.stop()

    @app.get("/", response_class=HTMLResponse)
    async def monitor(request: Request, run: str = "") -> HTMLResponse:
        data = snapshot(run or None)
        return templates.TemplateResponse(
            request,
            "monitor.html",
            {
                **data,
                "page": "monitor",
                "held": len(held_rows()),
                "quarantined": len(quarantined_rows()),
                "model": settings.model,
                "run_label": "this run",
            },
        )

    @app.get("/shelf", response_class=HTMLResponse)
    async def shelf(request: Request) -> HTMLResponse:
        rows = held_rows()
        rows.sort(key=lambda row: (int(row.get("priority") or 5), str(row.get("title") or "")))
        items = [_item_view(row) for row in rows]
        shelves: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            shelves.setdefault(item["shelf"], []).append(item)
        grouped = [(name, shelves[name]) for name in SHELF_ORDER if name in shelves]
        quarantined = [_item_view(row) for row in quarantined_rows()]
        latest = runtime.store.recent_runs(1)
        return templates.TemplateResponse(
            request,
            "shelf.html",
            {
                "page": "shelf",
                "grouped": grouped,
                "quarantined": quarantined,
                "held": len(items),
                "counts": runtime.store.counts(),
                "killed": runtime.kill.is_set(),
                "busy": state.busy,
                "day": runtime.meter.day_snapshot(),
                "run_cost": runtime.store.llm_run_cost(str(latest[0]["id"])) if latest else 0.0,
                "run_label": "latest run",
                "model": settings.model,
            },
        )

    @app.get("/brief", response_class=HTMLResponse)
    async def brief(request: Request) -> HTMLResponse:
        run_id, text = latest_brief()
        return templates.TemplateResponse(
            request,
            "brief.html",
            {
                "page": "brief",
                "brief_html": render_brief_markdown(text) if text else "",
                "brief_run": run_id,
                "has_brief": bool(text),
                "held": len(held_rows()),
                "quarantined": len(quarantined_rows()),
                "killed": runtime.kill.is_set(),
                "busy": state.busy,
                "day": runtime.meter.day_snapshot(),
                "run_cost": runtime.store.llm_run_cost(run_id) if run_id else 0.0,
                "run_label": "latest run",
                "model": settings.model,
            },
        )

    @app.get("/api/state")
    async def api_state(run: str = "") -> JSONResponse:
        return JSONResponse(snapshot(run or None))

    @app.post("/api/run")
    async def api_run() -> JSONResponse:
        run_id = start_run()
        return JSONResponse(
            {
                "started": bool(run_id),
                "run_id": run_id,
                "busy": state.busy,
                "error": state.error,
            }
        )

    @app.post("/api/kill")
    async def api_kill() -> JSONResponse:
        runtime.kill.trip("operator pressed stop in the console")
        return JSONResponse({"killed": True})

    @app.post("/api/resume")
    async def api_resume() -> JSONResponse:
        runtime.kill.reset()
        state.error = ""
        return JSONResponse({"killed": False})

    @app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"ok": True, "busy": state.busy, "killed": runtime.kill.is_set()})

    app.state.console = state
    return app


def main() -> int:  # convenience for `python -m pinax.web.app`
    import uvicorn

    from ..config import Settings

    settings = Settings()
    app = create_app()
    print(f"Pinax console on http://127.0.0.1:8000 (data: {settings.data_dir})")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
