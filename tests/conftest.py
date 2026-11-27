from __future__ import annotations

from pathlib import Path

import pytest

from pinax.config import Settings
from pinax.gateway import Gateway
from pinax.meter import Meter
from pinax.policy.capabilities import Capability
from pinax.policy.kill import KillSwitch
from pinax.store import Store


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(
        data_dir=tmp_path / "data",
        seed_path=tmp_path / "seed.json",
        sources_path=tmp_path / "sources.yaml",
    )
    settings.ensure_dirs()
    return settings


@pytest.fixture
def store(settings: Settings) -> Store:
    store = Store(settings.db_path)
    store.init()
    return store


@pytest.fixture
def meter(store: Store, settings: Settings) -> Meter:
    return Meter(
        store,
        max_run_usd=settings.max_cost_per_run_usd,
        max_day_usd=settings.max_cost_per_day_usd,
    )


@pytest.fixture
def kill(settings: Settings) -> KillSwitch:
    return KillSwitch(settings.kill_file)


@pytest.fixture
def gateway(store: Store, meter: Meter, kill: KillSwitch, settings: Settings) -> Gateway:
    roots = {
        Capability.FS_READ: settings.data_dir,
        Capability.FS_WRITE_LIBRARY: settings.library_dir,
        Capability.FS_QUARANTINE: settings.quarantine_dir,
        Capability.FS_DELETE_SOFT: settings.data_dir,
        Capability.BRIEF_WRITE: settings.briefs_dir,
    }
    return Gateway(
        store=store,
        meter=meter,
        kill=kill,
        allowed_domains={"example.com"},
        path_roots=roots,
        timeout=0.5,
        max_repeats=4,
    )
