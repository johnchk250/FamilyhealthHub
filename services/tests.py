from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

from lifecycle import TEST, LifecycleError
from services.record_state import current_record_clause_for_connection, is_voided
from services.intents import (
    action_reference_date, auto_satisfy_action, auto_cancel_action, infer_action_intent, normalize_text,
    refresh_action_metadata, test_match_score,
)


def normalize_test_name(value: str | None) -> str:
    # Kept as a public compatibility helper for callers/tests.
    return normalize_text(value)


def _result_predates_task(c: sqlite3.Connection, action: dict, result_date: str | None) -> bool:
    if not result_date:
        return False
    reference = action_reference_date(c, action)
    return bool(reference and result_date[:10] < reference[:10])


def _ensure_action_intent(c: sqlite3.Connection, action: dict) -> dict:
    if action.get("intent_kind") and action.get("intent_key"):
        return action
    try:
        return refresh_action_metadata(c, action["id"])
    except (sqlite3.DatabaseError, ValueError):
        # Compatibility with tiny/unit-test schemas while callers migrate.
        kind, key, conf = infer_action_intent(action.get("title"), action.get("action_type"))
        return {**action, "intent_kind": kind, "intent_key": key, "intent_confidence": conf}


def _matching_open_actions(c: sqlite3.Connection, person_id: int, test_name: str, result_date: str | None = None) -> list[dict]:
    rows = c.execute(
        f"""SELECT * FROM actions
           WHERE person_id=? AND status IN ('open','needs_confirmation','scheduled','deferred')
             AND (action_type IS NULL OR action_type IN ('test','task','followup'))
             AND {current_record_clause_for_connection(c, 'action','actions')}
           ORDER BY COALESCE(due_date,created_at),id""",
        (person_id,),
    ).fetchall()
    matches: list[dict] = []
    for raw in rows:
        action = _ensure_action_intent(c, dict(raw))
        if _result_predates_task(c, action, result_date):
            continue
        score = test_match_score(action.get("title"), test_name, left_is_action=True)
        if score >= 0.80:
            action["_match_score"] = score
            matches.append(action)
    matches.sort(key=lambda a: (a.get("_match_score", 0.0), action_reference_date(c, a) or "", a["id"]), reverse=True)
    return matches


def _best_test_for_action(c: sqlite3.Connection, action: dict, tests: list) -> dict | None:
    action = _ensure_action_intent(c, action)
    best = None
    best_rank = (0.0, "")
    for test in tests:
        if test["person_id"] != action["person_id"]:
            continue
        result_date = test.get("test_date") or test.get("completed_date") or test.get("sample_collected_date") or ""
        if _result_predates_task(c, action, result_date or None):
            continue
        score = test_match_score(action.get("title"), test.get("name"), left_is_action=True)
        rank = (score, result_date)
        if score >= 0.80 and rank > best_rank:
            best, best_rank = test, rank
    if best is not None:
        best = dict(best)
        best["_match_score"] = best_rank[0]
    return best


def _linked_test_date(c: sqlite3.Connection, linked_test_id: int | None) -> str:
    if not linked_test_id:
        return ""
    row = c.execute("SELECT test_date,completed_date,sample_collected_date FROM tests WHERE id=?", (linked_test_id,)).fetchone()
    if not row:
        return ""
    return str(row[0] or row[1] or row[2] or "")


def link_open_actions_to_test(c: sqlite3.Connection, test_id: int, *, actor: str = "system_auto_verify") -> int:
    """Reconcile a completed result with current care intents.

    Objective test intents (e.g. "Repeat TSH") auto-complete only at a strong
    concept match.  Follow-up intents (e.g. "Review after TSH") may be linked to
    the result for context but remain open for the later consultation.
    """
    row = c.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
    if not row or is_voided(c, "test", int(test_id)):
        return 0
    test = dict(row)
    test_status = test.get("status")
    if test_status not in {"completed", "cancelled"}:
        return 0
    result_date = (
        test.get("test_date") or test.get("completed_date") or test.get("cancelled_date")
        or test.get("sample_collected_date") or test.get("ordered_date")
    )
    now = datetime.now().isoformat(timespec="seconds")
    changed = 0
    for action in _matching_open_actions(c, test["person_id"], test["name"], result_date=result_date):
        score = float(action.get("_match_score") or 0.0)
        current_id = action.get("linked_test_id")
        current_date = _linked_test_date(c, current_id)
        if current_id and current_date >= (result_date or ""):
            continue

        # Keep the most relevant/newest result linked even when the task is a
        # consultation/follow-up rather than the test itself.
        if score >= 0.84:
            c.execute("UPDATE actions SET linked_test_id=?,match_confidence=? WHERE id=?", (test_id, score, action["id"]))
            event_type = "relinked_result" if current_id else "linked_to_result"
            c.execute(
                """INSERT INTO action_events(action_id,event_type,from_status,to_status,occurred_at,reason,evidence,details_json)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (action["id"], event_type, action["status"], None, now,
                 f"{'Newer ' if current_id else ''}completed result matched ({test['name']})",
                 f"Test record #{test_id}", json.dumps({"match_confidence": score}, ensure_ascii=False)),
            )
            changed += 1

        kind = action.get("intent_kind") or infer_action_intent(action.get("title"), action.get("action_type"))[0]
        if kind == "test" and score >= 0.97 and not action.get("recurrence"):
            current = dict(c.execute("SELECT * FROM actions WHERE id=?", (action["id"],)).fetchone())
            if test_status == "completed":
                resolved = auto_satisfy_action(
                    c, current, evidence_type="test", evidence_id=test_id,
                    evidence_label=f"test result #{test_id} ({test['name']})", evidence_date=result_date,
                    match_confidence=score, actor=actor,
                )
            else:
                resolved = auto_cancel_action(
                    c, current, evidence_type="test", evidence_id=test_id,
                    evidence_label=f"cancelled investigation #{test_id} ({test['name']})", evidence_date=result_date,
                    match_confidence=score, reason=test.get("result_text") or "Investigation was cancelled / not pursued.", actor=actor,
                )
            # The link operation above and lifecycle reconciliation are one
            # operation, so don't double-count the same action.
            if resolved and score < 0.84:
                changed += 1
    return changed


def candidate_tests_for_action(c: sqlite3.Connection, action: dict) -> list[dict]:
    person_id = action.get("person_id")
    if not person_id:
        return []
    rows = c.execute(
        f"""SELECT id,name,status,test_date,result_value,unit,result_text,completed_date
           FROM tests WHERE person_id=? AND status='completed'
             AND {current_record_clause_for_connection(c, 'test','tests')}""", (person_id,),
    ).fetchall()
    tests = [dict(r) for r in rows]
    for t in tests:
        t["match_confidence"] = test_match_score(action.get("title"), t.get("name"), left_is_action=True)
    def date_of(t): return t.get("test_date") or t.get("completed_date") or ""
    tests.sort(key=lambda t: (t.get("match_confidence", 0.0), date_of(t)), reverse=True)
    return tests


def link_action_to_test(c: sqlite3.Connection, action_id: int, test_id: int | None, *,
                        actor: str = "user", reason: str | None = None) -> dict:
    action = dict(c.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone() or {})
    if not action or is_voided(c, "action", int(action_id)):
        raise ValueError("Action not found or is not part of current clinical state")
    now = datetime.now().isoformat(timespec="seconds")
    if test_id is None:
        if action.get("linked_test_id") is not None:
            c.execute("UPDATE actions SET linked_test_id=NULL,match_confidence=NULL WHERE id=?", (action_id,))
            c.execute(
                """INSERT INTO action_events(action_id,event_type,from_status,to_status,occurred_at,reason,evidence,details_json)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (action_id, "unlinked_result", action["status"], None, now,
                 reason or "Result link removed by user", f"Unlinked test record #{action['linked_test_id']}", None),
            )
        return action
    test = c.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
    if not test or is_voided(c, "test", int(test_id)):
        raise ValueError("Test record not found or is not part of current clinical state")
    test = dict(test)
    score = test_match_score(action.get("title"), test.get("name"), left_is_action=True)
    if action.get("linked_test_id") != test_id:
        c.execute("UPDATE actions SET linked_test_id=?,match_confidence=? WHERE id=?", (test_id, score, action_id))
        c.execute(
            """INSERT INTO action_events(action_id,event_type,from_status,to_status,occurred_at,reason,evidence,details_json)
               VALUES(?,?,?,?,?,?,?,?)""",
            (action_id, "linked_to_result", action["status"], None, now,
             reason or "Result selected manually by user", f"Test record #{test_id} ({test['name']})",
             json.dumps({"match_confidence": score}, ensure_ascii=False)),
        )
    return action


def backfill_action_links(c: sqlite3.Connection) -> int:
    """Idempotently reconcile existing active actions against completed results."""
    c.row_factory = sqlite3.Row
    changed = 0
    tests = [dict(r) for r in c.execute(
        f"""SELECT * FROM tests WHERE status='completed'
             AND {current_record_clause_for_connection(c, 'test','tests')}
           ORDER BY COALESCE(test_date,completed_date,sample_collected_date),id"""
    ).fetchall()]
    for test in tests:
        changed += link_open_actions_to_test(c, int(test["id"]), actor="system_migration")
    return changed


def infer_test_status(item: dict) -> str:
    explicit = item.get("status")
    if explicit:
        return TEST.normalize(str(explicit))
    has_result = any(item.get(k) not in (None, "") for k in ("result_value", "result_text"))
    return "completed" if has_result else "ordered"


def _today() -> str:
    return date.today().isoformat()


def lifecycle_date_updates(target: str, event_date: str | None) -> dict[str, str | None]:
    event_date = event_date or _today()
    mapping = {
        "ordered": "ordered_date",
        "scheduled": "scheduled_date",
        "sample_collected": "sample_collected_date",
        "completed": "completed_date",
        "cancelled": "cancelled_date",
    }
    return {mapping[target]: event_date}


def transition_test(c: sqlite3.Connection, test_id: int, target: str, *, event_date: str | None = None,
                    reason: str = "Test lifecycle updated", actor: str = "user") -> dict:
    row = c.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
    if not row:
        raise ValueError("Test not found")
    old = dict(row)
    _, target = TEST.validate_transition(old.get("status") or "completed", target)
    updates = {"status": target, **lifecycle_date_updates(target, event_date)}
    if target == "completed" and not updates.get("completed_date"):
        updates["completed_date"] = event_date or old.get("test_date") or _today()
    assigns = ",".join(f"{k}=?" for k in updates)
    c.execute(f"UPDATE tests SET {assigns} WHERE id=?", (*updates.values(), test_id))
    new = dict(old)
    new.update(updates)
    c.execute(
        """INSERT INTO record_revisions(entity_type,entity_id,person_id,before_json,after_json,source_document_id,change_reason,actor)
           VALUES('test',?,?,?,?,?,?,?)""",
        (test_id, old.get("person_id"), json.dumps(old, ensure_ascii=False, default=str),
         json.dumps(new, ensure_ascii=False, default=str), old.get("source_document_id"), reason, actor),
    )
    if target == "completed":
        link_open_actions_to_test(c, test_id, actor=actor)
    return new


def _matching_open_test(c: sqlite3.Connection, person_id: int, name: str, result_date: str | None = None):
    rows = c.execute(
        f"""SELECT * FROM tests WHERE person_id=? AND status IN ('ordered','scheduled','sample_collected')
             AND {current_record_clause_for_connection(c, 'test','tests')}
           ORDER BY COALESCE(ordered_date,test_date) DESC,id DESC""",
        (person_id,),
    ).fetchall()
    ranked = []
    for raw in rows:
        row = dict(raw)
        ordered = str(row.get("ordered_date") or row.get("test_date") or "")[:10]
        if result_date and ordered and result_date[:10] < ordered:
            continue
        score = test_match_score(row.get("name"), name)
        if score >= 0.97:
            ranked.append((score, ordered, row["id"], raw))
    ranked.sort(reverse=True, key=lambda x: (x[0], x[1], x[2]))
    return ranked[0][3] if ranked else None


def save_test_fact(c: sqlite3.Connection, *, person_id: int, item: dict, source_document_id: int | None,
                   source_text_source_id: int | None, verification: str, actor: str = "system_auto_verify") -> tuple[int, bool]:
    """Create a test/order, or reconcile a result into an existing open order.

    Returns (test_id, linked_existing_order).
    Matching is conservative (same patient + strong normalized concept match +
    chronology).  It accepts common aliases and a specific component inside a
    compound report name while rejecting broad/generic similarities.
    """
    name = (item.get("name") or "").strip()
    if not name:
        raise ValueError("Test name is required")
    status = infer_test_status(item)
    event_date = item.get("test_date") or item.get({
        "ordered": "ordered_date", "scheduled": "scheduled_date", "sample_collected": "sample_collected_date",
        "completed": "completed_date", "cancelled": "cancelled_date",
    }.get(status, "")) or None

    # Later lifecycle statements (scheduled/sample collected/cancelled) belong
    # to the same investigation order when there is a strong open concept match.
    # This prevents "ordered" + "cancelled" from becoming two canonical rows.
    if status in {"scheduled", "sample_collected", "cancelled"}:
        open_row = _matching_open_test(c, person_id, name, event_date)
        if open_row is not None:
            old = dict(open_row)
            current_status = TEST.normalize(old.get("status") or "ordered")
            TEST.validate_transition(current_status, status)
            date_field = {
                "scheduled": "scheduled_date",
                "sample_collected": "sample_collected_date",
                "cancelled": "cancelled_date",
            }[status]
            assignments = ["status=?"]
            params: list[object] = [status]
            if event_date:
                assignments.append(f"{date_field}=?"); params.append(event_date)
            if item.get("result_text") not in (None, ""):
                assignments.append("result_text=?"); params.append(item.get("result_text"))
            if verification:
                assignments.append("verification=?"); params.append(verification)
            params.append(old["id"])
            c.execute(f"UPDATE tests SET {', '.join(assignments)} WHERE id=?", params)
            new = dict(c.execute("SELECT * FROM tests WHERE id=?", (old["id"],)).fetchone())
            c.execute(
                """INSERT INTO record_revisions(entity_type,entity_id,person_id,before_json,after_json,source_document_id,change_reason,actor)
                   VALUES('test',?,?,?,?,?,?,?)""",
                (old["id"], person_id, json.dumps(old, ensure_ascii=False, default=str),
                 json.dumps(new, ensure_ascii=False, default=str), source_document_id,
                 f"Investigation lifecycle reconciled to {status}", actor),
            )
            if status == "cancelled":
                link_open_actions_to_test(c, int(old["id"]), actor=actor)
            return int(old["id"]), True

    if status == "completed":
        open_row = _matching_open_test(c, person_id, name, event_date)
        if open_row is not None:
            old = dict(open_row)
            # Do not invent a historical completion date.  A document/user may
            # establish completion even when the exact date is unknown.
            completed_date = event_date or item.get("completed_date") or None
            c.execute(
                """UPDATE tests SET status='completed',test_date=COALESCE(?,test_date),result_value=?,unit=?,result_text=?,
                          completed_date=?,result_source_document_id=?,source_text_source_id=COALESCE(?,source_text_source_id),verification=?
                   WHERE id=?""",
                (event_date, item.get("result_value") or None, item.get("unit") or None,
                 item.get("result_text") or None, completed_date, source_document_id,
                 source_text_source_id, verification, old["id"]),
            )
            new = dict(c.execute("SELECT * FROM tests WHERE id=?", (old["id"],)).fetchone())
            c.execute(
                """INSERT INTO record_revisions(entity_type,entity_id,person_id,before_json,after_json,source_document_id,change_reason,actor)
                   VALUES('test',?,?,?,?,?,?,?)""",
                (old["id"], person_id, json.dumps(old, ensure_ascii=False, default=str),
                 json.dumps(new, ensure_ascii=False, default=str), source_document_id,
                 "Diagnostic result reconciled with existing ordered investigation", actor),
            )
            link_open_actions_to_test(c, int(old["id"]), actor=actor)
            return int(old["id"]), True

    dates = {
        "ordered_date": None,
        "scheduled_date": None,
        "sample_collected_date": None,
        "completed_date": None,
        "cancelled_date": None,
    }
    date_field = {
        "ordered": "ordered_date", "scheduled": "scheduled_date", "sample_collected": "sample_collected_date",
        "completed": "completed_date", "cancelled": "cancelled_date",
    }[status]
    if event_date:
        dates[date_field] = event_date
    result_doc = source_document_id if status == "completed" else None
    order_doc = source_document_id if status != "completed" else None
    cur = c.execute(
        """INSERT INTO tests(person_id,name,test_date,result_value,unit,result_text,status,source_document_id,source_text_source_id,
                  verification,ordered_date,scheduled_date,sample_collected_date,completed_date,cancelled_date,
                  order_source_document_id,result_source_document_id)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (person_id, name, event_date, item.get("result_value") or None, item.get("unit") or None,
         item.get("result_text") or None, status, source_document_id, source_text_source_id, verification,
         dates["ordered_date"], dates["scheduled_date"], dates["sample_collected_date"],
         dates["completed_date"], dates["cancelled_date"], order_doc, result_doc),
    )
    if status == "completed":
        link_open_actions_to_test(c, int(cur.lastrowid), actor=actor)
    return int(cur.lastrowid), False
