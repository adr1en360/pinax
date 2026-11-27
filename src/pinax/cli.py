from __future__ import annotations

import argparse
import json

from .runtime import build_runtime


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pinax",
        description="A personal research librarian that reads, files and briefs papers.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create the data directories and database")
    sub.add_parser("status", help="show library and AI meter status")
    kill = sub.add_parser("kill", help="trip the kill switch")
    kill.add_argument("--reason", default="manual")
    sub.add_parser("resume", help="clear the kill switch")
    return parser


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
        print(json.dumps(payload, indent=2))
        return 0

    if args.command == "kill":
        runtime.kill.trip(args.reason)
        print(f"kill switch set: {settings.kill_file}")
        return 0

    if args.command == "resume":
        runtime.kill.reset()
        print("kill switch cleared")
        return 0

    return 1
