from __future__ import annotations

import sqlite3
from pathlib import Path

from storage import DB_PATH


def connect(path: str | Path | None = None, *, timeout: int = 20) -> sqlite3.Connection:
    """Open a configured SQLite connection without owning schema migration."""
    c = sqlite3.connect(str(path or DB_PATH), timeout=timeout)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c
