from __future__ import annotations

import asyncio
from pathlib import Path


class KillSwitch:
    """File-backed, fail-closed stop. A missing file never means 'run'."""

    def __init__(self, path: Path):
        self.path = path
        self._event = asyncio.Event()
        self._poller: asyncio.Task[None] | None = None

    def is_set(self) -> bool:
        return self._event.is_set() or self.path.exists()

    async def wait(self) -> None:
        await self._event.wait()

    def trip(self, reason: str = "killed") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(reason, encoding="utf-8")
        self._event.set()

    def reset(self) -> None:
        self.path.unlink(missing_ok=True)
        self._event.clear()

    async def start(self) -> None:
        if self._poller is None or self._poller.done():
            self._poller = asyncio.create_task(self._poll(), name="pinax-kill-poller")

    async def stop(self) -> None:
        if self._poller:
            self._poller.cancel()
            await asyncio.gather(self._poller, return_exceptions=True)
            self._poller = None

    async def _poll(self) -> None:
        while True:
            if self.path.exists():
                self._event.set()
            elif self._event.is_set():
                # A `pinax resume` from another process removes the file. Mirror
                # that removal so a live run can actually be resumed.
                self._event.clear()
            await asyncio.sleep(0.5)
