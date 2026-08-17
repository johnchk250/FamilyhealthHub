from __future__ import annotations

import re
import sqlite3

from services.record_state import current_record_clause_for_connection


_CURRENT_CONDITION_STATUSES = ("active", "chronic", "recurrence", "reported", "needs_followup")


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _sentence(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if text and text[-1] not in ".!?":
        text += "."
    return text


def build_person_summary(c: sqlite3.Connection, person_id: int, *, fallback: str | None = None) -> str:
    """Build a homepage-safe summary from current records and active corrections.

    ``persons.overview`` is a curated snapshot and is not automatically revised
    when canonical conditions change. It is therefore only a fallback for people
    without enough structured data to build a current summary.
    """
    try:
        corrections = c.execute(
            """SELECT corrected_assertion FROM clinical_corrections
               WHERE person_id=? AND status='active'
               ORDER BY updated_at DESC, id DESC""",
            (int(person_id),),
        ).fetchall()
    except sqlite3.OperationalError:
        corrections = []

    placeholders = ",".join("?" for _ in _CURRENT_CONDITION_STATUSES)
    conditions = c.execute(
        f"""SELECT name,status,verification FROM conditions
            WHERE person_id=?
              AND status IN ({placeholders})
              AND {current_record_clause_for_connection(c, 'condition', 'conditions')}
            ORDER BY CASE verification
                WHEN 'documented' THEN 0
                WHEN 'user_asserted' THEN 1
                WHEN 'summary_derived' THEN 2
                ELSE 3 END,
                CASE status WHEN 'active' THEN 0 WHEN 'chronic' THEN 1 ELSE 2 END,
                id DESC""",
        (int(person_id), *_CURRENT_CONDITION_STATUSES),
    ).fetchall()

    names: list[str] = []
    seen: set[str] = set()
    for row in conditions:
        name = str(row["name"] or "").strip()
        key = _key(name)
        if not name or key in seen:
            continue
        seen.add(key)
        names.append(name)
        if len(names) >= 7:
            break

    parts: list[str] = []
    correction_text = [_sentence(row["corrected_assertion"]) for row in corrections if row["corrected_assertion"]]
    if correction_text:
        parts.append("Confirmed corrections: " + " ".join(correction_text))
    if names:
        parts.append("Current structured history includes " + ", ".join(names) + ".")

    return " ".join(parts) or fallback or "No current structured health summary is recorded."
