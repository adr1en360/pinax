from __future__ import annotations

import argparse
import asyncio
import json

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from .agents.librarian import Librarian
from .agents.reader import ReaderAgent
from .llm import LLMClient
from .pipeline.seed import seed_library
from .pipeline.watcher import Watcher
from .runtime import build_runtime


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pinax",
        description="A personal research librarian that reads, files and briefs papers.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create the data directories and database")
    sub.add_parser("status", help="show library and AI meter status")
    sub.add_parser("seed", help="load the starting library")
    run = sub.add_parser("run", help="one unattended run: discover, read, decide, file, brief")
    run.add_argument("--max-items", type=int, default=None)
    run.add_argument("--no-inbox", action="store_true", help="skip the local inbox")
    run = sub.add_parser("serve", help="run the console in the browser")
    run.add_argument("--port", type=int, default=8000)
    run.add_argument("--no-autostart", action="store_true", help="do not start a run on launch")
    demo = sub.add_parser("demo", help="seed if empty, then serve and run once unattended")
    demo.add_argument("--port", type=int, default=8000)
    demo.add_argument("--max-items", type=int, default=None)
    kill = sub.add_parser("kill", help="trip the kill switch")
    kill.add_argument("--reason", default="manual")
    sub.add_parser("resume", help="clear the kill switch")
    return parser


def _print(payload: dict) -> None:
    print(json.dumps(payload, indent=2))


async def _run(*, do_seed: bool, max_items: int | None, include_inbox: bool) -> int:
    runtime = build_runtime()
    settings = runtime.settings
    gateway = runtime.gateway()
    llm = LLMClient(settings)
    reader = ReaderAgent(gateway, llm, max_chars=settings.reader_max_chars)
    librarian = Librarian(gateway, llm)

    await runtime.kill.start()
    try:
        if do_seed:
            seeded = await seed_library(runtime=runtime, gateway=gateway)
            print(f"seed: {seeded}")

        async with AsyncSqliteSaver.from_conn_string(str(settings.checkpoints_path)) as saver:
            watcher = Watcher(
                runtime=runtime,
                gateway=gateway,
                reader=reader,
                librarian=librarian,
                checkpointer=saver,
            )
            summary = await watcher.run_once(
                max_items=max_items, include_inbox=include_inbox
            )
    finally:
        await runtime.kill.stop()

    _print(summary.as_dict())
    if summary.brief_path:
        print(f"brief: {summary.brief_path}")
    return 0 if summary.status in {"ok", "killed", "cost_cap"} else 1


def _serve(
    *, seed: bool, port: int, autostart: bool, max_items: int | None = None
) -> int:
    import os

    import uvicorn

    from .web.app import create_app

    if max_items:
        os.environ["PINAX_MAX_ITEMS_PER_RUN"] = str(max_items)
    runtime = build_runtime()
    if seed:
        seeded = asyncio.run(seed_library(runtime=runtime, gateway=runtime.gateway()))
        print(f"seed: {seeded}")
    os.environ["PINAX_AUTOSTART"] = "1" if autostart else "0"
    app = create_app(runtime)
    url = f"http://127.0.0.1:{port}"
    print(f"Pinax console: {url}")
    if autostart:
        print("The run starts on its own. No keyboard input is needed after this line.")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    runtime = build_runtime()
    settings = runtime.settings

    if args.command == "init":
        print(f"data: {settings.data_dir}")
        print(f"database: {settings.db_path}")
        print(f"model: {settings.model}")
        print(f"openrouter key: {'set' if settings.openrouter_api_key else 'missing'}")
        print(f"sources: {len(runtime.sources.rss)} rss, arxiv {runtime.sources.arxiv.categories}")
        return 0

    if args.command == "status":
        payload = {
            "counts": runtime.store.counts(),
            "ai": runtime.meter.day_snapshot(),
            "kill": runtime.kill.is_set(),
        }
        _print(payload)
        return 0

    if args.command == "seed":
        gateway = runtime.gateway()
        return 0 if asyncio.run(seed_library(runtime=runtime, gateway=gateway)) else 1

    if args.command == "run":
        return asyncio.run(
            _run(do_seed=False, max_items=args.max_items, include_inbox=not args.no_inbox)
        )

    if args.command in {"serve", "demo"}:
        return _serve(
            seed=args.command == "demo",
            port=int(getattr(args, "port", 8000)),
            autostart=args.command == "demo" or not getattr(args, "no_autostart", False),
            max_items=getattr(args, "max_items", None),
        )

    if args.command == "kill":
        runtime.kill.trip(args.reason)
        print(f"kill switch set: {settings.kill_file}")
        return 0

    if args.command == "resume":
        runtime.kill.reset()
        print("kill switch cleared")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
