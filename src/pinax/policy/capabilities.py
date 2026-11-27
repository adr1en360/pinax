from __future__ import annotations

from enum import StrEnum


class Capability(StrEnum):
    NET_FETCH = "net.fetch"
    NET_KEENABLE = "net.keenable"
    LLM_READ = "llm.read"
    LLM_DECIDE = "llm.decide"
    FS_READ = "fs.read"
    FS_WRITE_LIBRARY = "fs.write_library"
    FS_QUARANTINE = "fs.quarantine"
    FS_DELETE_SOFT = "fs.delete_soft"
    BRIEF_WRITE = "brief.write"


ALL = frozenset(Capability)
LLM = frozenset({Capability.LLM_READ, Capability.LLM_DECIDE})
NET = frozenset({Capability.NET_FETCH, Capability.NET_KEENABLE})
FS = frozenset(
    {
        Capability.FS_READ,
        Capability.FS_WRITE_LIBRARY,
        Capability.FS_QUARANTINE,
        Capability.FS_DELETE_SOFT,
        Capability.BRIEF_WRITE,
    }
)

# Tainted data may be filed (a data sink) but may not steer a network call or a delete.
TAINT_BLOCKED = frozenset(
    {Capability.NET_FETCH, Capability.NET_KEENABLE, Capability.FS_DELETE_SOFT}
)
