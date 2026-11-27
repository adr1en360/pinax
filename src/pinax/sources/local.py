from __future__ import annotations

import hashlib
import json
from pathlib import Path

from bs4 import BeautifulSoup
from markdownify import markdownify

from ..models import RawItem, Source


def html_to_markdown(raw: str) -> str:
    return markdownify(str(BeautifulSoup(raw, "html.parser")), heading_style="ATX").strip()


def _load(path: Path, patterns: list[str]) -> tuple[str, str, dict[str, object]]:
    """Return (title, content, metadata) for one inbox file."""
    suffix = path.suffix.lower()
    raw = path.read_text(encoding="utf-8", errors="replace")
    if suffix in {".html", ".htm"}:
        return path.stem.replace("-", " "), html_to_markdown(raw), {}
    if suffix == ".json":
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            return path.stem, raw, {"parse_error": f"invalid JSON: {exc}"}
        title = str(payload.get("title") or path.stem)
        body = payload.get("content") or payload.get("text") or raw
        return title, str(body), {"json_keys": sorted(payload)[:10]}
    # .md and .txt: use the first heading as the title when there is one.
    title = path.stem
    for line in raw.splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip() or title
            break
        if line.strip():
            title = line.strip()[:120]
            break
    return title, raw, {}


def read_inbox(inbox_dir: Path, patterns: list[str]) -> list[RawItem]:
    """Read local documents. The inbox is how a hostile file reaches the agent."""
    if not inbox_dir.exists():
        return []
    items: list[RawItem] = []
    seen: set[Path] = set()
    for pattern in patterns:
        for path in sorted(inbox_dir.glob(pattern)):
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            title, content, metadata = _load(path, patterns)
            digest = hashlib.sha256(content.encode()).hexdigest()[:16]
            items.append(
                RawItem(
                    source=Source.LOCAL,
                    source_id=f"{path.name}:{digest}",
                    url="",
                    title=title or path.name,
                    summary=content[:500],
                    content=content,
                    content_type="text/markdown",
                    metadata={"path": str(path), **metadata},
                )
            )
    return items
