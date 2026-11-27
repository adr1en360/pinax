from __future__ import annotations

import hashlib
import json
import re
from typing import Any

SECRET_KEY = re.compile(
    r"(api[_-]?key|authorization|bearer|token|secret|password|passwd|cookie|session)",
    re.IGNORECASE,
)
MAX_STRING = 500


def redact(value: Any, key: str = "") -> Any:
    """Readable audit arguments with secret-shaped values removed."""
    if key and SECRET_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item, key) for item in value]
    if isinstance(value, str):
        if len(value) <= MAX_STRING:
            return value
        return f"{value[:MAX_STRING]}... [{len(value)} chars]"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:MAX_STRING]


def hash_args(args: dict[str, Any]) -> str:
    payload = json.dumps(args, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest() if text else ""
