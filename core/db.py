from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from storage import DB_PATH


def connect(path: str | Path | None = None, *, timeout: int = 20) -> sqlite3.Connection:
    """Open a configured SQLite connection without owning schema migration."""
    c = sqlite3.connect(str(path or DB_PATH), timeout=timeout)
    try:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        mode = c.execute("PRAGMA journal_mode").fetchone()[0]
        if str(mode).lower() != "wal":
            c.execute("PRAGMA journal_mode=WAL")
        return c
    except Exception:
        c.close()
        raise


@contextmanager
def transaction(path: str | Path | None = None, *, timeout: int = 20):
    """Yield a connection with commit/rollback and close ownership."""
    connection = connect(path, timeout=timeout)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
