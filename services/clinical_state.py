from __future__ import annotations

"""Domain-safe clinical state mutation and reconciliation gateway.

All writers (document extraction, proposal acceptance, manual editing and approved
AI changes) should call this module rather than mutating canonical tables with
ad-hoc SQL.  The gateway keeps lifecycle side effects, provenance, action
attention and cross-record reconciliation coherent.
"""

import json
import re
import sqlite3
from datetime import datetime
from typing import Any

from lifecycle import ACTION, CONDITION, MEDICATION, TEST, ACTIVE_ACTION_STATUSES, LifecycleError
from services.entity_registry import ENTITY_TABLES, get_entity_spec
from services.records import (
    find_exact_condition, find_exact_medication, find_condition_concept, find_medication_course,
)
from services.tests import save_test_fact, link_open_actions_to_test
from services.intents import (
    infer_action_intent,
    refresh_action_metadata,
    save_document_action,
    reconcile_actions_with_visit,
    reconcile_actions_with_document,
    reconcile_actions_with_medication,
)
from services.actions import record_action_event
from services.relations import add_relation, remove_relation, redirect_relations
from services.record_state import get_record_state, set_voided, restore_record, current_record_clause_for_connection


def _row(c: sqlite3.Connection, entity_type: str, entity_id: int) -> dict | None:
    table = ENTITY_TABLES[entity_type]
    r = c.execute(f"SELECT * FROM {table} WHERE id=?", (entity_id,)).fetchone()
    return dict(r) if r else None


def _json(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)


def _record_revision(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    before: dict | None,
    after: dict,
    *,
    reason: str,
    actor: str,
    source_document_id: int | None = None,
) -> None:
    person_id = (after or {}).get("person_id") or (before or {}).get("person_id")
    source_document_id = source_document_id or (after or {}).get("source_document_id") or (before or {}).get("source_document_id")
    c.execute(
        """INSERT INTO record_revisions(entity_type,entity_id,person_id,before_json,after_json,source_document_id,change_reason,actor)
           VALUES(?,?,?,?,?,?,?,?)""",
        (entity_type, entity_id, person_id, _json(before) if before is not None else None, _json(after), source_document_id, reason, actor),
    )


def _clean_investigation_title(title: str) -> str:
    text = re.sub(r"\s+", " ", (title or "").strip())
    text = re.sub(r"^(please\s+)?(do|get|obtain|perform|repeat|recheck|check|arrange|complete|have)\s+", "", text, flags=re.I)
    text = re.sub(r"\s+(test|investigation)\s*$", "", text, flags=re.I)
    return text.strip(" :-") or title.strip()


def _source_defaults(provenance: dict | None) -> tuple[int | None, int | None, str]:
    provenance = provenance or {}
    return (
        provenance.get("source_document_id"),
        provenance.get("source_text_source_id"),
        provenance.get("verification") or "user_asserted",
    )


def create_entity(
    c: sqlite3.Connection,
    entity_type: str,
    values: dict,
    *,
    provenance: dict | None = None,
    actor: str = "user",
    reason: str = "Canonical record created",
    source_quote: str | None = None,
    allow_investigation_action_promotion: bool = True,
) -> dict:
    """Create/deduplicate a canonical record through its domain service.

    A document-derived action explicitly typed as a test is represented by the
    test lifecycle instead of creating a duplicate task.  The returned
    entity_type therefore may be ``test`` even when the incoming semantic type
    was ``action``.
    """
    values = dict(values or {})
    semantic_event = str(values.pop("_semantic_event", "") or "").strip().lower()
    # Compatibility with early v5-preview proposals that temporarily carried
    # an internal change_date field.  New proposals keep the date in the normal
    # start_date vocabulary and semantic_event tells us how to interpret it.
    change_date = values.pop("change_date", None)
    if semantic_event == "medication_change" and change_date and not values.get("start_date"):
        values["start_date"] = change_date
    source_document_id, source_text_source_id, verification = _source_defaults(provenance)

    def record_incoming_evidence(kind: str, eid: int, fields: list[str], assertion: str) -> None:
        if not source_document_id:
            return
        ref = f"DOC-{source_document_id}/TEXT-{source_text_source_id}" if source_text_source_id else f"DOC-{source_document_id}"
        record_change_evidence(c, kind, eid, fields, [ref], assertion_text=assertion)

    if entity_type == "action" and allow_investigation_action_promotion:
        action_type = str(values.get("action_type") or "task").strip().lower()
        kind, _, confidence = infer_action_intent(values.get("title"), action_type)
        if action_type == "test" and kind == "test" and confidence >= 0.85:
            order_date = values.get("order_date") or (provenance or {}).get("document_date")
            test_values = {
                "name": _clean_investigation_title(str(values.get("title") or "")),
                "status": "ordered",
                "test_date": order_date or None,
                "result_text": values.get("notes") or values.get("reason") or None,
            }
            test_values = {k: v for k, v in test_values.items() if v not in (None, "")}
            created = create_entity(
                c, "test", {"person_id": values.get("person_id"), **test_values},
                provenance=provenance, actor=actor,
                reason=reason + "; explicit investigation instruction represented by test lifecycle",
                allow_investigation_action_promotion=False,
            )
            due = values.get("due_date")
            if due and created.get("entity_id"):
                c.execute("UPDATE tests SET scheduled_date=COALESCE(scheduled_date,?) WHERE id=?", (due, created["entity_id"]))
                created["record"] = _row(c, "test", created["entity_id"])
            created["promoted_from_action"] = True
            return created

    if entity_type == "condition":
        person_id = int(values.get("person_id") or 0)
        if not person_id or not str(values.get("name") or "").strip():
            raise ValueError("Condition requires person_id and name")
        values["status"] = CONDITION.normalize(values.get("status") or "active")
        existing = find_exact_condition(c, person_id, values)
        if existing:
            record_incoming_evidence("condition", int(existing["id"]), ["status"], "Repeated document evidence for existing condition")
            return {"entity_type": "condition", "entity_id": int(existing["id"]), "created": False, "record": dict(existing)}

        # A condition is one longitudinal concept, not a new row for every
        # status statement.  Reconcile later assertions/resolutions into the
        # current concept while preserving the old state in revisions.
        concept = find_condition_concept(c, person_id, values.get("name"))
        if concept:
            concept = dict(concept)
            changes: dict[str, Any] = {}
            current_status = CONDITION.normalize(concept.get("status") or "active")
            desired_status = values["status"]
            if desired_status != current_status:
                try:
                    CONDITION.validate_transition(current_status, desired_status)
                    changes["status"] = desired_status
                except Exception:
                    # Do not downgrade a stronger current state from a generic
                    # repeated assertion (for example chronic -> active).
                    if not (desired_status == "active" and current_status in {"chronic", "recurrence"}):
                        # A conflicting lifecycle claim remains evidenced but is
                        # not silently forced through an illegal transition.
                        record_incoming_evidence("condition", int(concept["id"]), ["status"], f"Unapplied condition lifecycle evidence: {desired_status}")
            incoming_onset = values.get("onset_date")
            if incoming_onset and not concept.get("onset_date"):
                changes["onset_date"] = incoming_onset
            if values.get("notes") and not concept.get("notes"):
                changes["notes"] = values.get("notes")
            if changes:
                updated = update_entity(c, "condition", int(concept["id"]), changes, actor=actor, reason=reason)
            else:
                updated = concept
            record_incoming_evidence("condition", int(concept["id"]), list(changes) or ["status"], f"{semantic_event or 'condition'} evidence reconciled")
            return {"entity_type": "condition", "entity_id": int(concept["id"]), "created": False, "record": updated, "reconciled": True}

        cur = c.execute(
            """INSERT INTO conditions(person_id,name,status,onset_date,notes,source_document_id,source_text_source_id,verification)
               VALUES(?,?,?,?,?,?,?,?)""",
            (person_id, values["name"], values["status"], values.get("onset_date") or None, values.get("notes") or None,
             source_document_id, source_text_source_id, verification),
        )
        eid = int(cur.lastrowid)

    elif entity_type == "medication":
        person_id = int(values.get("person_id") or 0)
        if not person_id or not str(values.get("name") or "").strip():
            raise ValueError("Medication requires person_id and name")
        values["status"] = MEDICATION.normalize(values.get("status") or "needs_confirmation")
        existing = find_exact_medication(c, person_id, values)
        if existing:
            record_incoming_evidence("medication", int(existing["id"]), ["status"], "Repeated document evidence for existing medication course")
            reconcile_actions_with_medication(
                c, int(existing["id"]), semantic_event=semantic_event or None,
                evidence_date=values.get("end_date") or values.get("start_date"), actor=actor,
            )
            return {"entity_type": "medication", "entity_id": int(existing["id"]), "created": False, "record": dict(existing)}

        if semantic_event in {"medication_stop", "medication_change"}:
            course_raw = find_medication_course(c, person_id, values.get("name"), active_first=True)
            course = dict(course_raw) if course_raw else None
            if course:
                current_status = MEDICATION.normalize(course.get("status") or "needs_confirmation")
                # A change after a terminal course is more safely represented as
                # a new course; a stop can simply reaffirm an already-terminal
                # course without creating a duplicate.
                if semantic_event == "medication_stop" or current_status in MEDICATION.active:
                    changes: dict[str, Any] = {}
                    if semantic_event == "medication_stop":
                        if current_status != "discontinued":
                            try:
                                MEDICATION.validate_transition(current_status, "discontinued")
                                changes["status"] = "discontinued"
                            except Exception:
                                pass
                        if values.get("end_date") and not course.get("end_date"):
                            changes["end_date"] = values.get("end_date")
                    else:
                        if current_status != "active":
                            try:
                                MEDICATION.validate_transition(current_status, "active")
                                changes["status"] = "active"
                            except Exception:
                                pass
                        for field in ("strength", "schedule", "duration", "reason", "prescriber", "notes"):
                            if values.get(field) not in (None, "") and values.get(field) != course.get(field):
                                changes[field] = values.get(field)
                    if changes:
                        updated = update_entity(c, "medication", int(course["id"]), changes, actor=actor, reason=reason)
                    else:
                        updated = course
                    evidence_fields = list(changes) or (["status"] if semantic_event == "medication_stop" else ["strength", "schedule"] )
                    record_incoming_evidence("medication", int(course["id"]), evidence_fields, f"{semantic_event} evidence reconciled")
                    reconcile_actions_with_medication(
                        c, int(course["id"]), semantic_event=semantic_event, changed_fields=set(changes),
                        evidence_date=values.get("end_date") or values.get("start_date"), actor=actor,
                    )
                    return {"entity_type": "medication", "entity_id": int(course["id"]), "created": False, "record": updated, "reconciled": True}

        cur = c.execute(
            """INSERT INTO medications(person_id,name,strength,schedule,duration,status,start_date,end_date,reason,prescriber,notes,
                      source_document_id,source_text_source_id,verification)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (person_id, values["name"], values.get("strength") or None, values.get("schedule") or None,
             values.get("duration") or None, values["status"], values.get("start_date") or None, values.get("end_date") or None,
             values.get("reason") or None, values.get("prescriber") or None, values.get("notes") or None,
             source_document_id, source_text_source_id, verification),
        )
        eid = int(cur.lastrowid)

    elif entity_type == "test":
        person_id = int(values.get("person_id") or 0)
        if not person_id:
            raise ValueError("Test requires person_id")
        item = dict(values)
        item.pop("person_id", None)
        eid, linked_existing = save_test_fact(
            c, person_id=person_id, item=item, source_document_id=source_document_id,
            source_text_source_id=source_text_source_id, verification=verification, actor=actor,
        )
        # Preserve explicit lifecycle dates supplied by an approved correction.
        explicit_dates = {k: values.get(k) for k in ("ordered_date", "scheduled_date", "sample_collected_date", "completed_date", "cancelled_date") if values.get(k)}
        if explicit_dates:
            assigns = ",".join(f"{k}=?" for k in explicit_dates)
            c.execute(f"UPDATE tests SET {assigns} WHERE id=?", (*explicit_dates.values(), eid))
        record = _row(c, "test", eid) or {}
        if not linked_existing:
            _record_revision(c, "test", eid, None, record, reason=reason, actor=actor, source_document_id=source_document_id)
        return {"entity_type": "test", "entity_id": eid, "created": not linked_existing, "record": record, "linked_existing": linked_existing}

    elif entity_type == "visit":
        person_id = int(values.get("person_id") or 0)
        visit_date = values.get("visit_date")
        if not person_id or not visit_date:
            raise ValueError("Visit requires person_id and visit_date")
        cur = c.execute(
            """INSERT INTO visits(person_id,visit_date,doctor,specialty,facility,reason,findings,plan,source_document_id,source_text_source_id,verification)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (person_id, visit_date, values.get("doctor") or None, values.get("specialty") or None, values.get("facility") or None,
             values.get("reason") or None, values.get("findings") or None, values.get("plan") or None,
             source_document_id, source_text_source_id, verification),
        )
        eid = int(cur.lastrowid)

    elif entity_type == "timeline":
        person_id = int(values.get("person_id") or 0)
        if not person_id or not values.get("event_date") or not str(values.get("title") or "").strip():
            raise ValueError("Timeline event requires person_id, event_date and title")
        cur = c.execute(
            """INSERT INTO timeline(person_id,event_date,event_type,title,summary,source_document_id,source_text_source_id,verification)
               VALUES(?,?,?,?,?,?,?,?)""",
            (person_id, values["event_date"], values.get("event_type") or "Note", values["title"], values.get("summary") or None,
             source_document_id, source_text_source_id, verification),
        )
        eid = int(cur.lastrowid)

    elif entity_type == "action":
        title = str(values.get("title") or "").strip()
        if not title:
            raise ValueError("Action title is required")
        person_id = values.get("person_id")
        if source_document_id and person_id:
            saved = save_document_action(
                c, person_id=int(person_id), item=values, source_document_id=source_document_id,
                source_text_source_id=source_text_source_id, verification=verification,
                source_quote=source_quote, actor=actor,
            )
            if saved.get("represented_by_test_id"):
                tid = int(saved["represented_by_test_id"])
                return {"entity_type": "test", "entity_id": tid, "created": False, "record": _row(c, "test", tid), "represented_by_test": True}
            if saved.get("represented_by_medication_id"):
                mid = int(saved["represented_by_medication_id"])
                return {"entity_type": "medication", "entity_id": mid, "created": False, "record": _row(c, "medication", mid), "represented_by_medication": True}
            eid = int(saved["action_id"])
            record = _row(c, "action", eid) or {}
            if saved.get("created"):
                _record_revision(c, "action", eid, None, record, reason=reason, actor=actor, source_document_id=source_document_id)
            return {"entity_type": "action", "entity_id": eid, "created": bool(saved.get("created")), "record": record, "merged": bool(saved.get("merged"))}
        cur = c.execute(
            """INSERT INTO actions(person_id,title,due_date,order_date,status,priority,action_type,reason,due_time,recurrence,
                      responsible_person,notes,outcome_reason,completion_evidence,verification,provenance,auto_managed)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
            (person_id or None, title, values.get("due_date") or None, values.get("order_date") or None,
             ACTION.normalize(values.get("status") or "open"), values.get("priority") or "normal", values.get("action_type") or "task",
             values.get("reason") or None, values.get("due_time") or None, values.get("recurrence") or None,
             values.get("responsible_person") or None, values.get("notes") or None, values.get("outcome_reason") or None,
             values.get("completion_evidence") or None, verification, "user_entered"),
        )
        eid = int(cur.lastrowid)
        desired_status = ACTION.normalize(values.get("status") or "open")
        refresh_action_metadata(c, eid, force_attention="background" if desired_status in ACTION.terminal else "active")
        if desired_status in ACTION.terminal:
            now = datetime.now().isoformat(timespec="seconds")
            c.execute(
                """UPDATE actions SET resolved_at=COALESCE(resolved_at,?),
                          completed_at=CASE WHEN status='done' THEN COALESCE(completed_at,?) ELSE completed_at END,
                          attention_state='background',attention_reason=COALESCE(attention_reason,'Resolved at creation.')
                   WHERE id=?""",
                (now, now, eid),
            )
        created = _row(c, "action", eid) or {}
        record_action_event(c, eid, "created", {"status": None, "due_date": None}, created.get("status") or "open",
                            reason=reason, new_due_date=created.get("due_date"), details={"actor": actor})
    else:
        raise ValueError(f"Unsupported entity type: {entity_type}")

    record = _row(c, entity_type, eid) or {}
    _record_revision(c, entity_type, eid, None, record, reason=reason, actor=actor, source_document_id=source_document_id)
    if entity_type == "visit":
        reconcile_actions_with_visit(c, eid, actor=actor)
    elif entity_type == "medication":
        reconcile_actions_with_medication(
            c, eid, semantic_event=semantic_event or None,
            evidence_date=values.get("end_date") or values.get("start_date"), actor=actor,
        )
    return {"entity_type": entity_type, "entity_id": eid, "created": True, "record": record}


def _validate_and_prepare_status(
    entity_type: str,
    old: dict,
    changes: dict,
    *,
    allow_status_correction: bool = False,
) -> tuple[dict, bool]:
    spec = get_entity_spec(entity_type)
    changes = dict(changes)
    if "status" not in changes or not spec.lifecycle:
        return changes, False
    current = spec.lifecycle.normalize(old.get("status") or "")
    target = spec.lifecycle.normalize(changes.get("status"))
    corrected = False
    try:
        spec.lifecycle.validate_transition(current, target)
    except LifecycleError:
        if not allow_status_correction:
            raise
        # A factual correction is different from a new clinical outcome.  The
        # caller must opt into this path explicitly; the normal lifecycle
        # command remains strict so accidental outcome rewrites are rejected.
        corrected = True
    changes["status"] = target
    return changes, corrected


def update_entity(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    changes: dict,
    *,
    actor: str = "user",
    reason: str = "Canonical record updated",
    source_refs: list[str] | None = None,
    occurred_at: str | None = None,
    allow_status_correction: bool = False,
) -> dict:
    spec = get_entity_spec(entity_type)
    old = _row(c, entity_type, entity_id)
    if not old:
        raise ValueError(f"{entity_type} record #{entity_id} not found")
    incoming = dict(changes or {})
    unsupported = sorted(set(incoming) - spec.editable_fields)
    if unsupported:
        raise ValueError(f"Unsupported clinical field(s) for {entity_type}: {', '.join(unsupported)}")
    changes = incoming
    if not changes:
        raise ValueError("No supported clinical fields were supplied")
    changes, status_corrected = _validate_and_prepare_status(
        entity_type, old, changes, allow_status_correction=allow_status_correction,
    )

    # Normalize scalar blanks to NULL but preserve numeric values.
    clean: dict[str, Any] = {}
    for k, v in changes.items():
        if isinstance(v, str):
            v = v.strip()
            clean[k] = v if v != "" else None
        else:
            clean[k] = v
    changes = clean

    now = occurred_at or datetime.now().isoformat(timespec="seconds")
    old_status = old.get("status")
    target_status = changes.get("status", old_status)

    # Lifecycle consequences are backend-owned and are not fields the model has
    # to know about.
    if entity_type == "action" and target_status != old_status:
        if target_status in ACTION.terminal:
            changes.setdefault("outcome_reason", changes.get("outcome_reason") or reason)
        # System fields are added separately below.
    if entity_type == "test" and target_status != old_status:
        # Never invent a historical clinical date. Only use an explicit date in
        # the correction; otherwise the lifecycle date remains unknown.
        date_field = {
            "ordered": "ordered_date", "scheduled": "scheduled_date", "sample_collected": "sample_collected_date",
            "completed": "completed_date", "cancelled": "cancelled_date",
        }.get(str(target_status))
        if date_field and date_field not in changes:
            explicit = changes.get("test_date")
            if explicit:
                changes[date_field] = explicit

        # Keep the row's lifecycle dates coherent after an explicit factual
        # correction (for example completed -> ordered).  The old values are
        # still preserved in record_revisions; they must not remain attached to
        # the corrected current state as contradictory evidence.
        incompatible_dates = {
            "ordered": ("scheduled_date", "sample_collected_date", "completed_date", "cancelled_date"),
            "scheduled": ("sample_collected_date", "completed_date", "cancelled_date"),
            "sample_collected": ("completed_date", "cancelled_date"),
            "completed": ("cancelled_date",),
            "cancelled": ("completed_date",),
        }.get(str(target_status), ())
        for field in incompatible_dates:
            if field not in changes and old.get(field) not in (None, ""):
                changes[field] = None

    if entity_type == "medication" and target_status != old_status:
        # An active/on-hold correction must not retain a terminal course end
        # date.  Terminal corrections never invent an end date.
        if target_status in MEDICATION.active and "end_date" not in changes and old.get("end_date") not in (None, ""):
            changes["end_date"] = None

    columns = {r[1] for r in c.execute(f"PRAGMA table_info({spec.table})").fetchall()}

    if entity_type == "action" and target_status in ACTION.active:
        # Completion metadata belongs only to a terminal outcome.  In
        # particular, reopening a falsely auto-satisfied task must remove the
        # old evidence text as well as the status/timestamps/satisfaction IDs.
        for field in (
            "completion_evidence", "outcome_reason", "resolved_at", "completed_at",
            "satisfied_by_type", "satisfied_by_id",
        ):
            if field in columns:
                clean[field] = None
        if old.get("satisfied_by_type") or old.get("satisfied_by_id"):
            if "match_confidence" in columns:
                clean["match_confidence"] = None

    if entity_type == "action" and status_corrected and target_status != "done" and "completion_evidence" in columns:
        # A correction away from done is not allowed to retain completion proof
        # from the old, incorrect terminal state.
        clean["completion_evidence"] = None

    write_changes = {k: v for k, v in changes.items() if k in columns}
    assigns = [f"{k}=?" for k in write_changes]
    params = list(write_changes.values())

    if entity_type == "action" and target_status != old_status:
        if target_status in ACTION.terminal:
            if "resolved_at" in columns:
                assigns.append("resolved_at=?"); params.append(now)
            if target_status == "done" and "completed_at" in columns:
                assigns.append("completed_at=?"); params.append(now)
            elif status_corrected and "completed_at" in columns:
                # A correction away from done must not leave a completion
                # timestamp attached to the newly cancelled/declined state.
                assigns.append("completed_at=NULL")
            if status_corrected and target_status != "done":
                if "satisfied_by_type" in columns:
                    assigns.append("satisfied_by_type=NULL")
                if "satisfied_by_id" in columns:
                    assigns.append("satisfied_by_id=NULL")
            if "attention_state" in columns:
                assigns.append("attention_state='background'")
            if "attention_reason" in columns:
                assigns.append("attention_reason=?"); params.append("Resolved through the clinical state workflow.")
        elif target_status in ACTION.active:
            if "resolved_at" in columns:
                assigns.append("resolved_at=NULL")
            if "completed_at" in columns:
                assigns.append("completed_at=NULL")
            if "satisfied_by_type" in columns:
                assigns.append("satisfied_by_type=NULL")
            if "satisfied_by_id" in columns:
                assigns.append("satisfied_by_id=NULL")
            if "attention_state" in columns:
                assigns.append("attention_state='active'")
            if "attention_reason" in columns:
                assigns.append("attention_reason=?")
                params.append("Scheduled task." if target_status == "scheduled" else "Active task.")

    if not assigns:
        raise ValueError("The requested update does not change a supported field")
    params.append(entity_id)
    c.execute(f"UPDATE {spec.table} SET {', '.join(assigns)} WHERE id=?", params)

    if entity_type == "action":
        # Recompute normalized intent whenever wording/type/deadline changes, but
        # keep a terminal action out of active attention.
        if any(k in changes for k in ("title", "action_type", "due_date", "order_date", "priority", "recurrence")):
            refresh_action_metadata(c, entity_id, force_attention="background" if target_status in ACTION.terminal else None)
        if target_status != old_status:
            current = _row(c, "action", entity_id) or {}
            # Preserve the task audit vocabulary used by the UI/export while
            # keeping all writes centralized in this gateway.
            if status_corrected:
                event_type = "status_corrected"
            elif target_status == "open" and old_status in ACTION.terminal:
                event_type = "reopen"
            elif target_status in {"done", "cancelled", "declined", "deferred", "superseded"}:
                event_type = str(target_status)
            else:
                event_type = "status_changed"
            record_action_event(
                c, entity_id, event_type, old, current.get("status") or target_status,
                reason=changes.get("outcome_reason") or reason,
                evidence=changes.get("completion_evidence") or (", ".join(source_refs or []) or None),
                new_due_date=current.get("due_date"), details={"actor": actor}, occurred_at=now,
            )
        elif changes:
            current = _row(c, "action", entity_id) or {}
            changed_fields = {k: {"from": old.get(k), "to": current.get(k)} for k in changes if old.get(k) != current.get(k)}
            if changed_fields:
                record_action_event(
                    c, entity_id, "edited", old, current.get("status") or "open",
                    reason=reason, new_due_date=current.get("due_date"),
                    details={"actor": actor, "changes": changed_fields}, occurred_at=now,
                )

    new = _row(c, entity_type, entity_id) or {}
    _record_revision(c, entity_type, entity_id, old, new, reason=reason, actor=actor)

    if entity_type == "test" and new.get("status") in {"completed", "cancelled"}:
        link_open_actions_to_test(c, entity_id, actor=actor)
    elif entity_type == "visit":
        reconcile_actions_with_visit(c, entity_id, actor=actor)
    elif entity_type == "medication":
        reconcile_actions_with_medication(
            c, entity_id, changed_fields=set(changes),
            evidence_date=changes.get("end_date") or changes.get("start_date") or occurred_at, actor=actor,
        )
    return new


def schedule_action(
    c: sqlite3.Connection,
    action_id: int,
    changes: dict | None = None,
    *,
    actor: str = "user",
    reason: str = "Follow-up action scheduled",
    source_refs: list[str] | None = None,
) -> dict:
    """Schedule an action through one lifecycle-aware domain command.

    Scheduling is a distinct intent from an arbitrary status edit.  A prior
    completed/cancelled/deferred action may legitimately become current again
    when a new appointment or follow-up is planned.  The generic lifecycle
    transition graph intentionally remains strict, so this command performs
    the explicit reopen-then-schedule workflow and keeps both transitions in
    the audit trail.
    """
    old = _row(c, "action", action_id)
    if not old:
        raise ValueError(f"action record #{action_id} not found")

    requested = dict(changes or {})
    requested.pop("status", None)
    if not requested and old.get("status") == "scheduled":
        raise ValueError("The action is already scheduled and no new schedule was supplied")

    if old.get("status") in ACTION.terminal:
        # The intermediate open state is intentional: it is the only supported
        # generic transition out of a terminal action, and the following call
        # records the new scheduled state with the normal action event logic.
        update_entity(
            c,
            "action",
            action_id,
            {**requested, "status": "open"},
            actor=actor,
            reason=f"{reason} (reopened for a new schedule)",
            source_refs=source_refs,
        )
        requested = {}

    return update_entity(
        c,
        "action",
        action_id,
        {**requested, "status": "scheduled"},
        actor=actor,
        reason=reason,
        source_refs=source_refs,
    )


def resolve_entity(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    *,
    status: str,
    outcome_reason: str | None = None,
    completion_evidence: str | None = None,
    extra_changes: dict | None = None,
    actor: str = "user",
    reason: str = "Clinical lifecycle resolved",
    source_refs: list[str] | None = None,
    occurred_at: str | None = None,
) -> dict:
    changes = dict(extra_changes or {})
    changes["status"] = status
    if entity_type == "action":
        if outcome_reason:
            changes["outcome_reason"] = outcome_reason
        if completion_evidence:
            changes["completion_evidence"] = completion_evidence
    elif entity_type == "test" and outcome_reason and not changes.get("result_text"):
        changes["result_text"] = outcome_reason
    elif entity_type == "medication" and outcome_reason and not changes.get("notes"):
        changes["notes"] = outcome_reason
    elif entity_type == "condition" and outcome_reason and not changes.get("notes"):
        changes["notes"] = outcome_reason
    return update_entity(c, entity_type, entity_id, changes, actor=actor, reason=reason, source_refs=source_refs, occurred_at=occurred_at)


def reclassify_entity(
    c: sqlite3.Connection,
    source_type: str,
    source_id: int,
    target_type: str,
    *,
    target_values: dict | None = None,
    target_id: int | None = None,
    actor: str = "user",
    reason: str = "Record representation corrected",
    source_refs: list[str] | None = None,
) -> dict:
    """Preserve the old representation and establish the correct canonical one."""
    source = _row(c, source_type, source_id)
    if not source:
        raise ValueError(f"{source_type} record #{source_id} not found")
    if source_type == target_type and not target_id:
        raise ValueError("Reclassification requires a different target type")

    if target_id:
        target = _row(c, target_type, target_id)
        if not target:
            raise ValueError(f"{target_type} record #{target_id} not found")
        created = False
    else:
        values = dict(target_values or {})
        if source.get("person_id") and not values.get("person_id"):
            values["person_id"] = source["person_id"]
        provenance = {
            "source_document_id": source.get("source_document_id") or source.get("order_source_document_id") or source.get("result_source_document_id"),
            "source_text_source_id": source.get("source_text_source_id"),
            "verification": "user_asserted" if actor.startswith("ai") or actor == "user" else source.get("verification") or "ai_derived",
        }
        result = create_entity(c, target_type, values, provenance=provenance, actor=actor, reason=reason,
                               allow_investigation_action_promotion=False)
        target_id = int(result["entity_id"])
        target = result.get("record") or _row(c, target_type, target_id) or {}
        created = bool(result.get("created"))

    if source.get("person_id") and target.get("person_id") and int(source["person_id"]) != int(target["person_id"]):
        raise ValueError("A reclassified clinical record must remain with the same person")

    add_relation(
        c, source_type, source_id, "represented_by", target_type, int(target_id),
        person_id=source.get("person_id") or target.get("person_id"), confidence=1.0,
        provenance=actor, reason=reason,
    )

    # A test-like action is a legacy representation of the investigation, not a
    # second obligation.  Supersede it while keeping the original row/history.
    if source_type == "action" and target_type == "test":
        current = _row(c, "action", source_id) or source
        if current.get("status") in ACTIVE_ACTION_STATUSES:
            update_entity(
                c, "action", source_id,
                {"status": "superseded", "outcome_reason": reason},
                actor=actor, reason=reason, source_refs=source_refs,
            )
        before_link = _row(c, "action", source_id) or current
        c.execute(
            """UPDATE actions SET linked_test_id=?,satisfied_by_type='test',satisfied_by_id=?,attention_state='background',
                      attention_reason='This legacy task is represented by the investigation lifecycle.'
               WHERE id=?""",
            (target_id, target_id, source_id),
        )
        after_link = _row(c, "action", source_id) or before_link
        if after_link != before_link:
            _record_revision(
                c, "action", source_id, before_link, after_link,
                reason=f"{reason}: linked legacy representation to canonical test", actor=actor,
            )
    return {
        "source_entity_type": source_type, "source_entity_id": source_id,
        "target_entity_type": target_type, "target_entity_id": int(target_id),
        "target_created": created, "target": _row(c, target_type, int(target_id)),
    }


def void_entity(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    *,
    actor: str = "user",
    reason: str = "Record confirmed erroneous and removed from current clinical state",
    change_plan_id: int | None = None,
) -> dict:
    """Hide an erroneous canonical fact without destroying its row/provenance."""
    old = _row(c, entity_type, entity_id)
    if not old:
        raise ValueError(f"{entity_type} record #{entity_id} not found")
    previous_state = get_record_state(c, entity_type, entity_id)
    if previous_state and previous_state.get("state") == "voided":
        raise ValueError("Record is already voided")
    state = set_voided(
        c, entity_type, entity_id, reason=reason, actor=actor, change_plan_id=change_plan_id,
    )
    after = {**old, "_record_state": "voided", "_void_reason": reason}
    _record_revision(c, entity_type, entity_id, old, after, reason=reason, actor=actor, source_document_id=old.get("source_document_id"))
    if entity_type == "action":
        record_action_event(
            c, entity_id, "voided", old, old.get("status") or "open", reason=reason,
            details={"actor": actor, "record_state": "voided"},
        )
    return {"entity_type": entity_type, "entity_id": int(entity_id), "record": old, "record_state": state}


def restore_entity(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    *,
    actor: str = "user",
    reason: str = "Previously voided record restored to current clinical state",
) -> dict:
    """Reverse a v5 void operation without reconstructing a deleted row."""
    old = _row(c, entity_type, entity_id)
    if not old:
        raise ValueError(f"{entity_type} record #{entity_id} not found")
    previous_state = get_record_state(c, entity_type, entity_id)
    if not previous_state or previous_state.get("state") != "voided":
        raise ValueError("Record is not voided")
    restore_record(c, entity_type, entity_id, reason=reason, actor=actor)
    after = {**old, "_record_state": "current"}
    _record_revision(c, entity_type, entity_id, {**old, "_record_state": "voided"}, after, reason=reason, actor=actor, source_document_id=old.get("source_document_id"))
    if entity_type == "action":
        record_action_event(
            c, entity_id, "restored", old, old.get("status") or "open", reason=reason,
            details={"actor": actor, "record_state": "current"},
        )
    return {"entity_type": entity_type, "entity_id": int(entity_id), "record": old, "record_state": None}


def link_entities(
    c: sqlite3.Connection,
    source_type: str,
    source_id: int,
    relation_type: str,
    target_type: str,
    target_id: int,
    *,
    actor: str = "user",
    reason: str | None = None,
    unlink: bool = False,
) -> dict:
    source = _row(c, source_type, source_id)
    target = _row(c, target_type, target_id)
    if not source or not target:
        raise ValueError("Both records must exist before they can be related")
    if source.get("person_id") and target.get("person_id") and int(source["person_id"]) != int(target["person_id"]):
        raise ValueError("Related clinical records must belong to the same person")
    if unlink:
        count = remove_relation(c, source_type, source_id, relation_type, target_type, target_id)
        if source_type == "action" and target_type == "test" and relation_type in {"result_of", "satisfies", "related_to"}:
            c.execute("UPDATE actions SET linked_test_id=NULL,match_confidence=NULL WHERE id=? AND linked_test_id=?", (source_id, target_id))
        return {"removed": count}
    rid = add_relation(c, source_type, source_id, relation_type, target_type, target_id,
                       provenance=actor, reason=reason)
    if source_type == "action" and target_type == "test" and relation_type in {"result_of", "satisfies", "related_to"}:
        c.execute("UPDATE actions SET linked_test_id=? WHERE id=?", (target_id, source_id))
    return {"relation_id": rid}


def merge_entities(
    c: sqlite3.Connection,
    entity_type: str,
    source_id: int,
    target_id: int,
    *,
    actor: str = "user",
    reason: str = "Duplicate records merged",
) -> dict:
    """Consolidate duplicates without deleting the absorbed clinical row.

    The survivor receives missing useful fields and all *current* pointers are
    redirected to it.  The absorbed row remains in the vault as historical
    evidence and is hidden from current canonical projections through a
    ``represented_by`` relation.  This makes AI cleanup reversible/auditable
    and avoids destroying data merely to reduce UI clutter.
    """
    spec = get_entity_spec(entity_type)
    source = _row(c, entity_type, source_id)
    target = _row(c, entity_type, target_id)
    if not source or not target:
        raise ValueError("Both merge records must exist")
    if source_id == target_id:
        raise ValueError("A record cannot be merged into itself")
    if source.get("person_id") and target.get("person_id") and source.get("person_id") != target.get("person_id"):
        raise ValueError("Duplicate clinical records must belong to the same person")

    filled = {}
    for field in spec.editable_fields - {"person_id", "status"}:
        if field in target and target.get(field) in (None, "") and source.get(field) not in (None, ""):
            filled[field] = source[field]
    if filled:
        update_entity(c, entity_type, target_id, filled, actor=actor, reason=reason)
        target = _row(c, entity_type, target_id) or target

    # Redirect existing operational relationships first. Then add historical
    # relations from the preserved source to the survivor.
    redirect_relations(c, entity_type, source_id, target_id)
    if entity_type == "test":
        c.execute("UPDATE actions SET linked_test_id=? WHERE linked_test_id=?", (target_id, source_id))
        c.execute("UPDATE actions SET satisfied_by_id=? WHERE satisfied_by_type='test' AND satisfied_by_id=?", (target_id, source_id))
    if entity_type == "visit":
        c.execute("UPDATE actions SET satisfied_by_id=? WHERE satisfied_by_type='visit' AND satisfied_by_id=?", (target_id, source_id))
    if entity_type == "action":
        c.execute("UPDATE actions SET superseded_by_action_id=? WHERE superseded_by_action_id=?", (target_id, source_id))
        # Keep the source action's own events and provenance on the source; they
        # are historical facts about that row.  Copy supporting document links
        # to the survivor rather than moving/deleting the original provenance.
        for raw_src in c.execute("SELECT * FROM action_sources WHERE action_id=?", (source_id,)).fetchall():
            src = dict(raw_src)
            exists = c.execute(
                """SELECT 1 FROM action_sources WHERE action_id=? AND COALESCE(document_id,0)=COALESCE(?,0)
                     AND COALESCE(source_text_source_id,0)=COALESCE(?,0) LIMIT 1""",
                (target_id, src.get("document_id"), src.get("source_text_source_id")),
            ).fetchone()
            if not exists:
                c.execute(
                    """INSERT INTO action_sources(action_id,document_id,source_text_source_id,source_quote,first_seen_at,last_seen_at)
                       VALUES(?,?,?,?,?,?)""",
                    (target_id, src.get("document_id"), src.get("source_text_source_id"), src.get("source_quote"),
                     src.get("first_seen_at"), src.get("last_seen_at")),
                )
        current = _row(c, "action", source_id) or source
        if current.get("status") in ACTIVE_ACTION_STATUSES:
            update_entity(
                c, "action", source_id,
                {"status": "superseded", "outcome_reason": f"Duplicate represented by ACTION-{target_id}."},
                actor=actor, reason=reason,
            )

    # New/future consumers should follow the survivor, while the source row is
    # retained for audit/history.
    c.execute(
        """UPDATE extraction_proposals SET canonical_entity_id=?
             WHERE canonical_entity_type=? AND canonical_entity_id=?""",
        (target_id, entity_type, source_id),
    )
    add_relation(c, entity_type, source_id, "same_clinical_intent", entity_type, target_id,
                 person_id=source.get("person_id") or target.get("person_id"), provenance=actor, reason=reason)
    add_relation(c, entity_type, source_id, "represented_by", entity_type, target_id,
                 person_id=source.get("person_id") or target.get("person_id"), confidence=1.0, provenance=actor, reason=reason)

    preserved = _row(c, entity_type, source_id) or source
    _record_revision(
        c, entity_type, source_id, source,
        {**preserved, "_merge_state": "represented_by", "_merged_into": target_id},
        reason=reason, actor=actor,
    )
    return {
        "entity_type": entity_type, "source_id": source_id, "target_id": target_id,
        "source_preserved": True, "target": _row(c, entity_type, target_id),
    }


def record_change_evidence(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    fields: list[str],
    source_refs: list[str] | None,
    *,
    plan_id: int | None = None,
    assertion_text: str | None = None,
) -> None:
    refs = source_refs or []
    if not refs:
        refs = [f"AI-CHANGE-{plan_id}" if plan_id else "USER-ASSERTION"]
    for field in fields or [None]:
        for ref in refs:
            source_kind = "document" if str(ref).upper().startswith("DOC-") else ("record" if "-" in str(ref) and not str(ref).upper().startswith("AI-") else "user")
            doc_id = text_id = None
            m = re.fullmatch(r"DOC-(\d+)/TEXT-(\d+)", str(ref).strip(), flags=re.I)
            if m:
                doc_id, text_id = map(int, m.groups())
            else:
                dm = re.fullmatch(r"DOC-(\d+)", str(ref).strip(), flags=re.I)
                if dm:
                    doc_id = int(dm.group(1))
            c.execute(
                """INSERT INTO record_evidence(entity_type,entity_id,field_name,source_kind,source_ref,
                          source_document_id,source_text_source_id,change_plan_id,assertion_text)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (entity_type, entity_id, field, source_kind, str(ref), doc_id, text_id, plan_id, assertion_text),
            )


def _legacy_test_action_name(action: dict) -> str:
    return _clean_investigation_title(str(action.get("title") or "Investigation"))


def backfill_legacy_investigation_actions(c: sqlite3.Connection) -> dict[str, int]:
    """Conservatively repair legacy investigation-as-task representations.

    Older extractors sometimes labelled an explicit investigation as ``task``
    rather than ``test``.  Migration therefore uses the normalized intent
    classifier as a second signal, but only for document-derived/non-user rows.
    Nothing is deleted and completed user history is never guessed into a test.
    """
    stats = {"materialized": 0, "linked_existing": 0, "superseded": 0, "skipped": 0}
    rows = c.execute(
        """SELECT * FROM actions
           WHERE source_document_id IS NOT NULL
             AND linked_test_id IS NULL
             AND status IN ('open','needs_confirmation','scheduled','deferred','cancelled','declined')
             AND COALESCE(provenance,'document_extracted') <> 'user_entered'
           ORDER BY id"""
    ).fetchall()
    from services.intents import test_match_score
    for raw in rows:
        action = dict(raw)
        kind, _, confidence = infer_action_intent(action.get("title"), action.get("action_type"))
        explicitly_test = str(action.get("action_type") or "").lower() == "test"
        if not explicitly_test and not (kind == "test" and float(confidence or 0) >= 0.90):
            stats["skipped"] += 1
            continue
        if c.execute(
            """SELECT 1 FROM record_relations WHERE source_entity_type='action' AND source_entity_id=?
                 AND relation_type='represented_by' AND target_entity_type='test' LIMIT 1""",
            (action["id"],),
        ).fetchone():
            continue

        name = _legacy_test_action_name(action)
        candidates = c.execute("SELECT * FROM tests WHERE person_id=? ORDER BY id DESC", (action.get("person_id"),)).fetchall()
        target = None
        for r in candidates:
            if test_match_score(action.get("title"), r["name"], left_is_action=True) >= 0.97:
                target = dict(r)
                break
        if target:
            stats["linked_existing"] += 1
            # A legacy action may contain the later lifecycle outcome while an
            # already-existing canonical test still says "ordered".  Carry the
            # explicit outcome into the test instead of merely linking the two.
            # Never downgrade a completed test and never invent a cancellation
            # date that the source did not provide.
            action_terminal = action.get("status") in {"cancelled", "declined"}
            test_status = str(target.get("status") or "ordered").lower()
            outcome = action.get("outcome_reason") or action.get("notes") or None
            test_changes = {}
            if action_terminal and test_status in {"ordered", "scheduled", "sample_collected", "needs_confirmation"}:
                test_changes["status"] = "cancelled"
            if action_terminal and outcome and not target.get("result_text"):
                test_changes["result_text"] = outcome
            if test_changes:
                target = update_entity(
                    c, "test", int(target["id"]), test_changes,
                    actor="system_migration",
                    reason="Schema v5: legacy investigation outcome reconciled into canonical test",
                )
        else:
            status = "cancelled" if action.get("status") in {"cancelled", "declined"} else "ordered"
            result = create_entity(
                c, "test",
                {
                    "person_id": action.get("person_id"),
                    "name": name,
                    "status": status,
                    "ordered_date": action.get("order_date") or None,
                    "result_text": action.get("outcome_reason") or action.get("notes") or None,
                },
                provenance={
                    "source_document_id": action.get("source_document_id"),
                    "source_text_source_id": action.get("source_text_source_id"),
                    "verification": action.get("verification") or "ai_derived",
                },
                actor="system_migration",
                reason="Schema v5: legacy document-derived investigation task represented by test lifecycle",
                allow_investigation_action_promotion=False,
            )
            target = result["record"]
            stats["materialized"] += 1

        add_relation(
            c, "action", int(action["id"]), "represented_by", "test", int(target["id"]),
            person_id=action.get("person_id"), confidence=max(float(confidence or 0), 0.95 if explicitly_test else 0.90),
            provenance="system_migration", reason="Legacy investigation task represented by canonical test lifecycle",
        )
        before_link = _row(c, "action", int(action["id"])) or action
        c.execute(
            """UPDATE actions SET linked_test_id=?,satisfied_by_type='test',satisfied_by_id=?,
                      attention_state='background',
                      attention_reason='This legacy task is represented by the investigation lifecycle.'
               WHERE id=?""",
            (target["id"], target["id"], action["id"]),
        )
        if action.get("status") in ACTIVE_ACTION_STATUSES:
            update_entity(
                c, "action", int(action["id"]),
                {"status": "superseded", "outcome_reason": "Represented by canonical investigation lifecycle."},
                actor="system_migration", reason="Legacy duplicate investigation task superseded by test lifecycle",
            )
            stats["superseded"] += 1
        else:
            after_link = _row(c, "action", int(action["id"])) or before_link
            _record_revision(
                c, "action", int(action["id"]), before_link, after_link,
                reason="Schema v5: linked legacy investigation task to canonical test lifecycle",
                actor="system_migration",
            )
    return stats


def reconcile_person_state(c: sqlite3.Connection, person_id: int, *, actor: str = "system_reconcile") -> dict[str, int]:
    stats = {"tests": 0, "visits": 0, "medications": 0, "documents": 0, "actions_refreshed": 0}
    for r in c.execute(
        f"SELECT id FROM tests WHERE person_id=? AND status IN ('completed','cancelled') AND {current_record_clause_for_connection(c, 'test','tests')} ORDER BY id",
        (person_id,),
    ).fetchall():
        stats["tests"] += link_open_actions_to_test(c, int(r[0]), actor=actor)
    for r in c.execute(
        f"SELECT id FROM visits WHERE person_id=? AND {current_record_clause_for_connection(c, 'visit','visits')} ORDER BY id",
        (person_id,),
    ).fetchall():
        stats["visits"] += reconcile_actions_with_visit(c, int(r[0]), actor=actor)
    for r in c.execute(
        f"SELECT id FROM medications WHERE person_id=? AND {current_record_clause_for_connection(c, 'medication','medications')} ORDER BY id",
        (person_id,),
    ).fetchall():
        stats["medications"] += reconcile_actions_with_medication(c, int(r[0]), actor=actor)
    doc_ids = [int(r[0]) for r in c.execute(
        """SELECT DISTINCT d.id FROM documents d LEFT JOIN document_people dp ON dp.document_id=d.id
           WHERE d.primary_person_id=? OR dp.person_id=?""", (person_id, person_id)
    ).fetchall()]
    for did in doc_ids:
        stats["documents"] += reconcile_actions_with_document(c, did, actor=actor)
    for r in c.execute(
        f"SELECT id FROM actions WHERE person_id=? AND {current_record_clause_for_connection(c, 'action','actions')}",
        (person_id,),
    ).fetchall():
        try:
            refresh_action_metadata(c, int(r[0]))
            stats["actions_refreshed"] += 1
        except Exception:
            pass
    return stats


def validate_mutation_target(conn, person_id: int, entity_type: str, record_id: int = None):
    """Validate that mutation targets exist and belong to the specified person."""
    valid_tables = {
        "condition": "conditions",
        "medication": "medications",
        "investigation": "investigations",
        "visit": "visits",
        "action": "actions"
    }
    table = valid_tables.get(entity_type)
    if not table:
        return False, f"Invalid entity_type '{entity_type}'"
    
    if record_id is not None:
        try:
            row = conn.execute(f"SELECT id, person_id FROM {table} WHERE id = ?", (record_id,)).fetchone()
            if not row:
                return False, f"Record ID {record_id} does not exist in {table}"
            if row[1] != person_id:
                return False, f"Record ID {record_id} belongs to person {row[1]}, not target person {person_id}"
        except Exception as e:
            return False, f"Target validation error: {str(e)}"
            
    return True, "Valid"

def resolve_entity_ambiguity(candidates: list, user_prompt: str = "") -> dict:
    """Detects ambiguous entity matches to prevent forced arbitrary updates."""
    if not candidates or len(candidates) <= 1:
        return {"needs_clarification": False}
    
    top_score = candidates[0].get("match_score", 0)
    runners_up = [c for c in candidates[1:] if abs(c.get("match_score", 0) - top_score) < 0.05]
    
    if runners_up:
        options = [
            {"id": c.get("id"), "label": c.get("display_name") or c.get("name", "Unknown")}
            for c in [candidates[0]] + runners_up
        ]
        return {
            "needs_clarification": True,
            "reason": "Multiple matching records found with similar relevance.",
            "candidates": options
        }
    return {"needs_clarification": False}
