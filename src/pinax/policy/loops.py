from __future__ import annotations


class LoopGuard:
    def __init__(self, max_repeats: int = 4):
        if max_repeats < 1:
            raise ValueError("max_repeats must be at least 1")
        self.max_repeats = max_repeats
        self._counts: dict[tuple[str, str], int] = {}

    def bump(self, run_id: str, key: str) -> int:
        pair = (run_id, key)
        self._counts[pair] = self._counts.get(pair, 0) + 1
        return self._counts[pair]

    def reset(self) -> None:
        self._counts.clear()
