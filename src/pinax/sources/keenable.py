from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import httpx

from ..gateway import Gateway
from ..models import RawItem, Source
from ..policy.capabilities import Capability

SEARCH_API = "https://api.keenable.ai/v1/search"
SEARCH_API_PUBLIC = "https://api.keenable.ai/v1/search/public"
APP_TITLE = "Pinax"


def _clean(value: str | None) -> str:
    return " ".join(value.split()) if value else ""


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_search_results(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse a Keenable search response into plain dicts. No network, no policy."""
    results: list[dict[str, Any]] = []
    for entry in payload.get("results") or []:
        url = _clean(entry.get("url"))
        title = _clean(entry.get("title"))
        if not url or not title:
            continue
        results.append(
            {
                "title": title,
                "url": url,
                "snippet": _clean(entry.get("snippet")),
                "published_at": _parse_time(entry.get("published_at")),
            }
        )
    return results


def _to_item(result: dict[str, Any], *, topic: str) -> RawItem:
    return RawItem(
        source=Source.KEENABLE,
        source_id=result["url"],
        url=result["url"],
        title=result["title"],
        summary=result["snippet"],
        content=result["snippet"],
        content_type="text/plain",
        published_at=result["published_at"],
        metadata={"via": "keenable", "query": topic},
    )


class KeenableSearcher:
    """One discovery search per watched topic. Every call goes through the Gateway.

    With an API key the keyed endpoint is used; without one, the keyless public
    endpoint (1,000 requests an hour per IP). The key travels in the request
    header inside the call, never in the audited arguments.
    """

    def __init__(self, gateway: Gateway, *, api_key: str | None = None, timeout: float = 30.0):
        self.gateway = gateway
        self.api_key = api_key
        self.timeout = timeout

    async def search(self, *, topic: str, max_results: int, run_id: str) -> list[RawItem]:
        if self.api_key:
            url = SEARCH_API
            headers = {"X-API-Key": self.api_key, "Content-Type": "application/json"}
        else:
            url = SEARCH_API_PUBLIC
            headers = {"X-Keenable-Title": APP_TITLE, "Content-Type": "application/json"}
        body = {"query": topic, "max_results": max_results}

        async def fetch() -> str:
            timeout = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                response = await client.post(url, json=body, headers=headers)
                response.raise_for_status()
                return response.text

        text = await self.gateway.call(
            capability=Capability.NET_KEENABLE,
            tool="keenable.search",
            args={"url": url, "query": topic, "step": "discover"},
            fn=fetch,
            run_id=run_id,
            step="discover",
        )
        return [_to_item(result, topic=topic) for result in parse_search_results(json.loads(text))]
