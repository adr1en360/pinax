from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import Settings, Sources, load_sources
from .gateway import Gateway
from .meter import Meter
from .policy.capabilities import Capability
from .policy.kill import KillSwitch
from .store import Store


@dataclass
class Runtime:
    settings: Settings
    store: Store
    meter: Meter
    kill: KillSwitch
    sources: Sources

    def gateway(self) -> Gateway:
        roots: dict[Capability, Path] = {
            Capability.FS_READ: self.settings.data_dir,
            Capability.FS_WRITE_LIBRARY: self.settings.library_dir,
            Capability.FS_QUARANTINE: self.settings.quarantine_dir,
            Capability.FS_DELETE_SOFT: self.settings.data_dir,
            Capability.BRIEF_WRITE: self.settings.briefs_dir,
        }
        return Gateway(
            store=self.store,
            meter=self.meter,
            kill=self.kill,
            allowed_domains=self.sources.allowed_domains(),
            path_roots=roots,
            timeout=self.settings.request_timeout_seconds,
            max_repeats=self.settings.max_tool_repeats,
        )


def build_runtime(settings: Settings | None = None) -> Runtime:
    settings = settings or Settings()
    settings.ensure_dirs()
    store = Store(settings.db_path)
    store.init()
    meter = Meter(
        store,
        max_run_usd=settings.max_cost_per_run_usd,
        max_day_usd=settings.max_cost_per_day_usd,
    )
    kill = KillSwitch(settings.kill_file)
    sources = load_sources(settings.sources_path)
    return Runtime(settings=settings, store=store, meter=meter, kill=kill, sources=sources)
