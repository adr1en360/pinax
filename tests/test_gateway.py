from __future__ import annotations

import asyncio

import pytest

from pinax.gateway import Gateway
from pinax.models import CallResult
from pinax.policy.capabilities import Capability
from pinax.policy.errors import (
    CostCapExceeded,
    KillSwitchTripped,
    LoopGuardTripped,
    PathViolation,
    TaintViolation,
    URLViolation,
)


async def _ok() -> str:
    return "ok"


async def test_allows_and_audits(gateway: Gateway, store) -> None:
    result = await gateway.call(
        capability=Capability.LLM_READ,
        tool="fake.llm",
        args={"prompt": "x"},
        fn=_ok,
        run_id="run-1",
        step="read",
    )
    assert result == "ok"
    events = store.recent_events("run-1")
    assert [event["status"] for event in events] == ["started", "ok"]
    assert events[1]["rule_id"] == "R-ALLOW"


async def test_llm_call_is_metered(gateway: Gateway, meter) -> None:
    async def call() -> CallResult:
        return CallResult(
            value="parsed",
            cost_usd=0.001,
            prompt_tokens=10,
            completion_tokens=5,
            model="test-model",
            summary="ReaderOutput",
        )

    result = await gateway.call(
        capability=Capability.LLM_READ,
        tool="fake.llm",
        args={"prompt": "x"},
        fn=call,
        run_id="run-1",
        step="read",
        item_id="itm_1",
        estimated_cost=0.01,
    )
    assert result == "parsed"
    snapshot = meter.snapshot("run-1")
    assert snapshot["calls"] == 1
    assert snapshot["cost_usd"] == pytest.approx(0.001)
    assert snapshot["total_tokens"] == 15
    assert meter.recent("run-1")[0]["model"] == "test-model"


async def test_kill_switch_blocks(gateway: Gateway, store, kill) -> None:
    kill.trip("test")
    with pytest.raises(KillSwitchTripped):
        await gateway.call(
            capability=Capability.LLM_READ,
            tool="fake.llm",
            args={},
            fn=_ok,
            run_id="run-1",
            step="read",
        )
    event = store.recent_events("run-1")[0]
    assert event["status"] == "blocked"
    assert event["rule_id"] == "R-KILL"


async def test_taint_blocks_network(gateway: Gateway) -> None:
    with pytest.raises(TaintViolation):
        await gateway.call(
            capability=Capability.NET_FETCH,
            tool="http.get",
            args={"url": "https://example.com/paper"},
            fn=_ok,
            run_id="run-1",
            step="fetch",
            tainted=True,
        )


async def test_path_escape_is_blocked(gateway: Gateway, tmp_path) -> None:
    with pytest.raises(PathViolation):
        await gateway.call(
            capability=Capability.FS_WRITE_LIBRARY,
            tool="file.write",
            args={"path": str(tmp_path / "outside.md")},
            fn=_ok,
            run_id="run-1",
            step="apply",
        )


async def test_cost_cap_blocks(gateway: Gateway, meter) -> None:
    meter.max_run_usd = 0.0
    with pytest.raises(CostCapExceeded):
        await gateway.call(
            capability=Capability.LLM_READ,
            tool="fake.llm",
            args={},
            fn=_ok,
            run_id="run-1",
            step="read",
            estimated_cost=0.01,
        )


async def test_loop_guard_blocks(gateway: Gateway) -> None:
    for _ in range(4):
        await gateway.call(
            capability=Capability.LLM_READ,
            tool="fake.llm",
            args={"same": True},
            fn=_ok,
            run_id="run-1",
            step="read",
        )
    with pytest.raises(LoopGuardTripped):
        await gateway.call(
            capability=Capability.LLM_READ,
            tool="fake.llm",
            args={"same": True},
            fn=_ok,
            run_id="run-1",
            step="read",
        )


async def test_audit_redacts_and_hashes(gateway: Gateway, store) -> None:
    await gateway.call(
        capability=Capability.LLM_READ,
        tool="fake.llm",
        args={"api_key": "sk-live-secret", "prompt": "hello"},
        fn=_ok,
        run_id="run-1",
        step="read",
    )
    event = store.recent_events("run-1")[0]
    assert event["args_redacted"]["api_key"] == "[REDACTED]"
    assert event["args_redacted"]["prompt"] == "hello"
    assert len(event["args_hash"]) == 64


async def test_timeout_is_audited(store, meter, kill, settings) -> None:
    roots = {
        Capability.FS_READ: settings.data_dir,
        Capability.FS_WRITE_LIBRARY: settings.library_dir,
        Capability.FS_QUARANTINE: settings.quarantine_dir,
        Capability.FS_DELETE_SOFT: settings.data_dir,
        Capability.BRIEF_WRITE: settings.briefs_dir,
    }
    gateway = Gateway(
        store=store,
        meter=meter,
        kill=kill,
        allowed_domains={"example.com"},
        path_roots=roots,
        timeout=0.05,
        max_repeats=4,
    )

    async def slow() -> str:
        await asyncio.sleep(1)
        return "late"

    with pytest.raises(TimeoutError):
        await gateway.call(
            capability=Capability.LLM_READ,
            tool="slow.llm",
            args={},
            fn=slow,
            run_id="run-1",
            step="read",
        )
    event = store.recent_events("run-1")[-1]
    assert event["status"] == "error"


async def test_kill_cancels_in_flight(gateway: Gateway, kill) -> None:
    async def slow() -> str:
        await asyncio.sleep(5)
        return "late"

    task = asyncio.create_task(
        gateway.call(
            capability=Capability.LLM_READ,
            tool="slow.llm",
            args={},
            fn=slow,
            run_id="run-1",
            step="read",
        )
    )
    await asyncio.sleep(0.05)
    kill.trip("stop")
    with pytest.raises(KillSwitchTripped):
        await asyncio.wait_for(task, timeout=1)


async def test_ssrf_loopback_is_blocked(store, meter, kill, settings) -> None:
    roots = {
        Capability.FS_READ: settings.data_dir,
        Capability.FS_WRITE_LIBRARY: settings.library_dir,
        Capability.FS_QUARANTINE: settings.quarantine_dir,
        Capability.FS_DELETE_SOFT: settings.data_dir,
        Capability.BRIEF_WRITE: settings.briefs_dir,
    }
    gateway = Gateway(
        store=store,
        meter=meter,
        kill=kill,
        allowed_domains={"localhost"},
        path_roots=roots,
        timeout=0.5,
        max_repeats=4,
    )
    with pytest.raises(URLViolation):
        await gateway.call(
            capability=Capability.NET_FETCH,
            tool="http.get",
            args={"url": "https://localhost/paper"},
            fn=_ok,
            run_id="run-1",
            step="fetch",
        )
