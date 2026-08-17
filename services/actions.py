from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from lifecycle import ACTION


def validate_action_transition(current: str, target: str) -> tuple[str, str]:
    return ACTION.validate_transition(current, target)


def record_action_event(c: sqlite3.Connection, action_id: int, event_type: str, old: dict, new_status: str, *,
                        reason: str | None = None, evidence: str | None = None,
                        new_due_date: str | None = None, details: dict | None = None,
                        occurred_at: str | None = None) -> None:
    ACTION.normalize(new_status)
    c.execute(
        """INSERT INTO action_events(action_id,event_type,from_status,to_status,occurred_at,reason,evidence,previous_due_date,new_due_date,details_json)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (action_id, event_type, old.get("status"), new_status,
         occurred_at or datetime.now().isoformat(timespec="seconds"), reason or None,
         evidence or None, old.get("due_date"), new_due_date,
         json.dumps(details, ensure_ascii=False) if details else None),
    )
