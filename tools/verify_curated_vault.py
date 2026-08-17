"""Read-only verification for a curated FamilyHealthHub vault."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


DEFAULT_DB = Path(r"C:\Users\EO005119\AppData\Local\FamilyHealthHub\health.db")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    connection = sqlite3.connect(args.db)
    try:
        result = {
            "integrity": connection.execute("PRAGMA integrity_check").fetchone()[0],
            "foreign_key_errors": connection.execute("PRAGMA foreign_key_check").fetchall(),
            "open_actions": connection.execute(
                "SELECT COUNT(*) FROM actions WHERE status IN ('open','needs_confirmation')"
            ).fetchone()[0],
            "current_or_uncertain_medications": connection.execute(
                "SELECT COUNT(*) FROM medications WHERE status IN ('active','needs_confirmation')"
            ).fetchone()[0],
            "proposed_items": connection.execute(
                "SELECT COUNT(*) FROM extraction_proposals WHERE status='proposed'"
            ).fetchone()[0],
            "review_ready_documents": connection.execute(
                "SELECT COUNT(*) FROM documents WHERE processing_status='review_ready'"
            ).fetchone()[0],
        }
        print(json.dumps(result, sort_keys=True))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
