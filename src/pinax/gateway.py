from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from .meter import Meter, MeterReading
from .models import AuditEvent, CallResult, utcnow
from .policy.capabilities import ALL, FS, LLM, NET, TAINT_BLOCKED, Capability
from .policy.errors import (
    CostCapExceeded,
    KillSwitchTripped,
    LoopGuardTripped,
    PathViolation,
    PolicyError,
    TaintViolation,
    URLViolation,
)
from .policy.kill import KillSwitch
from .policy.loops import LoopGuard
from .policy.paths import check_path
from .policy.redaction import hash_args, hash_text, redact
from .policy.urls import check_url
from .store import Store


@dataclass(frozen=True)
class _Call:
    capability: Capability
    tool: str
    run_id: str
    step: str
    item_id: str | None
    args_hash: str
    args_redacted: dict[str, Any]
    started: float

    @property
    def duration_ms(self) -> int:
        return int((time.perf_counter() - self.started) * 1000)


class Gateway:
    """The only path to the network, the library files, or a delete.

    It enforces policy before the call, records the audit row after it, and
    meters every LLM call. The rules live in ``policy/``; this class only
    sequences them.
    """

    def __init__(
        self,
        *,
        store: Store,
        meter: Meter,
        kill: KillSwitch,
        allowed_domains: set[str],
        path_roots: dict[Capability, Path],
        timeout: float = 60.0,
        max_repeats: int = 4,
    ):
        self.store = store
        self.meter = meter
        self.kill = kill
        self.allowed_domains = {domain.lower() for domain in allowed_domains}
        self.path_roots = path_roots
        self.timeout = timeout
        self.loops = LoopGuard(max_repeats)

    async def call(
        self,
        *,
        capability: Capability,
        tool: str,
        args: dict[str, Any],
        fn: Callable[[], Awaitable[Any]],
        run_id: str,
        step: str,
        item_id: str | None = None,
        tainted: bool = False,
        estimated_cost: float = 0.0,
    ) -> Any:
        call = _Call(
            capability=capability,
            tool=tool,
            run_id=run_id,
            step=step,
            item_id=item_id,
            args_hash=hash_args(args),
            args_redacted=redact(args),
            started=time.perf_counter(),
        )

        if self.kill.is_set():
            self._block(call, KillSwitchTripped("kill switch is set"), "R-KILL")
        if call.capability not in ALL:
            self._block(call, PolicyError(f"capability not allowed: {call.capability}"), "R-CAP")
        if tainted and call.capability in TAINT_BLOCKED:
            self._block(
                call,
                TaintViolation(f"tainted data cannot drive {call.capability}"),
                "R-TAINT",
            )

        if call.capability in NET:
            required_host = (
                "api.keenable.ai" if call.capability is Capability.NET_KEENABLE else None
            )
            try:
                await check_url(
                    str(args.get("url", "")),
                    self.allowed_domains,
                    required_host=required_host,
                )
            except URLViolation as exc:
                self._block(call, exc, "R-NET")

        if call.capability in FS:
            root = self.path_roots.get(call.capability)
            if root is None:
                self._block(call, PolicyError(f"no path root for {call.capability}"), "R-PATH")
            try:
                check_path(str(args.get("path", "")), root)
            except PathViolation as exc:
                self._block(call, exc, "R-PATH")

        # The cap governs AI spend only. A capped run must still be able to write its
        # brief, quarantine evidence, and finish its audit trail.
        if call.capability in LLM and not self.meter.can_spend(
            call.run_id, estimated_cost
        ):
            self._block(
                call,
                CostCapExceeded(
                    f"AI cost cap would be exceeded (run cap ${self.meter.max_run_usd:.2f})"
                ),
                "R-COST",
            )

        key = f"{call.tool}:{call.args_hash}"
        if self.loops.bump(call.run_id, key) > self.loops.max_repeats:
            self._block(call, LoopGuardTripped(f"tool repeated too often: {call.tool}"), "R-LOOP")

        self._audit(call, "started", "R-ALLOW")
        try:
            value = await self._run(fn())
        except asyncio.CancelledError:
            self._audit(call, "cancelled", "R-KILL", "run cancelled")
            self._meter(call, None, "cancelled")
            raise
        except KillSwitchTripped as exc:
            self._audit(call, "cancelled", "R-KILL", str(exc))
            self._meter(call, None, "cancelled")
            raise
        except Exception as exc:
            self._audit(call, "error", "R-ERROR", f"{type(exc).__name__}: {exc}")
            self._meter(call, None, "error")
            raise

        result = value if isinstance(value, CallResult) else CallResult(value=value)
        self._audit(
            call,
            "ok",
            "R-ALLOW",
            result.summary or type(result.value).__name__,
            result.cost_usd,
        )
        self._meter(call, result, "ok")
        return result.value

    async def _run(self, coro: Awaitable[Any]) -> Any:
        task = asyncio.create_task(coro)
        kill_task = asyncio.create_task(self.kill.wait())
        try:
            done, _ = await asyncio.wait(
                {task, kill_task},
                timeout=self.timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if kill_task in done and self.kill.is_set():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise KillSwitchTripped("kill switch tripped during call")
            if task in done:
                return task.result()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise TimeoutError(f"tool call exceeded {self.timeout:.0f}s")
        finally:
            kill_task.cancel()
            await asyncio.gather(kill_task, return_exceptions=True)

    def _block(self, call: _Call, exc: PolicyError, rule_id: str) -> NoReturn:
        self._audit(call, "blocked", rule_id, str(exc))
        self._meter(call, None, "blocked")
        raise exc

    def _audit(
        self,
        call: _Call,
        status: str,
        rule_id: str,
        summary: str = "",
        cost_usd: float = 0.0,
    ) -> None:
        self.store.log_event(
            AuditEvent(
                run_id=call.run_id,
                item_id=call.item_id,
                step=call.step,
                tool=call.tool,
                capability=call.capability.value,
                rule_id=rule_id,
                status=status,
                args_redacted=call.args_redacted,
                args_hash=call.args_hash,
                result_summary=summary,
                result_hash=hash_text(summary),
                cost_usd=cost_usd,
                duration_ms=call.duration_ms,
                created_at=utcnow(),
            )
        )

    def _meter(self, call: _Call, result: CallResult | None, status: str) -> None:
        if call.capability not in LLM:
            return
        self.meter.record(
            MeterReading(
                run_id=call.run_id,
                item_id=call.item_id,
                step=call.step,
                model=result.model if result and result.model else "unknown",
                prompt_tokens=result.prompt_tokens if result else 0,
                completion_tokens=result.completion_tokens if result else 0,
                cost_usd=result.cost_usd if result else 0.0,
                latency_ms=call.duration_ms,
                status=status,
            )
        )
