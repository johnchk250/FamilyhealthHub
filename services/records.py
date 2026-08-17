from __future__ import annotations

import re
import sqlite3
import unicodedata

from lifecycle import CONDITION, MEDICATION
from services.record_state import current_record_clause_for_connection


def _norm(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE).strip()


def find_exact_condition(c: sqlite3.Connection, person_id: int, item: dict):
    name = _norm(item.get("name"))
    status = CONDITION.normalize(item.get("status") or "active")
    onset = item.get("onset_date") or None
    for row in c.execute(f"SELECT * FROM conditions WHERE person_id=? AND {current_record_clause_for_connection(c, 'condition','conditions')}", (person_id,)).fetchall():
        try:
            row_status = CONDITION.normalize(row["status"] or "active")
        except ValueError:
            row_status = (row["status"] or "active").strip().lower()
        if _norm(row["name"]) == name and row_status == status and (row["onset_date"] or None) == onset:
            return row
    return None


def find_exact_medication(c: sqlite3.Connection, person_id: int, item: dict):
    name = _norm(item.get("name"))
    status = MEDICATION.normalize(item.get("status") or "needs_confirmation")
    strength = _norm(item.get("strength"))
    schedule = _norm(item.get("schedule"))
    start = item.get("start_date") or None
    for row in c.execute(f"SELECT * FROM medications WHERE person_id=? AND {current_record_clause_for_connection(c, 'medication','medications')}", (person_id,)).fetchall():
        try:
            row_status = MEDICATION.normalize(row["status"] or "needs_confirmation")
        except ValueError:
            row_status = (row["status"] or "needs_confirmation").strip().lower()
        if (_norm(row["name"]) == name and row_status == status
                and _norm(row["strength"]) == strength and _norm(row["schedule"]) == schedule
                and (row["start_date"] or None) == start):
            return row
    return None


def find_condition_concept(c: sqlite3.Connection, person_id: int, name_value: str | None):
    """Return the current canonical row for the same condition concept.

    Conditions are longitudinal concepts: a later resolved/ruled-out statement
    should normally transition the existing concept rather than create a second
    condition simply because its status changed.  Rows represented by another
    canonical row are ignored.
    """
    name = _norm(name_value)
    if not name:
        return None
    rows = c.execute(
        f"""SELECT * FROM conditions x WHERE x.person_id=?
             AND {current_record_clause_for_connection(c, 'condition','x')}
             ORDER BY x.id DESC""",
        (person_id,),
    ).fetchall()
    for row in rows:
        if _norm(row["name"]) == name:
            return row
    return None


def find_medication_course(c: sqlite3.Connection, person_id: int, name_value: str | None, *, active_first: bool = True):
    """Find the most relevant current medication course by normalized name."""
    name = _norm(name_value)
    if not name:
        return None
    rows = c.execute(
        f"""SELECT * FROM medications x WHERE x.person_id=?
             AND {current_record_clause_for_connection(c, 'medication','x')}
             ORDER BY CASE x.status WHEN 'active' THEN 0 WHEN 'on_hold' THEN 1 WHEN 'needs_confirmation' THEN 2 ELSE 3 END,
                      COALESCE(x.start_date,'') DESC,x.id DESC""",
        (person_id,),
    ).fetchall()
    matches = [row for row in rows if _norm(row["name"]) == name]
    if not matches:
        return None
    if active_first:
        for row in matches:
            try:
                status = MEDICATION.normalize(row["status"] or "needs_confirmation")
            except ValueError:
                status = str(row["status"] or "").strip().lower()
            if status in MEDICATION.active:
                return row
    return matches[0]
