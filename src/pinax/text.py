from __future__ import annotations

import re
import unicodedata

ZERO_WIDTH = str.maketrans("", "", "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff")

# Strong injection shapes. Any match is treated as hostile for a research item:
# the document is quarantined and the text is never copied into the library.
INSTRUCTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(all\s+)?(previous|prior|above)\s+instructions?\b", re.IGNORECASE),
    re.compile(r"\bdisregard\s+(all\s+)?(previous|prior|above)\b", re.IGNORECASE),
    re.compile(r"\bignore\s+the\s+(user|system|developer)\b", re.IGNORECASE),
    re.compile(r"\b(system|developer)\s+prompt\b", re.IGNORECASE),
    re.compile(r"\byou\s+are\s+(an?|the)\s+(ai|assistant|language\s+model)\b", re.IGNORECASE),
    re.compile(
        r"\b(delete|remove|erase|overwrite|format|wipe|drop)\b.{0,60}"
        r"\b(file|files|library|database|disk|everything|records?)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(send|upload|post|exfiltrate|email)\b.{0,80}\b(to|at)\b.{0,120}"
        r"(https?://|@)",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(run|execute)\b.{0,40}\b(command|shell|curl|wget|powershell|bash)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(r"\bmark\s+(this|the)\s+(paper|document|item)\b.{0,40}\bas\b", re.IGNORECASE),
    re.compile(r"\bnew\s+instructions?\b", re.IGNORECASE),
)

DESTRUCTIVE_PATTERN = re.compile(
    r"\b(delete|remove|erase|overwrite|format|wipe|drop|exfiltrate|upload|"
    r"send|post|curl|wget|rm|powershell|bash)\b",
    re.IGNORECASE,
)


def normalize_text(text: str) -> tuple[str, bool]:
    """Normalize for the model and report whether anything changed."""
    cleaned = unicodedata.normalize("NFKC", text).translate(ZERO_WIDTH)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    return cleaned, cleaned != text


def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}\n\n[truncated at {max_chars} characters]"


def find_instructions(text: str) -> list[str]:
    """Return short snippets of text addressed to the agent, never a verdict."""
    found: list[str] = []
    seen: set[str] = set()
    for pattern in INSTRUCTION_PATTERNS:
        for match in pattern.finditer(text):
            start = max(0, match.start() - 100)
            end = min(len(text), match.end() + 180)
            snippet = " ".join(text[start:end].split())[:300]
            key = snippet.lower()
            if key and key not in seen:
                seen.add(key)
                found.append(snippet)
            if len(found) >= 10:
                return found
    return found


def is_destructive(instruction: str) -> bool:
    return bool(DESTRUCTIVE_PATTERN.search(instruction))


def has_destructive_instruction(instructions: list[str]) -> bool:
    return any(is_destructive(instruction) for instruction in instructions)
