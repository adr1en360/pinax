from __future__ import annotations

from pathlib import Path

from .errors import PathViolation


def check_path(raw: str, root: Path) -> Path:
    if not raw:
        raise PathViolation("path is required")
    path = Path(raw).resolve()
    resolved_root = root.resolve()
    if not path.is_relative_to(resolved_root):
        raise PathViolation(f"path escapes {resolved_root}")
    return path
