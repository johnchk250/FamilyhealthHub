from __future__ import annotations

"""Care-intent and attention reconciliation for Family Health Hub.

The medical record and the user's attention queue are deliberately separate:
canonical evidence can remain forever while only concrete, current obligations
stay visible as active tasks.  This module is conservative about automatic
completion and never deletes an action.
"""

import json
import re
import sqlite3
import unicodedata
from datetime import date, datetime

from lifecycle import ACTIVE_ACTION_STATUSES
from services.actions import record_action_event
from services.record_state import current_record_clause_for_connection, is_voided

ACTIVE = tuple(ACTIVE_ACTION_STATUSES)

# Words which describe coordination rather than the underlying target concept.
_ACTION_WORDS = frozenset({
    "a", "an", "and", "after", "before", "at", "by", "for", "from", "in", "of", "on", "the", "to", "with",
    "arrange", "book", "check", "confirm", "do", "get", "obtain", "perform", "please", "schedule",
    "repeat", "recheck", "monitor", "review", "follow", "followup", "follow-up", "up", "return", "visit",
    "consult", "appointment", "see", "bring", "attach", "upload", "collect", "report", "result", "results",
    "test", "tests", "investigation", "investigations", "lab", "labs", "next", "again", "needed", "need",
    "month", "months", "week", "weeks", "day", "days", "year", "years", "cycle", "cycles",
})

_GENERIC_TEST_WORDS = frozenset({
    "test", "tests", "investigation", "investigations", "lab", "labs", "level", "levels", "profile", "panel",
    "blood", "urine", "serum", "plasma", "scan", "imaging", "ultrasound", "sonography", "report", "result",
})

_MEDICATION_VERBS = frozenset({
    "start", "started", "begin", "began", "take", "taking", "continue", "continued", "resume", "restart",
    "stop", "stopped", "discontinue", "discontinued", "hold", "withhold", "pause",
    "finish", "finished", "complete", "completed",
    "increase", "decrease", "reduce", "change", "adjust", "switch", "dose", "dosage", "tablet", "capsule",
    "medicine", "medication", "drug", "prescription",
})


# Conservative equivalence aliases.  These only collapse common spelling/full-name
# variants.  Broad concepts such as "thyroid profile" are intentionally NOT mapped
# to a single analyte such as TSH.
_PHRASE_ALIASES = (
    (r"\bthyroid\s+stimulating\s+hormone\b", "tsh"),
    (r"\bthyrotropin\b", "tsh"),
    (r"\bcomplete\s+blood\s+count\b", "cbc"),
    (r"\bfull\s+blood\s+count\b", "cbc"),
    (r"\bcomplete\s+blood\s+cell\s+count\b", "cbc"),
    (r"\bhemoglobin\s+a1c\b", "hba1c"),
    (r"\bhaemoglobin\s+a1c\b", "hba1c"),
    (r"\bglycated\s+hemoglobin\b", "hba1c"),
    (r"\bglycated\s+haemoglobin\b", "hba1c"),
    (r"\btransvaginal\s+(?:ultrasound|sonography|scan)\b", "tvs"),
    (r"\btrans\s+vaginal\s+(?:ultrasound|sonography|scan)\b", "tvs"),
    (r"\bfasting\s+(?:blood\s+)?glucose\b", "fbg"),
    (r"\bfasting\s+blood\s+sugar\b", "fbg"),
)

_TEST_VERBS = frozenset({"repeat", "recheck", "check", "test", "perform", "do", "obtain", "get", "measure", "monitor"})
_FOLLOWUP_WORDS = frozenset({"follow", "followup", "review", "return", "consult", "appointment", "visit", "see"})
_DOCUMENT_WORDS = frozenset({"bring", "attach", "upload", "collect", "obtain", "document", "report", "records"})
_CONDITIONAL_RE = re.compile(r"\b(if\s+(?:needed|required|symptoms?|pain|fever)|if\s+.*persist|as\s+needed|when\s+needed|prn)\b", re.I)


def normalize_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = "".join(ch if (ch.isalnum() or unicodedata.category(ch).startswith("M")) else " " for ch in text)
    return re.sub(r"\s+", " ", text).strip()


def _alias_text(value: str | None) -> str:
    text = normalize_text(value)
    for pattern, replacement in _PHRASE_ALIASES:
        text = re.sub(pattern, replacement, text)
    return re.sub(r"\s+", " ", text).strip()


def test_concept_tokens(value: str | None, *, strip_action_words: bool = False) -> set[str]:
    tokens = set(_alias_text(value).split())
    if strip_action_words:
        tokens = {t for t in tokens if t not in _ACTION_WORDS and not t.isdigit()}
    else:
        tokens = {t for t in tokens if t not in {"and", "the", "of", "for"} and not t.isdigit()}
    return tokens


def _strong_test_tokens(tokens: set[str]) -> set[str]:
    return {t for t in tokens if t not in _GENERIC_TEST_WORDS and len(t) >= 2}


def test_match_score(left: str | None, right: str | None, *, left_is_action: bool = False) -> float:
    """Return a conservative 0..1 concept match score.

    1.00: normalized text identical
    0.99: alias-normalized token sets identical
    0.98: one specific test concept is fully contained in a compound report name
    lower scores are useful for ranking/link suggestions but are not auto-close safe.
    """
    lnorm = _alias_text(left)
    rnorm = _alias_text(right)
    if not lnorm or not rnorm:
        return 0.0
    if lnorm == rnorm:
        return 1.0
    lt = test_concept_tokens(left, strip_action_words=left_is_action)
    rt = test_concept_tokens(right)
    if not lt or not rt:
        return 0.0
    if lt == rt:
        return 0.99
    smaller, larger = (lt, rt) if len(lt) <= len(rt) else (rt, lt)
    if smaller < larger and smaller <= larger and _strong_test_tokens(smaller):
        # A specific component test may legitimately be represented by a compound
        # result (e.g. TVS -> "TVS and Folliculometry").  Generic words alone are
        # deliberately insufficient for automatic reconciliation.
        return 0.98
    inter = lt & rt
    if not inter:
        return 0.0
    union = lt | rt
    jaccard = len(inter) / len(union)
    if _strong_test_tokens(inter):
        return min(0.94, 0.72 + 0.25 * jaccard)
    return min(0.72, 0.45 + 0.20 * jaccard)


def medication_concept_tokens(value: str | None) -> set[str]:
    return {
        token for token in normalize_text(value).split()
        if token not in _ACTION_WORDS and token not in _MEDICATION_VERBS and len(token) >= 2
    }


def medication_match_score(action_title: str | None, medication_name: str | None) -> float:
    action_tokens = medication_concept_tokens(action_title)
    med_tokens = medication_concept_tokens(medication_name)
    if not action_tokens or not med_tokens:
        return 0.0
    if action_tokens == med_tokens:
        return 1.0
    if med_tokens <= action_tokens:
        return 0.99
    overlap = action_tokens & med_tokens
    if overlap and len(overlap) == len(med_tokens) and len(med_tokens) >= 1:
        return 0.98
    return 0.0


def infer_action_intent(title: str | None, action_type: str | None = None) -> tuple[str, str | None, float]:
    """Infer a stable intent kind/key from an action without changing its wording."""
    raw = normalize_text(title)
    typ = normalize_text(action_type or "task").replace(" ", "_")
    words = set(raw.split())

    if typ == "test" or (words & _TEST_VERBS and not words & _FOLLOWUP_WORDS):
        kind, confidence = "test", 0.98 if typ == "test" else 0.90
    elif typ in {"appointment", "followup"} or words & _FOLLOWUP_WORDS:
        kind, confidence = "followup", 0.96 if typ in {"appointment", "followup"} else 0.88
        # Old extraction occasionally tagged "Repeat TSH" as follow-up.  A pure
        # repeat/recheck instruction is still an objective test intent.
        if words & {"repeat", "recheck", "perform", "measure"} and not words & {"review", "consult", "return", "appointment", "visit", "see"}:
            kind, confidence = "test", 0.93
    elif typ == "document" or (words & _DOCUMENT_WORDS and ("report" in words or "document" in words or "records" in words)):
        kind, confidence = "document", 0.96 if typ == "document" else 0.86
    elif typ == "medication":
        kind, confidence = "medication", 0.95
    else:
        kind, confidence = "task", 0.78

    target_tokens = test_concept_tokens(title, strip_action_words=True)
    if not target_tokens:
        target = raw or None
    else:
        target = " ".join(sorted(target_tokens))
    key = f"{kind}:{target}" if target else None
    return kind, key, confidence


def action_anchor_date(c: sqlite3.Connection, action: dict) -> str | None:
    """Return the date that establishes when an action's intent began.

    A due date is deliberately not an anchor: for a scheduled action it is the
    planned completion date, while ``order_date``/the source document date is
    the date from which a later care intent follows.
    """
    value = str(action.get("order_date") or "").strip()[:10]
    if value:
        return value
    source_id = action.get("source_document_id")
    if source_id:
        row = c.execute("SELECT date FROM documents WHERE id=?", (source_id,)).fetchone()
        if row and row[0]:
            return str(row[0])[:10]
    return None


def action_reference_date(c: sqlite3.Connection, action: dict) -> str | None:
    """Return the best conservative lower bound for evidence chronology."""
    anchor = action_anchor_date(c, action)
    if anchor:
        return anchor
    for key in ("due_date", "created_at"):
        value = str(action.get(key) or "").strip()[:10]
        if value:
            return value
    return None


def action_evidence_is_valid(
    c: sqlite3.Connection,
    action: dict,
    *,
    evidence_type: str,
    evidence_id: int,
    evidence_date: str | None,
) -> bool:
    """Guard automatic completion against stale, same-cycle, or early evidence.

    ``scheduled`` and ``deferred`` actions represent a planned future cycle, so
    evidence before their due date cannot satisfy them.  Follow-up visits must
    also be strictly later than the source/order date; the initiating visit is
    not the follow-up itself.  This check is shared by all auto-reconciliation
    paths and is repeated by ``auto_satisfy_action`` as a final safety boundary.
    """
    if not evidence_date:
        return True
    evidence_day = str(evidence_date).strip()[:10]
    if not evidence_day:
        return True

    # An action that was reopened must not be re-closed by the exact evidence
    # that previously satisfied it, even if a legacy row retained stale fields.
    if str(action.get("satisfied_by_type") or "") == str(evidence_type or ""):
        try:
            if int(action.get("satisfied_by_id")) == int(evidence_id):
                return False
        except (TypeError, ValueError):
            pass

    reference = action_reference_date(c, action)
    if reference and evidence_day < reference[:10]:
        return False

    status = str(action.get("status") or "").strip().lower()
    due_date = str(action.get("due_date") or "").strip()[:10]
    if status in {"scheduled", "deferred"} and due_date and evidence_day < due_date:
        return False

    kind = action.get("intent_kind") or infer_action_intent(action.get("title"), action.get("action_type"))[0]
    anchor = action_anchor_date(c, action)
    if evidence_type == "visit" and kind == "followup" and anchor and evidence_day <= anchor[:10]:
        return False
    return True


def _days_between(a: str | None, b: str | None) -> int | None:
    try:
        if not a or not b:
            return None
        return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)
    except (ValueError, TypeError):
        return None


def attention_for_action(action: dict, *, today: date | None = None) -> tuple[str, str]:
    """Project an action into current attention vs quiet background history."""
    status = action.get("status") or "open"
    if status not in ACTIVE_ACTION_STATUSES:
        return "background", "Resolved actions remain in history, not current attention."
    if status == "scheduled":
        return "active", "Scheduled task."
    if (action.get("provenance") or "") == "user_entered" and not action.get("source_document_id"):
        return "active", "User-created task."
    if action.get("priority") == "high":
        return "active", "High-priority task."
    if action.get("due_date"):
        return "active", "Task has an explicit due date."
    if action.get("recurrence"):
        return "active", "Task has an explicit timing/recurrence rule."

    kind = action.get("intent_kind") or infer_action_intent(action.get("title"), action.get("action_type"))[0]
    text = " ".join(str(action.get(k) or "") for k in ("title", "reason", "notes"))
    if _CONDITIONAL_RE.search(text):
        return "background", "Conditional recommendation is kept in history until it becomes concrete."
    if kind == "task":
        return "background", "Document-derived recommendation has no objective due date or completion target."

    # Concrete but undated extracted intents are useful for a while.  Very old
    # ones stop occupying the attention queue without being falsely marked done.
    ref = str(action.get("last_reaffirmed_at") or action.get("order_date") or action.get("created_at") or "")[:10]
    today = today or date.today()
    try:
        age = (today - date.fromisoformat(ref)).days if ref else None
    except ValueError:
        age = None
    if age is not None and age > 365:
        return "background", "Undated recommendation is over a year old and has not been reaffirmed."
    return "active", "Concrete care intent."


def _add_action_source(c: sqlite3.Connection, action_id: int, document_id: int | None,
                       source_text_source_id: int | None = None, source_quote: str | None = None,
                       seen_at: str | None = None) -> None:
    if not document_id:
        return
    seen_at = seen_at or datetime.now().isoformat(timespec="seconds")
    row = c.execute(
        "SELECT id FROM action_sources WHERE action_id=? AND document_id=? AND COALESCE(source_text_source_id,0)=COALESCE(?,0)",
        (action_id, document_id, source_text_source_id),
    ).fetchone()
    if row:
        c.execute("UPDATE action_sources SET last_seen_at=?,source_quote=COALESCE(source_quote,?) WHERE id=?",
                  (seen_at, source_quote or None, row[0]))
    else:
        c.execute(
            """INSERT INTO action_sources(action_id,document_id,source_text_source_id,source_quote,first_seen_at,last_seen_at)
               VALUES(?,?,?,?,?,?)""",
            (action_id, document_id, source_text_source_id, source_quote or None, seen_at, seen_at),
        )


def refresh_action_metadata(c: sqlite3.Connection, action_id: int, *, force_attention: str | None = None) -> dict:
    row = c.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
    if not row:
        raise ValueError("Action not found")
    action = dict(row)
    kind, key, confidence = infer_action_intent(action.get("title"), action.get("action_type"))
    shadow = {**action, "intent_kind": kind, "intent_key": key, "intent_confidence": confidence}
    attention, reason = attention_for_action(shadow)
    if force_attention in {"active", "background"}:
        attention = force_attention
        reason = "Attention state explicitly preserved by caller."
    c.execute(
        """UPDATE actions SET intent_kind=?,intent_key=?,intent_confidence=?,attention_state=?,attention_reason=? WHERE id=?""",
        (kind, key, confidence, attention, reason, action_id),
    )
    return dict(c.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone())


def _same_cycle(c: sqlite3.Connection, existing: dict, incoming: dict, incoming_doc_id: int | None) -> bool:
    if incoming_doc_id and existing.get("source_document_id") == incoming_doc_id:
        return True
    a = action_reference_date(c, existing)
    b = str(incoming.get("order_date") or "")[:10] or None
    days = _days_between(a, b)
    if days is not None:
        return days <= 120
    # With no useful dates, require essentially the same wording to avoid merging
    # unrelated recurring care cycles indefinitely.
    return normalize_text(existing.get("title")) == normalize_text(incoming.get("title"))


def _matching_test_order_in_document(c: sqlite3.Connection, person_id: int, item: dict,
                                     document_id: int | None) -> dict | None:
    if not document_id:
        return None
    kind, _, _ = infer_action_intent(item.get("title"), item.get("action_type"))
    if kind != "test":
        return None
    rows = c.execute(
        f"""SELECT * FROM tests WHERE person_id=?
           AND (source_document_id=? OR order_source_document_id=?)
           AND status IN ('ordered','scheduled','sample_collected','completed')
           AND {current_record_clause_for_connection(c, 'test','tests')} ORDER BY id DESC""",
        (person_id, document_id, document_id),
    ).fetchall()
    best = None
    best_score = 0.0
    for raw in rows:
        test = dict(raw)
        score = test_match_score(item.get("title"), test.get("name"), left_is_action=True)
        if score > best_score:
            best, best_score = test, score
    return best if best_score >= 0.97 else None


def _matching_medication_in_document(c: sqlite3.Connection, person_id: int, item: dict,
                                         document_id: int | None) -> dict | None:
    if not document_id:
        return None
    kind, _, _ = infer_action_intent(item.get("title"), item.get("action_type"))
    if kind != "medication":
        return None
    rows = c.execute(
        f"""SELECT * FROM medications WHERE person_id=? AND source_document_id=?
               AND {current_record_clause_for_connection(c, 'medication','medications')} ORDER BY id DESC""",
        (person_id, document_id),
    ).fetchall()
    best = None
    best_score = 0.0
    for raw in rows:
        med = dict(raw)
        score = medication_match_score(item.get("title"), med.get("name"))
        if score > best_score:
            best, best_score = med, score
    return best if best_score >= 0.99 else None


def save_document_action(c: sqlite3.Connection, *, person_id: int, item: dict,
                         source_document_id: int | None, source_text_source_id: int | None,
                         verification: str, source_quote: str | None = None,
                         actor: str = "system_auto_verify") -> dict:
    """Create one care intent or merge evidence into an existing one.

    The function never deletes older actions.  Repeated recommendations attach
    provenance to one active intent; a test-order duplicate is represented by the
    test lifecycle instead of creating another task.
    """
    title = str(item.get("title") or "").strip()
    if not title:
        raise ValueError("Action title is required")
    action_type = str(item.get("action_type") or "task").strip().lower()
    if action_type not in {"task", "test", "appointment", "followup", "medication", "document", "other"}:
        action_type = "task"
    incoming = {**item, "title": title, "action_type": action_type}
    kind, key, confidence = infer_action_intent(title, action_type)
    incoming["intent_kind"] = kind
    incoming["intent_key"] = key
    incoming["intent_confidence"] = confidence

    represented = _matching_test_order_in_document(c, person_id, incoming, source_document_id)
    if represented:
        return {"action_id": None, "created": False, "merged": False, "represented_by_test_id": represented["id"], "represented_by_medication_id": None}
    represented_med = _matching_medication_in_document(c, person_id, incoming, source_document_id)
    if represented_med:
        return {"action_id": None, "created": False, "merged": False, "represented_by_test_id": None, "represented_by_medication_id": represented_med["id"]}

    candidates: list[dict] = []
    if key:
        rows = c.execute(
            f"""SELECT * FROM actions WHERE person_id=? AND intent_key=?
               AND status IN ('open','needs_confirmation','scheduled','deferred')
               AND {current_record_clause_for_connection(c, 'action','actions')} ORDER BY id DESC""",
            (person_id, key),
        ).fetchall()
        candidates = [dict(r) for r in rows]
    # Legacy rows may not have been normalized if this function is called during
    # an interrupted upgrade; consider exact title as a safe fallback.
    if not candidates:
        rows = c.execute(
            f"""SELECT * FROM actions WHERE person_id=? AND status IN ('open','needs_confirmation','scheduled','deferred')
               AND lower(trim(title))=lower(trim(?))
               AND {current_record_clause_for_connection(c, 'action','actions')} ORDER BY id DESC""",
            (person_id, title),
        ).fetchall()
        candidates = [dict(r) for r in rows]

    existing = next((a for a in candidates if _same_cycle(c, a, incoming, source_document_id)), None)
    now = datetime.now().isoformat(timespec="seconds")
    seen_date = str(incoming.get("order_date") or "").strip() or now
    if existing:
        _add_action_source(c, existing["id"], source_document_id, source_text_source_id, source_quote, seen_at=now)
        updates: dict[str, object] = {
            "last_reaffirmed_at": seen_date,
            "intent_kind": kind,
            "intent_key": key,
            "intent_confidence": confidence,
            "auto_managed": 1 if existing.get("source_document_id") or source_document_id else existing.get("auto_managed", 0),
        }
        # Preserve user-authored wording.  For document-derived tasks, a newer
        # explicit deadline may refresh the existing care intent.
        incoming_order = str(incoming.get("order_date") or "")[:10]
        existing_order = str(existing.get("order_date") or "")[:10]
        newer_or_same = bool(incoming_order and (not existing_order or incoming_order >= existing_order))
        if incoming.get("due_date") and newer_or_same:
            updates["due_date"] = incoming.get("due_date")
        if incoming.get("priority") == "high":
            updates["priority"] = "high"
        if not existing.get("reason") and incoming.get("reason"):
            updates["reason"] = incoming.get("reason")
        if not existing.get("notes") and incoming.get("notes"):
            updates["notes"] = incoming.get("notes")
        if existing.get("provenance") != "user_entered" or existing.get("source_document_id"):
            updates["provenance"] = "document_extracted"
        assigns = ",".join(f"{k}=?" for k in updates)
        c.execute(f"UPDATE actions SET {assigns} WHERE id=?", (*updates.values(), existing["id"]))
        refreshed = refresh_action_metadata(c, existing["id"])
        record_action_event(
            c, existing["id"], "reaffirmed", existing, refreshed.get("status") or existing["status"],
            reason="Same care intent was documented again; evidence merged instead of creating a duplicate task.",
            evidence=f"Document #{source_document_id}" if source_document_id else None,
            new_due_date=refreshed.get("due_date"),
            details={"intent_key": key, "source_document_id": source_document_id},
        )
        return {"action_id": existing["id"], "created": False, "merged": True, "represented_by_test_id": None}

    provenance = "document_extracted"
    cur = c.execute(
        """INSERT INTO actions(person_id,title,due_date,order_date,status,priority,notes,source_document_id,verification,
                  action_type,reason,provenance,intent_kind,intent_key,intent_confidence,last_reaffirmed_at,auto_managed)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
        (person_id, title, incoming.get("due_date") or None, incoming.get("order_date") or None,
         "open", incoming.get("priority") or "normal", incoming.get("notes") or None, source_document_id,
         verification, action_type, incoming.get("reason") or None, provenance, kind, key, confidence, seen_date),
    )
    action_id = int(cur.lastrowid)
    _add_action_source(c, action_id, source_document_id, source_text_source_id, source_quote, seen_at=now)
    created = refresh_action_metadata(c, action_id)
    record_action_event(
        c, action_id, "created_from_document", {"status": None, "due_date": None}, "open",
        evidence=f"Document #{source_document_id}" if source_document_id else None,
        new_due_date=created.get("due_date"), details={"intent_key": key, "intent_kind": kind},
    )
    return {"action_id": action_id, "created": True, "merged": False, "represented_by_test_id": None}


def auto_satisfy_action(c: sqlite3.Connection, action: dict, *, evidence_type: str, evidence_id: int,
                          evidence_label: str, evidence_date: str | None, match_confidence: float,
                          actor: str = "system_reconcile") -> bool:
    if action.get("status") not in ACTIVE_ACTION_STATUSES or action.get("recurrence"):
        return False
    if not action_evidence_is_valid(
        c, action, evidence_type=evidence_type, evidence_id=evidence_id, evidence_date=evidence_date,
    ):
        return False
    occurred = f"{evidence_date[:10]}T12:00:00" if evidence_date else datetime.now().isoformat(timespec="seconds")
    evidence = f"Automatically satisfied by {evidence_label}."
    cur = c.execute(
        """UPDATE actions SET status='done',completed_at=?,resolved_at=?,completion_evidence=?,outcome_reason=?,
                  satisfied_by_type=?,satisfied_by_id=?,match_confidence=?,attention_state='background',
                  attention_reason='Objective completion evidence was recorded.'
           WHERE id=? AND status IN ('open','needs_confirmation','scheduled','deferred')""",
        (occurred, occurred, evidence, "Satisfied automatically from later canonical evidence.",
         evidence_type, evidence_id, match_confidence, action["id"]),
    )
    if not cur.rowcount:
        return False
    record_action_event(
        c, action["id"], "auto_satisfied", action, "done",
        reason="Objective later evidence satisfied this care intent.", evidence=evidence,
        new_due_date=action.get("due_date"), occurred_at=occurred,
        details={"evidence_type": evidence_type, "evidence_id": evidence_id, "match_confidence": match_confidence, "actor": actor},
    )
    return True


def auto_cancel_action(c: sqlite3.Connection, action: dict, *, evidence_type: str, evidence_id: int,
                       evidence_label: str, evidence_date: str | None, match_confidence: float,
                       reason: str | None = None, actor: str = "system_reconcile") -> bool:
    """Resolve an objective test-intent when its investigation is cancelled.

    Cancellation is not completion: the task is closed as ``cancelled`` rather
    than ``done``.  Follow-up/consultation intents are intentionally not routed
    here because a cancelled investigation may still require clinical review.
    """
    if action.get("status") not in ACTIVE_ACTION_STATUSES or action.get("recurrence"):
        return False
    if not action_evidence_is_valid(
        c, action, evidence_type=evidence_type, evidence_id=evidence_id, evidence_date=evidence_date,
    ):
        return False
    occurred = f"{evidence_date[:10]}T12:00:00" if evidence_date else datetime.now().isoformat(timespec="seconds")
    evidence = f"Automatically reconciled with {evidence_label}."
    outcome = reason or "Underlying investigation was cancelled / not pursued."
    cur = c.execute(
        """UPDATE actions SET status='cancelled',resolved_at=?,completion_evidence=?,outcome_reason=?,
                  linked_test_id=CASE WHEN ?='test' THEN ? ELSE linked_test_id END,
                  satisfied_by_type=?,satisfied_by_id=?,match_confidence=?,attention_state='background',
                  attention_reason='Underlying investigation was cancelled or no longer pursued.'
           WHERE id=? AND status IN ('open','needs_confirmation','scheduled','deferred')""",
        (occurred, evidence, outcome, evidence_type, evidence_id, evidence_type, evidence_id, match_confidence, action["id"]),
    )
    if not cur.rowcount:
        return False
    record_action_event(
        c, action["id"], "auto_cancelled", action, "cancelled",
        reason=outcome, evidence=evidence, new_due_date=action.get("due_date"), occurred_at=occurred,
        details={"evidence_type": evidence_type, "evidence_id": evidence_id, "match_confidence": match_confidence, "actor": actor},
    )
    return True


def reconcile_actions_with_visit(c: sqlite3.Connection, visit_id: int, *, actor: str = "system_reconcile") -> int:
    row = c.execute("SELECT * FROM visits WHERE id=?", (visit_id,)).fetchone()
    if not row or is_voided(c, "visit", int(visit_id)):
        return 0
    visit = dict(row)
    visit_date = str(visit.get("visit_date") or "")[:10]
    actions = [dict(r) for r in c.execute(
        f"""SELECT * FROM actions WHERE person_id=? AND status IN ('open','needs_confirmation','scheduled','deferred')
           AND (intent_kind='followup' OR action_type IN ('appointment','followup'))
           AND {current_record_clause_for_connection(c, 'action','actions')}""",
        (visit["person_id"],),
    ).fetchall()]
    count = 0
    evidence_text = " ".join(str(visit.get(k) or "") for k in ("doctor", "specialty", "facility", "reason"))
    evidence_tokens = {t for t in normalize_text(evidence_text).split() if len(t) >= 3}
    for action in actions:
        if not action_evidence_is_valid(
            c, action, evidence_type="visit", evidence_id=visit_id, evidence_date=visit_date or None,
        ):
            continue
        target = set((action.get("intent_key") or "").partition(":")[2].split())
        score = 0.0
        if target and evidence_tokens and target <= evidence_tokens:
            score = 0.99
        elif target and evidence_tokens and target & evidence_tokens:
            score = 0.90
        # Generic follow-up can be confidently matched when the documented doctor
        # matches the doctor on the source document that generated the task.
        if score < 0.97 and action.get("source_document_id") and visit.get("doctor"):
            src = c.execute("SELECT doctor,facility FROM documents WHERE id=?", (action["source_document_id"],)).fetchone()
            if src and src[0] and normalize_text(src[0]) == normalize_text(visit.get("doctor")):
                score = 0.98
        if score >= 0.97 and auto_satisfy_action(
            c, action, evidence_type="visit", evidence_id=visit_id,
            evidence_label=f"visit #{visit_id}" + (f" with {visit.get('doctor')}" if visit.get("doctor") else ""),
            evidence_date=visit_date or None, match_confidence=score, actor=actor,
        ):
            count += 1
    return count


def reconcile_actions_with_document(c: sqlite3.Connection, document_id: int, *, actor: str = "system_reconcile") -> int:
    row = c.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    if not row:
        return 0
    doc = dict(row)
    pid = doc.get("primary_person_id")
    if not pid:
        return 0
    doc_date = str(doc.get("date") or "")[:10]
    doc_tokens = {t for t in normalize_text(f"{doc.get('title') or ''} {doc.get('doc_type') or ''}").split() if t not in _ACTION_WORDS}
    if not doc_tokens:
        return 0
    actions = [dict(r) for r in c.execute(
        f"""SELECT * FROM actions WHERE person_id=? AND status IN ('open','needs_confirmation','scheduled','deferred')
           AND (intent_kind='document' OR action_type='document')
           AND {current_record_clause_for_connection(c, 'action','actions')}""", (pid,)).fetchall()]
    count = 0
    for action in actions:
        if not action_evidence_is_valid(
            c, action, evidence_type="document", evidence_id=document_id, evidence_date=doc_date or None,
        ):
            continue
        # Never let the source document satisfy a task extracted from itself.
        if action.get("source_document_id") == document_id:
            continue
        target = set((action.get("intent_key") or "").partition(":")[2].split())
        if target and (target <= doc_tokens or (len(target & doc_tokens) >= 2 and len(target & doc_tokens) / len(target) >= 0.8)):
            score = 0.99 if target <= doc_tokens else 0.97
            if auto_satisfy_action(
                c, action, evidence_type="document", evidence_id=document_id,
                evidence_label=f"document #{document_id} ({doc.get('title')})", evidence_date=doc_date or None,
                match_confidence=score, actor=actor,
            ):
                count += 1
    return count


def reconcile_actions_with_medication(
    c: sqlite3.Connection,
    medication_id: int,
    *,
    semantic_event: str | None = None,
    changed_fields: set[str] | list[str] | tuple[str, ...] | None = None,
    evidence_date: str | None = None,
    actor: str = "system_reconcile",
) -> int:
    """Satisfy strong medication intents when the medication course proves them.

    This is intentionally narrower than free-text AI reasoning.  Exact medication
    concept matching plus compatible lifecycle semantics are required, so a later
    medication record can clear obvious "start/stop/change X" clutter while
    ambiguous treatment instructions remain for AI/user review.
    """
    row = c.execute("SELECT * FROM medications WHERE id=?", (medication_id,)).fetchone()
    if not row or is_voided(c, "medication", int(medication_id)):
        return 0
    med = dict(row)
    status = str(med.get("status") or "")
    semantic = str(semantic_event or "").strip().lower()
    changed = set(changed_fields or [])
    event_date = str(
        evidence_date
        or (med.get("end_date") if status in {"completed", "discontinued"} else None)
        or med.get("start_date")
        or ""
    )[:10]
    actions = [dict(r) for r in c.execute(
        f"""SELECT * FROM actions WHERE person_id=?
               AND status IN ('open','needs_confirmation','scheduled','deferred')
               AND (intent_kind='medication' OR action_type='medication')
               AND {current_record_clause_for_connection(c, 'action','actions')}""",
        (med["person_id"],),
    ).fetchall()]
    count = 0
    for action in actions:
        if not action_evidence_is_valid(
            c, action, evidence_type="medication", evidence_id=medication_id, evidence_date=event_date or None,
        ):
            continue
        score = medication_match_score(action.get("title"), med.get("name"))
        if score < 0.99:
            continue
        words = set(normalize_text(action.get("title")).split())
        wants_stop = bool(words & {"stop", "stopped", "discontinue", "discontinued", "hold", "withhold", "pause"})
        wants_complete = bool(words & {"complete", "completed", "finish", "finished"})
        wants_change = bool(words & {"increase", "decrease", "reduce", "change", "adjust", "switch", "dose", "dosage"})
        wants_start = bool(words & {"start", "begin", "take", "continue", "resume", "restart"})
        compatible = False
        if wants_stop:
            compatible = status in {"discontinued", "completed", "on_hold"} or semantic == "medication_stop"
        elif wants_complete:
            compatible = status == "completed"
        elif wants_change:
            compatible = semantic == "medication_change" or bool(changed & {"strength", "schedule", "duration"})
        elif wants_start:
            compatible = status == "active" or semantic in {"medication_start", "medication_change"}
        else:
            compatible = bool(semantic) and status != "needs_confirmation"
        if not compatible:
            continue
        if auto_satisfy_action(
            c, action, evidence_type="medication", evidence_id=medication_id,
            evidence_label=f"medication course #{medication_id} ({med.get('name')})",
            evidence_date=event_date or None, match_confidence=score, actor=actor,
        ):
            count += 1
    return count


def backfill_action_evidence(c: sqlite3.Connection) -> dict[str, int]:
    """Reconcile existing active intents against evidence already in the vault.

    This is deliberately conservative and idempotent.  Only the same high
    confidence visit/document rules used for future records are applied; rows are
    never deleted and every automatic satisfaction creates an action event.
    """
    stats = {"visits": 0, "documents": 0, "medications": 0}
    visits = c.execute(
        f"SELECT id FROM visits WHERE {current_record_clause_for_connection(c, 'visit','visits')} ORDER BY COALESCE(visit_date,''),id"
    ).fetchall()
    for row in visits:
        stats["visits"] += reconcile_actions_with_visit(c, int(row[0]), actor="migration_reconcile")

    medications = c.execute(
        f"SELECT id FROM medications WHERE {current_record_clause_for_connection(c, 'medication','medications')} ORDER BY id"
    ).fetchall()
    for row in medications:
        stats["medications"] += reconcile_actions_with_medication(c, int(row[0]), actor="migration_reconcile")

    documents = c.execute(
        "SELECT id FROM documents ORDER BY COALESCE(date,''),id"
    ).fetchall()
    for row in documents:
        stats["documents"] += reconcile_actions_with_document(c, int(row[0]), actor="migration_reconcile")
    return stats


def repair_invalid_auto_satisfactions(c: sqlite3.Connection) -> dict[str, int]:
    """Reverse historical auto-completions that fail the chronology guard.

    This is intentionally limited to the latest event for each action being an
    ``auto_satisfied`` event.  A later user decision or repair therefore wins,
    and repeated application is idempotent.  The original completion remains
    in the audit trail; a compensating event restores the pre-completion active
    status and clears completion-only metadata.
    """
    repaired = 0
    rows = c.execute(
        """SELECT a.*,e.id event_id,e.from_status evidence_from_status,e.occurred_at evidence_occurred_at,
                         e.evidence,e.details_json
             FROM actions a
             JOIN action_events e ON e.action_id=a.id
            WHERE a.status='done'
              AND e.event_type='auto_satisfied'
              AND e.id=(SELECT MAX(e2.id) FROM action_events e2 WHERE e2.action_id=a.id)"""
    ).fetchall()
    for raw in rows:
        action = dict(raw)
        try:
            details = json.loads(action.get("details_json") or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            details = {}
        evidence_type = str(details.get("evidence_type") or "").strip()
        evidence_id = details.get("evidence_id")
        if not evidence_type or evidence_id in (None, ""):
            continue
        original_status = str(action.get("evidence_from_status") or "open").strip().lower()
        if original_status not in ACTIVE_ACTION_STATUSES:
            original_status = "open"
        # The current row contains the evidence that completed it; validate the
        # historical event itself, not that same completion marker.
        candidate = {
            **action,
            "status": original_status,
            "satisfied_by_type": None,
            "satisfied_by_id": None,
        }
        if action_evidence_is_valid(
            c,
            candidate,
            evidence_type=evidence_type,
            evidence_id=int(evidence_id),
            evidence_date=action.get("evidence_occurred_at"),
        ):
            continue

        now = datetime.now().isoformat(timespec="seconds")
        evidence = action.get("evidence") or f"Automatic completion event #{action['event_id']}"
        cur = c.execute(
            """UPDATE actions SET status=?,completed_at=NULL,resolved_at=NULL,
                      completion_evidence=NULL,outcome_reason=NULL,
                      satisfied_by_type=NULL,satisfied_by_id=NULL,match_confidence=NULL,
                      attention_state='active',
                      attention_reason='Automatic completion was reversed because its evidence was not later than the scheduled intent.'
                 WHERE id=? AND status='done'""",
            (original_status, action["id"]),
        )
        if cur.rowcount:
            record_action_event(
                c,
                int(action["id"]),
                "auto_satisfaction_reversed",
                action,
                original_status,
                reason="Historical automatic completion failed the current chronology guard.",
                evidence=evidence,
                new_due_date=action.get("due_date"),
                occurred_at=now,
                details={
                    "reversed_event_id": int(action["event_id"]),
                    "evidence_type": evidence_type,
                    "evidence_id": int(evidence_id),
                    "restored_status": original_status,
                },
            )
            repaired += 1
    return {"repaired": repaired}


def _merge_duplicate_group(c: sqlite3.Connection, group: list[dict]) -> int:
    """Supersede only strong, same-cycle duplicates; preserve every row/event.

    A genuinely user-created task is always preferred as the live representation.
    Two independently user-created tasks are never consolidated automatically.
    """
    if len(group) < 2:
        return 0

    ordered = sorted(group, key=lambda a: (action_reference_date(c, a) or "", a["id"]), reverse=True)
    user_rows = [a for a in ordered if a.get("provenance") == "user_entered" and not a.get("source_document_id")]
    keeper = user_rows[0] if user_rows else ordered[0]
    count = 0

    for duplicate in ordered:
        if duplicate["id"] == keeper["id"]:
            continue
        if not _same_cycle(
            c, keeper,
            {"title": duplicate.get("title"), "order_date": action_reference_date(c, duplicate)},
            duplicate.get("source_document_id"),
        ):
            continue

        k_user = keeper.get("provenance") == "user_entered" and not keeper.get("source_document_id")
        d_user = duplicate.get("provenance") == "user_entered" and not duplicate.get("source_document_id")
        if k_user and d_user:
            continue

        # Preserve every provenance edge before terminalising the redundant row.
        for src in c.execute(
            "SELECT document_id,source_text_source_id,source_quote,last_seen_at FROM action_sources WHERE action_id=?",
            (duplicate["id"],),
        ).fetchall():
            _add_action_source(c, keeper["id"], src[0], src[1], src[2], src[3])
        if duplicate.get("source_document_id"):
            _add_action_source(c, keeper["id"], duplicate.get("source_document_id"), None, None)

        now = datetime.now().isoformat(timespec="seconds")
        cur = c.execute(
            """UPDATE actions SET status='superseded',resolved_at=?,outcome_reason=?,superseded_by_action_id=?,
                      attention_state='background',attention_reason='Duplicate care intent consolidated during workflow upgrade.'
               WHERE id=? AND status IN ('open','needs_confirmation','scheduled','deferred')""",
            (now, "Duplicate of the same active care intent; retained for audit/history.", keeper["id"], duplicate["id"]),
        )
        if cur.rowcount:
            record_action_event(
                c, duplicate["id"], "auto_superseded_duplicate", duplicate, "superseded",
                reason="Repeated document-derived care intent consolidated into one active task.",
                evidence=f"Live action #{keeper['id']}",
                details={"superseded_by_action_id": keeper["id"]}, occurred_at=now,
            )
            count += 1

    # Do not demote an explicitly user-created keeper during the final refresh.
    refresh_action_metadata(c, keeper["id"], force_attention="active" if user_rows else None)
    return count


def backfill_action_intents(c: sqlite3.Connection) -> dict[str, int]:
    """Idempotent migration/backfill for existing vaults.

    No action is deleted.  Metadata is filled, obvious document-derived duplicates
    are superseded with audit events, and low-value/stale items move to background.
    """
    stats = {"normalized": 0, "backgrounded": 0, "duplicates_superseded": 0, "sources_added": 0}
    rows = [dict(r) for r in c.execute(f"SELECT * FROM actions WHERE {current_record_clause_for_connection(c, 'action','actions')} ORDER BY id").fetchall()]
    for action in rows:
        before_attention = action.get("attention_state")
        if action.get("source_document_id") and (action.get("provenance") in (None, "", "user_entered")) and action.get("verification") != "user_asserted":
            c.execute("UPDATE actions SET provenance='document_extracted',auto_managed=1 WHERE id=?", (action["id"],))
        if action.get("source_document_id"):
            existing_src = c.execute("SELECT 1 FROM action_sources WHERE action_id=? AND document_id=?", (action["id"], action["source_document_id"])).fetchone()
            _add_action_source(c, action["id"], action["source_document_id"], None, None)
            if not existing_src:
                stats["sources_added"] += 1
        refreshed = refresh_action_metadata(c, action["id"])
        stats["normalized"] += 1
        if before_attention != "background" and refreshed.get("attention_state") == "background" and refreshed.get("status") in ACTIVE_ACTION_STATUSES:
            stats["backgrounded"] += 1

    active = [dict(r) for r in c.execute(
        f"""SELECT * FROM actions WHERE status IN ('open','needs_confirmation','scheduled','deferred')
           AND intent_key IS NOT NULL
           AND {current_record_clause_for_connection(c, 'action','actions')} ORDER BY person_id,intent_key,id"""
    ).fetchall()]
    groups: dict[tuple[object, object], list[dict]] = {}
    for action in active:
        groups.setdefault((action.get("person_id"), action.get("intent_key")), []).append(action)
    for group in groups.values():
        stats["duplicates_superseded"] += _merge_duplicate_group(c, group)
    return stats
