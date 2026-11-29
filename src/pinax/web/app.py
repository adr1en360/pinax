"""The Pinax monitor: one FastAPI app serving the live console, the shelf, and the API."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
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
from ..pipeline.watcher import RunSummary, Watcher
from ..runtime import Runtime

STATUS_ORDER = ["running", "ok", "killed", "cost_cap", "error"]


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
    return {
        "id": run_id,
        "short": run_id.replace("run_", "")[:15],
        "status": str(row.get("status") or "unknown"),
        "started": str(row.get("started_at") or row.get("created_at") or "")[:19],
        "finished": str(row.get("finished_at") or "")[:19],
        "error": str(row.get("error") or ""),
    }


def _event_view(row: dict[str, Any]) -> dict[str, Any]:
    summary = str(row.get("result_summary") or "")
    return {
        "id": int(row.get("id") or 0),
        "step": str(row.get("step") or ""),
        "tool": str(row.get("tool") or ""),
        "rule": str(row.get("rule_id") or ""),
        "status": str(row.get("status") or ""),
        "summary": summary[:400],
        "args": row.get("args_redacted") or {},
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
    return {
        "id": str(row.get("id") or ""),
        "title": str(row.get("title") or "untitled"),
        "shelf": str(row.get("shelf") or "other"),
        "priority": row.get("priority") or 5,
        "year": reader.get("year") or "",
        "claims": len(reader.get("claims") or []),
        "reason": str(row.get("quarantine_reason") or decision.get("reason") or ""),
        "status": str(row.get("status") or ""),
        "relation": str(decision.get("relation") or ""),
        "related": str(decision.get("related_item_id") or ""),
    }


def create_app(runtime: Runtime | None = None) -> FastAPI:
    from ..runtime import build_runtime

    runtime = runtime or build_runtime()
    settings = runtime.settings
    state = ConsoleState(runtime=runtime)

    templates = Jinja2Templates(directory=str(settings.templates_dir))
    app = FastAPI(title="Pinax", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")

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
            "run_error": str((run_row or {}).get("error") or ""),
            "summary": state.summary.as_dict() if state.summary else None,
        }

    async def _run_once() -> None:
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
                summary = await watcher.run_once()
            state.summary = summary
            state.run_id = summary.run_id
            state.error = summary.error
        except Exception as exc:  # the console must stay up even when a run dies
            state.error = f"{type(exc).__name__}: {exc}"

    def start_run() -> bool:
        if state.busy:
            return False
        if runtime.kill.is_set():
            state.error = "Kill switch is set. Resume before starting a run."
            return False
        state.error = ""
        state.summary = None
        state.task = asyncio.create_task(_run_once())
        return True

    @app.on_event("startup")
    async def _startup() -> None:
        if state.autostart:
            await asyncio.sleep(1.5)
            start_run()

    @app.get("/", response_class=HTMLResponse)
    async def monitor(request: Request, run: str = "") -> HTMLResponse:
        data = snapshot(run or None)
        return templates.TemplateResponse(
            request,
            "monitor.html",
            {
                **data,
                "page": "monitor",
                "held": len(runtime.store.library_index()),
                "quarantined": len(runtime.store.list_items(status="quarantined", limit=50)),
                "model": settings.model,
            },
        )

    @app.get("/shelf", response_class=HTMLResponse)
    async def shelf(request: Request) -> HTMLResponse:
        rows = runtime.store.list_items(status="filed", limit=300)
        items = [_item_view(row) for row in rows]
        shelves: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            shelves.setdefault(item["shelf"], []).append(item)
        order = ["agents", "retrieval", "evaluation", "safety", "other"]
        grouped = [(name, shelves[name]) for name in order if name in shelves]
        quarantined = [
            _item_view(row)
            for row in runtime.store.list_items(status="quarantined", limit=50)
        ]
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
                "run_cost": 0.0,
                "model": settings.model,
            },
        )

    @app.get("/api/state")
    async def api_state(run: str = "") -> JSONResponse:
        return JSONResponse(snapshot(run or None))

    @app.post("/api/run")
    async def api_run() -> JSONResponse:
        started = start_run()
        return JSONResponse({"started": started, "busy": state.busy, "error": state.error})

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
