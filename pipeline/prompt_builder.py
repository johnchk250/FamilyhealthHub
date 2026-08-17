"""Prompt-stage helpers used to keep context bounding deterministic."""
from __future__ import annotations


def bounded_text(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    return text if len(text) <= max_chars else text[:max_chars]
