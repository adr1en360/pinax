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
    demo = sub.add_parser("demo", help="seed if empty, then one unattended run")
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
        summary = await watcher.run_once(max_items=max_items, include_inbox=include_inbox)

    _print(summary.as_dict())
    if summary.brief_path:
        print(f"brief: {summary.brief_path}")
    return 0 if summary.status in {"ok", "killed", "cost_cap"} else 1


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

    if args.command == "demo":
        return asyncio.run(
            _run(do_seed=True, max_items=args.max_items, include_inbox=True)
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
