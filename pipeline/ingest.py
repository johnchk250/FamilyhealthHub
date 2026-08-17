"""Reserved extraction stage: safe ingest/file typing helpers.

Kept intentionally small in this release; public behavior remains in
``document_pipeline.py`` while logic is moved incrementally.
"""
from __future__ import annotations

import hashlib


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
