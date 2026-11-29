from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from ..gateway import Gateway
from ..models import RawItem, Source
from ..policy.capabilities import Capability
from ..text import normalize_text, truncate

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_API = "https://export.arxiv.org/api/query"
ID_PATTERN = re.compile(r"/abs/(?P<id>.+?)(?:v(?P<version>\d+))?$")


def _clean(value: str | None) -> str:
    return " ".join(value.split()) if value else ""


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_atom(xml_text: str) -> list[dict[str, Any]]:
    """Parse an arXiv Atom feed into plain dicts. No network, no policy."""
    root = ET.fromstring(xml_text)
    entries: list[dict[str, Any]] = []
    for entry in root.findall(f"{ATOM}entry"):
        raw_id = _clean(entry.findtext(f"{ATOM}id"))
        match = ID_PATTERN.search(raw_id)
        if not match:
            continue
        arxiv_id = match.group("id")
        version = int(match.group("version") or 1)
        entries.append(
            {
                "arxiv_id": arxiv_id,
                "version": version,
                "title": _clean(entry.findtext(f"{ATOM}title")),
                "summary": _clean(entry.findtext(f"{ATOM}summary")),
                "authors": [
                    _clean(name.text)
                    for name in entry.findall(f"{ATOM}author/{ATOM}name")
                    if _clean(name.text)
                ],
                "published_at": _parse_time(entry.findtext(f"{ATOM}published")),
                "updated_at": _parse_time(entry.findtext(f"{ATOM}updated")),
            }
        )
    return entries


def _to_item(entry: dict[str, Any], *, categories: list[str]) -> RawItem:
    arxiv_id = entry["arxiv_id"]
    version = entry["version"]
    return RawItem(
        source=Source.ARXIV,
        source_id=f"{arxiv_id}v{version}",
        arxiv_id=arxiv_id,
        version=version,
        url=f"https://arxiv.org/abs/{arxiv_id}v{version}",
        title=entry["title"],
        authors=entry["authors"],
        summary=entry["summary"],
        content=entry["summary"],
        content_type="text/plain",
        published_at=entry["published_at"],
        updated_at=entry["updated_at"],
        metadata={"categories": categories, "pdf": f"https://arxiv.org/pdf/{arxiv_id}v{version}"},
    )


class ArxivFetcher:
    """arXiv discovery and version watch. Every request goes through the Gateway."""

    def __init__(self, gateway: Gateway, *, timeout: float = 30.0):
        self.gateway = gateway
        self.timeout = timeout

    async def _get(self, url: str, *, run_id: str, step: str) -> str:
        async def fetch() -> str:
            timeout = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                response = await client.get(url, headers={"User-Agent": "pinax/0.1 (research agent)"})
                response.raise_for_status()
                return response.text

        return await self.gateway.call(
            capability=Capability.NET_FETCH,
            tool="net.fetch",
            args={"url": url, "step": step},
            fn=fetch,
            run_id=run_id,
            step=step,
        )

    async def fetch_new(
        self,
        *,
        categories: list[str],
        max_results: int,
        run_id: str,
    ) -> list[RawItem]:
        query = " OR ".join(f"cat:{category}" for category in categories)
        url = f"{ARXIV_API}?" + urlencode(
            {
                "search_query": query,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
                "max_results": max_results,
            }
        )
        xml_text = await self._get(url, run_id=run_id, step="discover")
        return [_to_item(entry, categories=categories) for entry in parse_atom(xml_text)]

    async def fetch_versions(
        self,
        *,
        arxiv_ids: list[str],
        run_id: str,
    ) -> list[RawItem]:
        if not arxiv_ids:
            return []
        url = f"{ARXIV_API}?" + urlencode(
            {"id_list": ",".join(arxiv_ids), "max_results": len(arxiv_ids)}
        )
        xml_text = await self._get(url, run_id=run_id, step="watch")
        return [_to_item(entry, categories=[]) for entry in parse_atom(xml_text)]


def abstract_for_reader(item: RawItem, *, max_chars: int) -> str:
    text, _ = normalize_text(item.content or item.summary or "")
    return truncate(text, max_chars)
