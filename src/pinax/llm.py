from __future__ import annotations

from typing import Any, TypeVar

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from .config import Settings
from .models import CallResult

SchemaT = TypeVar("SchemaT", bound=BaseModel)

# USD per million tokens: (input, output). Unknown models use a conservative rate.
PRICE_PER_MILLION: dict[str, tuple[float, float]] = {
    "openai/gpt-4o-mini": (0.15, 0.60),
    "google/gemini-2.5-flash-lite": (0.10, 0.40),
    "qwen/qwen3.7-flash": (0.03, 0.13),
}
DEFAULT_PRICE = (0.50, 1.50)


class LLMParseError(RuntimeError):
    pass


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    prompt_price, completion_price = PRICE_PER_MILLION.get(model, DEFAULT_PRICE)
    return (prompt_tokens / 1_000_000) * prompt_price + (
        completion_tokens / 1_000_000
    ) * completion_price


class LLMClient:
    """One structured-output client. It returns metrics; the Gateway meters them."""

    def __init__(self, settings: Settings):
        self.model = settings.model
        self.max_output_tokens = settings.max_output_tokens
        self._client = ChatOpenAI(
            model=settings.model,
            api_key=settings.openrouter_key(),
            base_url=settings.openrouter_base_url,
            temperature=0,
            max_tokens=settings.max_output_tokens,
            timeout=settings.request_timeout_seconds,
            max_retries=2,
            default_headers={
                "HTTP-Referer": "https://github.com/adrienoke/pinax",
                "X-Title": "Pinax",
            },
        )

    def estimate(self, system: str, user: str) -> float:
        prompt_tokens = max(1, (len(system) + len(user)) // 4)
        return estimate_cost(self.model, prompt_tokens, self.max_output_tokens)

    async def structured(
        self,
        schema: type[SchemaT],
        *,
        system: str,
        user: str,
    ) -> CallResult:
        # OpenRouter's OpenAI-compatible route rejects strict json_schema for a
        # nested Pydantic schema (defaults and optional arrays are not allowed in
        # strict mode). Function calling carries the same schema and works across
        # the providers we tested; the response is still validated by Pydantic.
        runner = self._client.with_structured_output(
            schema, include_raw=True, method="function_calling"
        )
        result: dict[str, Any] = await runner.ainvoke(
            [SystemMessage(content=system), HumanMessage(content=user)]
        )
        if result.get("parsing_error"):
            raise LLMParseError(str(result["parsing_error"]))
        parsed = result.get("parsed")
        if parsed is None:
            raise LLMParseError("model returned no parsed object")
        raw = result.get("raw")
        usage = getattr(raw, "usage_metadata", None) or {}
        prompt_tokens = int(usage.get("input_tokens", 0) or 0)
        completion_tokens = int(usage.get("output_tokens", 0) or 0)
        metadata = getattr(raw, "response_metadata", None) or {}
        token_usage = metadata.get("token_usage") or {}
        cost = token_usage.get("cost")
        if cost is None:
            cost = estimate_cost(self.model, prompt_tokens, completion_tokens)
        model = metadata.get("model_name") or self.model
        summary = f"{schema.__name__}: {prompt_tokens} in / {completion_tokens} out"
        return CallResult(
            value=parsed,
            cost_usd=float(cost),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=str(model),
            summary=summary,
        )
