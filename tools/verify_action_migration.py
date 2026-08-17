"""Verify the action-workflow migration against a disposable database copy."""
from __future__ import annotations

import argparse
import gc
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path


REQUIRED_COLUMNS = {
    "action_type", "reason", "recurrence", "responsible_person",
    "completion_evidence", "outcome_reason", "resolved_at",
    "superseded_by_action_id", "intent_kind", "intent_key",
    "intent_confidence", "attention_state", "attention_reason",
    "last_reaffirmed_at", "satisfied_by_type", "satisfied_by_id",
    "match_confidence", "auto_managed",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_db", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fhh-action-migration-") as temp:
        target = Path(temp) / "health.db"
        shutil.copy2(args.source_db, target)
        connection = sqlite3.connect(target)
        before = {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("persons", "documents", "extraction_proposals", "actions")}
        connection.close()

        os.environ["FHH_DATA_HOME"] = temp
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import init_db
        init_db.initialize()

        connection = sqlite3.connect(target)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(actions)")}
        after = {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in before}
        result = {
            "counts_unchanged": before == after,
            "required_columns_present": REQUIRED_COLUMNS <= columns,
            "action_events_table": bool(connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='action_events'").fetchone()),
            "action_sources_table": bool(connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='action_sources'").fetchone()),
            "baseline_events": connection.execute("SELECT COUNT(*) FROM action_events WHERE event_type='baseline'").fetchone()[0],
            "active_attention": connection.execute("SELECT COUNT(*) FROM actions WHERE status IN ('open','needs_confirmation','scheduled','deferred') AND COALESCE(attention_state,'active')='active'").fetchone()[0],
            "quiet_background": connection.execute("SELECT COUNT(*) FROM actions WHERE status IN ('open','needs_confirmation','scheduled','deferred') AND attention_state='background'").fetchone()[0],
            "auto_satisfied": connection.execute("SELECT COUNT(*) FROM action_events WHERE event_type='auto_satisfied'").fetchone()[0],
            "auto_superseded": connection.execute("SELECT COUNT(*) FROM action_events WHERE event_type='auto_superseded_duplicate'").fetchone()[0],
            "integrity": connection.execute("PRAGMA integrity_check").fetchone()[0],
            "foreign_key_errors": connection.execute("PRAGMA foreign_key_check").fetchall(),
        }
        connection.close()
        assert result["counts_unchanged"] is True, result
        assert result["required_columns_present"] is True, result
        assert result["action_events_table"] is True, result
        assert result["action_sources_table"] is True, result
        assert result["baseline_events"] == before["actions"], result
        assert result["integrity"] == "ok" and result["foreign_key_errors"] == [], result
        print(json.dumps(result, sort_keys=True))
        gc.collect()


if __name__ == "__main__":
    main()
