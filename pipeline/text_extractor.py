"""Extraction stage boundary for future native text/OCR decomposition."""
from __future__ import annotations


def text_is_usable(text: str | None, *, minimum_chars: int = 20) -> bool:
    return len((text or "").strip()) >= minimum_chars
