from __future__ import annotations

import json
import sqlite3
from typing import Iterable

from lifecycle import MEDICATION


def canonical_medication_status(value: str | None, *, default: str = "needs_confirmation") -> str:
    if not value:
        return default
    return MEDICATION.normalize(value)


def update_medication_status(c: sqlite3.Connection, medication_id: int, target: str, *, actor: str = "user") -> dict:
    """Backward-compatible single-record lifecycle helper.

    New interactive flows should prefer ``bulk_update_medication_course`` so a
    whole prescription/course can be reconciled atomically.  This helper stays
    intentionally small because callers that need dates/reconciliation use the
    clinical-state gateway directly.
    """
    row = c.execute("SELECT * FROM medications WHERE id=?", (medication_id,)).fetchone()
    if not row:
        raise ValueError("Medication not found")
    old = dict(row)
    current = MEDICATION.normalize(old.get("status") or "needs_confirmation")
    _, target = MEDICATION.validate_transition(current, target)
    c.execute("UPDATE medications SET status=? WHERE id=?", (target, medication_id))
    new = dict(old)
    new["status"] = target
    c.execute(
        """INSERT INTO record_revisions(entity_type,entity_id,person_id,before_json,after_json,source_document_id,change_reason,actor)
           VALUES('medication',?,?,?,?,?,?,?)""",
        (medication_id, old.get("person_id"), json.dumps(old, ensure_ascii=False, default=str),
         json.dumps(new, ensure_ascii=False, default=str), old.get("source_document_id"),
         f"Medication lifecycle: {current} -> {target}", actor),
    )
    return new


def _append_lifecycle_note(existing: str | None, note: str | None, event_date: str | None) -> str | None:
    note = (note or "").strip()
    if not note:
        return existing or None
    prefix = f"Lifecycle note {event_date}: " if event_date else "Lifecycle note: "
    entry = prefix + note
    current = (existing or "").strip()
    if entry.casefold() in current.casefold():
        return current or None
    return f"{current}\n{entry}".strip() if current else entry


def bulk_update_medication_course(
    c: sqlite3.Connection,
    medication_ids: Iterable[int],
    target: str,
    *,
    event_date: str | None = None,
    reason: str | None = None,
    actor: str = "user",
) -> dict:
    """Apply one medication-course outcome to several canonical medications.

    The operation is deliberately course-oriented rather than row-oriented:
    * every selected medication is validated before the first write;
    * all selected records must belong to the same person;
    * normal completion does not require a per-record reason;
    * one shared reason can be recorded for early stop/on-hold outcomes;
    * terminal outcomes receive the same effective end date;
    * each record still receives its own canonical revision and downstream
      reconciliation through the clinical-state gateway.

    The caller controls the surrounding transaction. Any validation error can
    therefore roll the entire cohort back without partially finishing a course.
    """
    ids: list[int] = []
    seen: set[int] = set()
    for value in medication_ids:
        try:
            mid = int(value)
        except (TypeError, ValueError):
            raise ValueError("Medication IDs must be integers")
        if mid <= 0 or mid in seen:
            continue
        seen.add(mid)
        ids.append(mid)
    if not ids:
        raise ValueError("Select at least one medication")

    target = MEDICATION.normalize(target)
    if target not in {"completed", "discontinued", "on_hold", "active"}:
        raise ValueError("Bulk medication outcome must be completed, discontinued, on hold, or active")

    placeholders = ",".join("?" for _ in ids)
    rows = [dict(r) for r in c.execute(
        f"SELECT * FROM medications WHERE id IN ({placeholders}) ORDER BY id", ids
    ).fetchall()]
    found = {int(r["id"]) for r in rows}
    missing = [mid for mid in ids if mid not in found]
    if missing:
        raise ValueError("Medication not found: " + ", ".join(map(str, missing)))

    people = {int(r["person_id"]) for r in rows}
    if len(people) != 1:
        raise ValueError("A medication course update must apply to one person at a time")

    transitions: list[tuple[dict, str]] = []
    skipped: list[int] = []
    for row in rows:
        current = MEDICATION.normalize(row.get("status") or "needs_confirmation")
        if current == target:
            skipped.append(int(row["id"]))
            continue
        MEDICATION.validate_transition(current, target)
        transitions.append((row, current))

    # Import lazily to avoid creating a dependency cycle at module import time.
    from services.clinical_state import resolve_entity

    shared_reason = (reason or "").strip()
    if target == "completed":
        audit_reason = "Medication course completed as recorded"
    elif target == "discontinued":
        audit_reason = "Medication course discontinued" + (f": {shared_reason}" if shared_reason else "")
    elif target == "on_hold":
        audit_reason = "Medication course placed on hold" + (f": {shared_reason}" if shared_reason else "")
    else:
        audit_reason = "Medication course resumed" + (f": {shared_reason}" if shared_reason else "")

    updated: list[dict] = []
    for row, _current in transitions:
        extra: dict[str, str | None] = {}
        if target in {"completed", "discontinued"} and event_date:
            extra["end_date"] = event_date
        elif target == "active" and row.get("end_date"):
            # Reopening a course should not continue to look historically ended.
            extra["end_date"] = None

        # A normal completed course needs no redundant note. Early-stop/on-hold
        # context is clinically useful, so append one shared note without
        # overwriting any existing medication notes.
        if target in {"discontinued", "on_hold"} and shared_reason:
            extra["notes"] = _append_lifecycle_note(row.get("notes"), shared_reason, event_date)

        result = resolve_entity(
            c,
            "medication",
            int(row["id"]),
            status=target,
            extra_changes=extra,
            actor=actor,
            reason=audit_reason,
            occurred_at=(f"{event_date}T12:00:00" if event_date else None),
        )
        updated.append(result)

    return {
        "person_id": next(iter(people)),
        "status": target,
        "event_date": event_date,
        "updated": updated,
        "updated_ids": [int(r["id"]) for r in updated],
        "skipped_ids": skipped,
        "count": len(updated),
    }
