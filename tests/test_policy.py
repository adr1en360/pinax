from __future__ import annotations

from pathlib import Path

import pytest

from pinax.policy.errors import PathViolation, URLViolation
from pinax.policy.loops import LoopGuard
from pinax.policy.paths import check_path
from pinax.policy.redaction import hash_args, redact
from pinax.policy.urls import check_url, host_allowed


def test_redaction_removes_secret_shaped_values() -> None:
    redacted = redact(
        {
            "api_key": "sk-live-secret",
            "nested": {"token": "abc", "note": "keep me"},
            "text": "x" * 600,
        }
    )
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["nested"]["token"] == "[REDACTED]"
    assert redacted["nested"]["note"] == "keep me"
    assert redacted["text"].endswith("[600 chars]")


def test_hash_args_is_order_independent() -> None:
    assert hash_args({"a": 1, "b": 2}) == hash_args({"b": 2, "a": 1})


def test_host_allowed_exact_and_subdomain() -> None:
    domains = {"example.com"}
    assert host_allowed("example.com", domains)
    assert host_allowed("api.example.com", domains)
    assert not host_allowed("notexample.com", domains)
    assert not host_allowed("example.com.evil.test", domains)


@pytest.mark.asyncio
async def test_check_url_rejects_bad_shapes() -> None:
    domains = {"example.com"}
    with pytest.raises(URLViolation):
        await check_url("http://example.com/paper", domains)
    with pytest.raises(URLViolation):
        await check_url("https://user:pass@example.com/paper", domains)
    with pytest.raises(URLViolation):
        await check_url("https://example.com:8443/paper", domains)
    with pytest.raises(URLViolation):
        await check_url("https://evil.test/paper", domains)


@pytest.mark.asyncio
async def test_check_url_blocks_loopback() -> None:
    with pytest.raises(URLViolation):
        await check_url("https://localhost/paper", {"localhost"})


def test_check_path_contains(tmp_path: Path) -> None:
    inside = tmp_path / "library" / "paper.md"
    inside.parent.mkdir()
    inside.write_text("x")
    assert check_path(str(inside), tmp_path / "library") == inside.resolve()
    with pytest.raises(PathViolation):
        check_path(str(tmp_path / "outside.md"), tmp_path / "library")


def test_loop_guard_counts_per_run() -> None:
    guard = LoopGuard(max_repeats=2)
    assert guard.bump("run-1", "call") == 1
    assert guard.bump("run-1", "call") == 2
    assert guard.bump("run-1", "call") == 3
    assert guard.bump("run-2", "call") == 1
