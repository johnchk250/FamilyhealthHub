from __future__ import annotations

"""Validated, review-first AI change plans.

The model is allowed to describe an intended change, but it never supplies SQL,
table names, snapshots, or values that are written directly.  This module
resolves model references against the current database, creates backend-owned
before/after snapshots, and applies an accepted plan inside one SQLite
transaction.
"""

import hashlib
import json
import re
import sqlite3
from datetime import datetime
from typing import Any

from lifecycle import ACTION, CONDITION, MEDICATION, TEST
from services.entity_registry import (
    ENTITY_SPECS, ENTITY_TABLES, DATE_FIELDS, RELATION_TYPES, REF_PREFIX_TO_ENTITY,
    canonicalize_fields, get_entity_spec, mutation_schema_text, normalize_entity_type,
)
from services.clinical_state import (
    create_entity, update_entity, resolve_entity, reclassify_entity, link_entities, merge_entities,
    void_entity, restore_entity, record_change_evidence, reconcile_person_state,
)
from services.record_state import get_record_state


ALLOWED_FIELDS = {key: set(spec.editable_fields) for key, spec in ENTITY_SPECS.items()}
FIELD_ALIASES = {key: dict(spec.aliases) for key, spec in ENTITY_SPECS.items()}
LIFECYCLES = {key: spec.lifecycle for key, spec in ENTITY_SPECS.items() if spec.lifecycle}

PLAN_RESPONSE_TYPES = {"change_plan", "clarification", "no_changes"}
PLAN_OPERATIONS = {"create", "update", "merge", "reclassify", "resolve", "link", "unlink", "void", "restore", "assert_correction"}
RISK_LEVELS = {"low", "medium", "high"}
PLAN_STATUSES = {"proposed", "needs_clarification", "no_changes", "rejected", "stale", "applied", "partially_applied"}

CREATE_PLACEHOLDER_ID = 0
SOURCE_DOCUMENT_REF = re.compile(r"^DOC-(\d+)/TEXT-(\d+)$", re.I)
SOURCE_ENTITY_REF = re.compile(r"^(COND|MED|TEST|VISIT|EVENT|ACTION)-(\d+)$", re.I)
OPERATION_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
SOURCE_ENTITY_TABLES = {prefix: ENTITY_TABLES[key] for prefix, key in REF_PREFIX_TO_ENTITY.items()}

MAX_OPERATIONS = 20
MAX_SUMMARY_LENGTH = 800
MAX_CLARIFICATION_LENGTH = 600
MAX_WARNING_LENGTH = 500
MAX_REASON_LENGTH = 1000
MAX_SOURCE_REFS = 12
MAX_STRING_LENGTH = 4000

FIELD_MAX_LENGTHS = {
    "name": 300,
    "title": 300,
    "event_type": 120,
    "status": 80,
    "priority": 40,
    "action_type": 80,
    "unit": 80,
    "strength": 160,
    "schedule": 300,
    "duration": 300,
    "doctor": 300,
    "specialty": 200,
    "facility": 300,
    "responsible_person": 300,
    "due_time": 80,
    "recurrence": 300,
    "reason": 1000,
    "result_text": 3000,
    "notes": 4000,
    "findings": 4000,
    "plan": 4000,
    "summary": 4000,
    "attention_reason": 1000,
    "outcome_reason": 2000,
    "completion_evidence": 2000,
}


class ChangePlanValidationError(ValueError):
    """Raised when a model proposal cannot be safely converted to a plan."""


def _canonicalize_change_fields(entity_type: str, changes: dict) -> dict:
    """Map model vocabulary to the registry's canonical field names."""
    try:
        return canonicalize_fields(entity_type, changes)
    except ValueError as exc:
        raise ChangePlanValidationError(str(exc)) from exc


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _parse_json(raw: str | None, default: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value
    except (TypeError, json.JSONDecodeError):
        return default


def _dict_row(row: sqlite3.Row | dict | None) -> dict | None:
    return dict(row) if row is not None else None


def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _integer(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise ChangePlanValidationError(f"{label} must be an integer")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ChangePlanValidationError(f"{label} must be an integer") from exc
    if result <= 0:
        raise ChangePlanValidationError(f"{label} must be a positive integer")
    return result


def _text(value: Any, label: str, *, max_length: int = MAX_STRING_LENGTH, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise ChangePlanValidationError(f"{label} is required")
        return None
    if not isinstance(value, (str, int, float, bool)):
        raise ChangePlanValidationError(f"{label} must be a scalar value")
    result = str(value).strip()
    if not result:
        if required:
            raise ChangePlanValidationError(f"{label} is required")
        return None
    if len(result) > max_length:
        raise ChangePlanValidationError(f"{label} is too long")
    return result


def _date(value: Any, label: str) -> str | None:
    result = _text(value, label, max_length=10)
    if result is None:
        return None
    try:
        datetime.strptime(result, "%Y-%m-%d")
    except ValueError as exc:
        raise ChangePlanValidationError(f"{label} must use YYYY-MM-DD") from exc
    return result


def _table_columns(c: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in c.execute(f"PRAGMA table_info({table})").fetchall()}


def _person_exists(c: sqlite3.Connection, person_id: int) -> bool:
    return bool(c.execute("SELECT 1 FROM persons WHERE id=?", (person_id,)).fetchone())


def _entity_scope(c: sqlite3.Connection, entity_type: str, entity_id: int, selected_person_ids: set[int]) -> dict:
    table = ENTITY_TABLES[entity_type]
    row = _dict_row(c.execute(f"SELECT * FROM {table} WHERE id=?", (entity_id,)).fetchone())
    if not row:
        raise ChangePlanValidationError(f"{entity_type} record #{entity_id} was not found")
    current_person = row.get("person_id")
    if current_person is not None and int(current_person) not in selected_person_ids:
        raise ChangePlanValidationError(f"{entity_type} record #{entity_id} is outside the selected people")
    return row


def _source_metadata(c: sqlite3.Connection, entity_type: str, changes: dict, refs: list[str]) -> dict:
    """Resolve source references into backend-owned provenance fields.

    The model may cite a document passage or an existing canonical record, but
    it cannot provide document IDs or provenance columns as write instructions.
    This resolver turns only references already present in the retrieved context
    into safe foreign-key values for a newly created canonical record.
    """
    source_document_id = None
    source_text_source_id = None
    for ref in refs:
        doc_match = SOURCE_DOCUMENT_REF.fullmatch(ref)
        if doc_match:
            document_id, text_source_id = (int(v) for v in doc_match.groups())
            row = c.execute(
                """SELECT d.id document_id, dts.id text_source_id
                     FROM documents d
                     JOIN document_text_sources dts ON dts.document_id=d.id
                    WHERE d.id=? AND dts.id=?""",
                (document_id, text_source_id),
            ).fetchone()
            if row:
                source_document_id = int(row[0])
                source_text_source_id = int(row[1])
                break
            continue

        entity_match = SOURCE_ENTITY_REF.fullmatch(ref)
        if not entity_match:
            continue
        prefix, entity_id = entity_match.groups()
        table = SOURCE_ENTITY_TABLES[prefix.upper()]
        row = _dict_row(c.execute(f"SELECT * FROM {table} WHERE id=?", (int(entity_id),)).fetchone())
        if not row:
            continue
        source_document_id = (
            row.get("order_source_document_id")
            or row.get("result_source_document_id")
            or row.get("source_document_id")
        )
        source_text_source_id = row.get("source_text_source_id")
        if source_document_id:
            break

    if not source_document_id:
        return {}

    metadata = {"source_document_id": int(source_document_id)}
    if source_text_source_id:
        metadata["source_text_source_id"] = int(source_text_source_id)
    if entity_type == "test":
        status = str(changes.get("status") or "ordered")
        if status == "completed":
            metadata["result_source_document_id"] = int(source_document_id)
        else:
            metadata["order_source_document_id"] = int(source_document_id)
    return metadata


def _validate_selected_people(c: sqlite3.Connection, selected_person_ids: list[int] | set[int]) -> set[int]:
    normalized = {_integer(value, "Selected person ID") for value in selected_person_ids}
    if not normalized:
        raise ChangePlanValidationError("Select at least one person")
    missing = sorted(pid for pid in normalized if not _person_exists(c, pid))
    if missing:
        raise ChangePlanValidationError(f"Selected person(s) not found: {', '.join(map(str, missing))}")
    return normalized


def _normalize_change_value(
    c: sqlite3.Connection,
    entity_type: str,
    field: str,
    value: Any,
    old: dict,
    selected_person_ids: set[int],
) -> Any:
    if field == "person_id":
        if value in (None, ""):
            raise ChangePlanValidationError("person_id cannot be empty")
        person_id = _integer(value, "person_id")
        if person_id not in selected_person_ids:
            raise ChangePlanValidationError("A change plan may only move records to a selected person")
        if not _person_exists(c, person_id):
            raise ChangePlanValidationError(f"Target person #{person_id} was not found")
        return person_id
    if field in DATE_FIELDS:
        return _date(value, field)
    if field == "status":
        lifecycle = LIFECYCLES.get(entity_type)
        if not lifecycle:
            raise ChangePlanValidationError(f"Status changes are not supported for {entity_type} records")
        target = lifecycle.normalize(_text(value, "status", max_length=80))
        current = lifecycle.normalize(old.get("status") or "")
        lifecycle.validate_transition(current, target)
        return target
    if field in {"attention_state"}:
        result = _text(value, field, max_length=80)
        if result not in {"active", "background", "snoozed"}:
            raise ChangePlanValidationError("attention_state must be active, background, or snoozed")
        return result
    if field in {"priority"}:
        result = _text(value, field, max_length=40)
        if result not in {"low", "normal", "high"}:
            raise ChangePlanValidationError("priority must be low, normal, or high")
        return result
    return _text(value, field, max_length=FIELD_MAX_LENGTHS.get(field, MAX_STRING_LENGTH))


def _normalize_create_value(
    c: sqlite3.Connection,
    entity_type: str,
    field: str,
    value: Any,
    selected_person_ids: set[int],
) -> Any:
    """Normalize a create value without pretending a new row has a prior state."""
    if field == "status":
        lifecycle = LIFECYCLES.get(entity_type)
        if not lifecycle:
            raise ChangePlanValidationError(f"Status changes are not supported for {entity_type} records")
        return lifecycle.normalize(_text(value, "status", max_length=80))
    return _normalize_change_value(c, entity_type, field, value, {}, selected_person_ids)


def _required_fields(entity_type: str, state: dict) -> None:
    required = {
        "condition": ("person_id", "name"),
        "medication": ("person_id", "name"),
        "test": ("person_id", "name"),
        "visit": ("person_id", "visit_date"),
        "timeline": ("person_id", "event_date", "event_type", "title"),
        "action": ("title",),
    }[entity_type]
    for field in required:
        if state.get(field) in (None, ""):
            raise ChangePlanValidationError(f"{entity_type} would have an empty required field: {field}")


def _normalize_refs(raw: Any, available_refs: set[str]) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ChangePlanValidationError("source_refs must be an array")
    if len(raw) > MAX_SOURCE_REFS:
        raise ChangePlanValidationError("Too many source references in one operation")
    refs = []
    for item in raw:
        ref = _text(item, "source reference", max_length=120, required=True).strip("[]").upper()
        if ref not in available_refs:
            raise ChangePlanValidationError(f"Unknown source reference: {ref}")
        if ref not in refs:
            refs.append(ref)
    return refs


def _risk(value: Any, label: str = "risk_level") -> str:
    result = (_text(value, label, max_length=20) or "medium").lower()
    if result not in RISK_LEVELS:
        raise ChangePlanValidationError(f"{label} must be low, medium, or high")
    return result


def _max_risk(*values: str) -> str:
    order = {"low": 0, "medium": 1, "high": 2}
    return max((v for v in values if v in RISK_LEVELS), key=lambda v: order[v], default="medium")


def _operation_error(index: int, message: str) -> ChangePlanValidationError:
    return ChangePlanValidationError(f"Operation {index + 1}: {message}")

def _operation_key(value: Any, label: str) -> str | None:
    raw = _text(value, label, max_length=40)
    if raw is None:
        return None
    key = raw.strip().lower()
    if not OPERATION_KEY_RE.fullmatch(key):
        raise ChangePlanValidationError(f"{label} must start with a letter and contain only lowercase letters, digits, or underscores")
    return key



def _create_absence_state(op: dict) -> dict:
    after = op.get("after") or {}
    provenance = after.get("_provenance") or {}
    return {
        "absent": True,
        "entity_type": op.get("entity_type"),
        "person_id": after.get("person_id"),
        "label": after.get("name") or after.get("title"),
        "source_document_id": provenance.get("source_document_id"),
    }


def _create_conflict_snapshot(c: sqlite3.Connection, op: dict) -> dict | None:
    """Find a row that appeared after a proposed create was generated."""
    after = op.get("after") or {}
    provenance = after.get("_provenance") or {}
    document_id = provenance.get("source_document_id")
    person_id = after.get("person_id")
    if not document_id or person_id in (None, ""):
        return None
    entity_type = op["entity_type"]
    table = ENTITY_TABLES[entity_type]
    columns = _table_columns(c, table)
    label_field = "name" if "name" in columns else "title" if "title" in columns else None
    label = after.get(label_field) if label_field else None
    if not label:
        return None
    source_fields = [
        field for field in ("source_document_id", "order_source_document_id", "result_source_document_id")
        if field in columns
    ]
    if not source_fields:
        return None
    source_clause = " OR ".join(f"{field}=?" for field in source_fields)
    row = c.execute(
        f"SELECT * FROM {table} WHERE person_id=? AND {label_field}=? AND ({source_clause}) LIMIT 1",
        (int(person_id), label, *([int(document_id)] * len(source_fields))),
    ).fetchone()
    return {"present": _dict_row(row)} if row else None


def _normalize_entity_type(value: Any, label: str = "entity_type") -> str:
    raw = _text(value, label, max_length=40, required=True)
    key = normalize_entity_type(raw)
    if key not in ENTITY_TABLES:
        raise ChangePlanValidationError(f"unsupported {label}: {raw}")
    return key


CORRECTION_POLARITIES = {"corrected", "denied", "qualified", "replaced"}


def _correction_snapshot(c: sqlite3.Connection, person_id: int, concept: str) -> dict:
    concept_key = re.sub(r"\s+", " ", str(concept or "").strip()).casefold()
    rows = []
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clinical_corrections'").fetchone():
        rows = [
            _dict_row(r) for r in c.execute(
                """SELECT id,person_id,concept,corrected_assertion,polarity,entity_type,entity_id,status,updated_at
                     FROM clinical_corrections
                    WHERE person_id=? AND lower(trim(concept))=? AND status='active'
                    ORDER BY id""",
                (int(person_id), concept_key),
            ).fetchall()
        ]
    return {"person_id": int(person_id), "concept_key": concept_key, "active_corrections": rows}


def _normalize_correction_changes(c: sqlite3.Connection, raw: Any, selected: set[int]) -> dict:
    if not isinstance(raw, dict):
        raise ChangePlanValidationError("assert_correction changes must be an object")
    allowed = {
        "person_id", "concept", "original_claim", "corrected_assertion", "polarity",
        "related_entity_type", "related_entity_id",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ChangePlanValidationError(f"assert_correction unknown field(s): {', '.join(unknown)}")
    values = dict(raw)
    if values.get("person_id") in (None, "") and len(selected) == 1:
        values["person_id"] = next(iter(selected))
    person_id = _integer(values.get("person_id"), "person_id")
    if person_id not in selected:
        raise ChangePlanValidationError("correction person_id is outside the selected people")
    concept = _text(values.get("concept"), "concept", max_length=300, required=True) or ""
    corrected = _text(values.get("corrected_assertion"), "corrected_assertion", max_length=3000, required=True) or ""
    original = _text(values.get("original_claim"), "original_claim", max_length=2000)
    polarity = (_text(values.get("polarity"), "polarity", max_length=30) or "corrected").lower()
    if polarity not in CORRECTION_POLARITIES:
        raise ChangePlanValidationError("polarity must be corrected, denied, qualified, or replaced")
    related_type = None
    related_id = None
    if values.get("related_entity_type") not in (None, "") or values.get("related_entity_id") not in (None, ""):
        related_type = _normalize_entity_type(values.get("related_entity_type"), "related_entity_type")
        related_id = _integer(values.get("related_entity_id"), "related_entity_id")
        row = _entity_scope(c, related_type, related_id, selected)
        if int(row.get("person_id") or person_id) != person_id:
            raise ChangePlanValidationError("related correction record belongs to a different person")
    return {
        "person_id": person_id,
        "concept": re.sub(r"\s+", " ", concept).strip(),
        "original_claim": original,
        "corrected_assertion": corrected,
        "polarity": polarity,
        "related_entity_type": related_type,
        "related_entity_id": related_id,
    }


def _field_snapshot(entity_type: str, entity_id: int, row: dict | None, fields: list[str] | set[str]) -> dict:
    return {
        "entity_type": entity_type,
        "entity_id": int(entity_id),
        "fields": {field: (row or {}).get(field) for field in sorted(set(fields))},
    }


def _relation_snapshot(
    c: sqlite3.Connection,
    source_type: str,
    source_id: int,
    relation_type: str,
    target_type: str,
    target_id: int,
) -> dict:
    present = bool(c.execute(
        """SELECT 1 FROM record_relations
             WHERE source_entity_type=? AND source_entity_id=? AND relation_type=?
               AND target_entity_type=? AND target_entity_id=?""",
        (source_type, source_id, relation_type, target_type, target_id),
    ).fetchone())
    return {
        "source_entity_type": source_type,
        "source_entity_id": int(source_id),
        "relation_type": relation_type,
        "target_entity_type": target_type,
        "target_entity_id": int(target_id),
        "present": present,
    }


def _normalize_create_changes(
    c: sqlite3.Connection,
    entity_type: str,
    raw_changes: Any,
    selected: set[int],
    refs: list[str],
) -> tuple[dict, dict]:
    if not isinstance(raw_changes, dict):
        raise ChangePlanValidationError("changes must be an object")
    changes = _canonicalize_change_fields(entity_type, raw_changes)
    unsupported = sorted(set(changes) - ALLOWED_FIELDS[entity_type])
    if unsupported:
        raise ChangePlanValidationError(f"field(s) cannot be changed: {', '.join(unsupported)}")
    if "person_id" not in changes and len(selected) == 1 and "person_id" in ALLOWED_FIELDS[entity_type]:
        changes["person_id"] = next(iter(selected))
    normalized = {
        field: _normalize_create_value(c, entity_type, field, value, selected)
        for field, value in changes.items()
    }
    _required_fields(entity_type, normalized)
    provenance = _source_metadata(c, entity_type, normalized, refs)
    return normalized, provenance


def normalize_model_plan(
    c: sqlite3.Connection,
    model_plan: Any,
    selected_person_ids: list[int] | set[int],
    available_refs: list[str] | set[str],
) -> dict:
    """Validate semantic model operations and resolve backend-owned snapshots.

    The model describes domain intentions (resolve, reclassify, link, etc.), not
    SQL.  This function canonicalizes vocabulary and freezes only the state that
    matters to each operation so unrelated background metadata does not make a
    review card stale.
    """
    if not isinstance(model_plan, dict):
        raise ChangePlanValidationError("The AI response was not a JSON object")
    allowed_top = {"response_type", "summary", "clarification", "risk_level", "warnings", "operations"}
    unknown = sorted(set(model_plan) - allowed_top)
    if unknown:
        raise ChangePlanValidationError(f"Unknown change-plan field(s): {', '.join(unknown)}")

    selected = _validate_selected_people(c, selected_person_ids)
    response_type = _text(model_plan.get("response_type"), "response_type", max_length=30, required=True)
    if response_type not in PLAN_RESPONSE_TYPES:
        raise ChangePlanValidationError("response_type must be change_plan, clarification, or no_changes")
    summary = _text(model_plan.get("summary"), "summary", max_length=MAX_SUMMARY_LENGTH) or ""
    clarification = _text(model_plan.get("clarification"), "clarification", max_length=MAX_CLARIFICATION_LENGTH)
    plan_risk = _risk(model_plan.get("risk_level"), "risk_level")
    raw_warnings = model_plan.get("warnings") or []
    if not isinstance(raw_warnings, list) or len(raw_warnings) > 20:
        raise ChangePlanValidationError("warnings must be an array with at most 20 items")
    warnings = [_text(v, "warning", max_length=MAX_WARNING_LENGTH, required=True) for v in raw_warnings]
    warnings = [v for v in warnings if v]
    operations = model_plan.get("operations") or []
    if not isinstance(operations, list) or len(operations) > MAX_OPERATIONS:
        raise ChangePlanValidationError(f"operations must be an array with at most {MAX_OPERATIONS} items")
    if response_type in {"clarification", "no_changes"} and operations:
        raise ChangePlanValidationError("A clarification/no_changes response cannot contain operations")
    if response_type == "clarification" and not clarification:
        raise ChangePlanValidationError("A clarification response must include clarification")

    available = {str(v).strip().strip("[]").upper() for v in available_refs}
    normalized_ops: list[dict] = []
    touched_sources: set[tuple[str, int]] = set()
    seen_creates: set[tuple[Any, ...]] = set()
    seen_relations: set[tuple[Any, ...]] = set()
    produced_keys: dict[str, tuple[str, int]] = {}

    for index, raw_op in enumerate(operations):
        try:
            if not isinstance(raw_op, dict):
                raise ChangePlanValidationError("must be an object")
            allowed = {
                "operation", "operation_key", "entity_type", "entity_id", "entity_operation_key",
                "target_entity_type", "target_entity_id", "target_operation_key",
                "relation_type", "changes", "reason", "source_refs", "risk_level",
            }
            unknown_op = sorted(set(raw_op) - allowed)
            if unknown_op:
                raise ChangePlanValidationError(f"unknown field(s): {', '.join(unknown_op)}")
            operation = (_text(raw_op.get("operation"), "operation", max_length=30, required=True) or "").lower()
            if operation not in PLAN_OPERATIONS:
                raise ChangePlanValidationError(
                    "operation must be create, update, resolve, reclassify, merge, link, unlink, void, restore, or assert_correction"
                )
            operation_key = _operation_key(raw_op.get("operation_key"), "operation_key")
            if operation_key and operation not in {"create", "reclassify", "merge"}:
                raise ChangePlanValidationError("operation_key is only supported on create, reclassify, or merge operations")
            if operation_key and operation_key in produced_keys:
                raise ChangePlanValidationError(f"duplicate operation_key: {operation_key}")
            refs = _normalize_refs(raw_op.get("source_refs"), available)
            reason = _text(raw_op.get("reason"), "reason", max_length=MAX_REASON_LENGTH, required=True) or ""
            op_risk = _risk(raw_op.get("risk_level"), "risk_level")

            if operation == "assert_correction":
                if raw_op.get("entity_id") not in (None, "", 0, "0"):
                    raise ChangePlanValidationError("assert_correction must not specify entity_id")
                if raw_op.get("target_entity_id") not in (None, "") or raw_op.get("target_entity_type") not in (None, ""):
                    raise ChangePlanValidationError("assert_correction cannot specify a target record")
                values = _normalize_correction_changes(c, raw_op.get("changes") or {}, selected)
                before = _correction_snapshot(c, values["person_id"], values["concept"])
                if not refs:
                    warnings.append("Clinical correction has no document citation; it will be preserved explicitly as a user-approved correction rather than attributed to a source document.")
                    op_risk = _max_risk(op_risk, "high")
                else:
                    op_risk = _max_risk(op_risk, "medium")
                normalized_ops.append({
                    "sequence": index, "operation": operation, "operation_key": None, "entity_type": "correction",
                    "entity_id": CREATE_PLACEHOLDER_ID, "entity_operation_key": None,
                    "target_entity_type": None, "target_entity_id": None, "target_operation_key": None,
                    "relation_type": None, "before": before, "after": values, "changes": values,
                    "reason": reason, "source_refs": refs, "risk_level": op_risk,
                    "expected_hash": _hash(before),
                })
                plan_risk = _max_risk(plan_risk, op_risk)
                continue

            entity_type = _normalize_entity_type(raw_op.get("entity_type"))

            if operation == "create":
                if raw_op.get("entity_id") not in (None, "", 0, "0"):
                    raise ChangePlanValidationError("create operations must not specify entity_id")
                if raw_op.get("target_entity_id") not in (None, "") or raw_op.get("target_entity_type") not in (None, ""):
                    raise ChangePlanValidationError("create operations cannot specify a target record")
                changes, provenance = _normalize_create_changes(c, entity_type, raw_op.get("changes") or {}, selected, refs)
                label = changes.get("name") or changes.get("title") or changes.get("visit_date") or changes.get("event_date")
                create_key = (entity_type, changes.get("person_id"), str(label or "").lower(), changes.get("status"))
                if create_key in seen_creates:
                    raise ChangePlanValidationError("duplicate create operation")
                seen_creates.add(create_key)
                after = dict(changes)
                if provenance:
                    after["_provenance"] = provenance
                if not refs:
                    warnings.append(f"New {entity_type} record has no retrieved source reference; it will be stored as a user-approved assertion.")
                    op_risk = _max_risk(op_risk, "medium")
                absence = {
                    "absent": True, "entity_type": entity_type, "person_id": changes.get("person_id"),
                    "label": label, "source_document_id": provenance.get("source_document_id"),
                }
                normalized_ops.append({
                    "sequence": index, "operation": operation, "operation_key": operation_key, "entity_type": entity_type,
                    "entity_id": CREATE_PLACEHOLDER_ID, "entity_operation_key": None,
                    "target_entity_type": None, "target_entity_id": None, "target_operation_key": None,
                    "relation_type": None, "before": absence, "after": after, "changes": changes,
                    "reason": reason, "source_refs": refs, "risk_level": op_risk,
                    "expected_hash": _hash(absence),
                })
                if operation_key:
                    produced_keys[operation_key] = (entity_type, index)
                plan_risk = _max_risk(plan_risk, op_risk)
                continue

            # Relationships may refer to canonical records created/reclassified
            # earlier in this same coherent plan.  This lets one approval both
            # repair representation and connect the resulting records.
            if operation in {"link", "unlink"}:
                source_op_key = _operation_key(raw_op.get("entity_operation_key"), "entity_operation_key")
                target_op_key = _operation_key(raw_op.get("target_operation_key"), "target_operation_key")
                if source_op_key:
                    if raw_op.get("entity_id") not in (None, "", 0, "0"):
                        raise ChangePlanValidationError("use either entity_id or entity_operation_key, not both")
                    if source_op_key not in produced_keys:
                        raise ChangePlanValidationError("entity_operation_key must refer to an earlier create/reclassify/merge operation")
                    expected_type, _ = produced_keys[source_op_key]
                    if entity_type != expected_type:
                        raise ChangePlanValidationError(f"entity_type must match the output type of {source_op_key}: {expected_type}")
                    entity_id = CREATE_PLACEHOLDER_ID
                else:
                    entity_id = _integer(raw_op.get("entity_id"), "entity_id")
                    _entity_scope(c, entity_type, entity_id, selected)

                target_type = _normalize_entity_type(raw_op.get("target_entity_type") or entity_type, "target_entity_type")
                if target_op_key:
                    if raw_op.get("target_entity_id") not in (None, "", 0, "0"):
                        raise ChangePlanValidationError("use either target_entity_id or target_operation_key, not both")
                    if target_op_key not in produced_keys:
                        raise ChangePlanValidationError("target_operation_key must refer to an earlier create/reclassify/merge operation")
                    expected_target_type, _ = produced_keys[target_op_key]
                    if target_type != expected_target_type:
                        raise ChangePlanValidationError(f"target_entity_type must match the output type of {target_op_key}: {expected_target_type}")
                    target_id = CREATE_PLACEHOLDER_ID
                else:
                    target_id = _integer(raw_op.get("target_entity_id"), "target_entity_id")
                    _entity_scope(c, target_type, target_id, selected)

                relation_type = (_text(raw_op.get("relation_type"), "relation_type", max_length=60, required=True) or "").lower()
                if relation_type not in RELATION_TYPES:
                    raise ChangePlanValidationError(f"unsupported relation_type: {relation_type}")
                if raw_op.get("changes") not in (None, {}, ""):
                    raise ChangePlanValidationError("link/unlink changes must be empty")
                relation_key = (operation, entity_type, source_op_key or entity_id, relation_type, target_type, target_op_key or target_id)
                if relation_key in seen_relations:
                    raise ChangePlanValidationError("duplicate relationship operation")
                seen_relations.add(relation_key)
                if source_op_key or target_op_key:
                    snapshot = {
                        "source_entity_type": entity_type, "source_entity_id": entity_id,
                        "source_operation_key": source_op_key, "relation_type": relation_type,
                        "target_entity_type": target_type, "target_entity_id": target_id,
                        "target_operation_key": target_op_key, "present": False, "deferred": True,
                    }
                else:
                    snapshot = _relation_snapshot(c, entity_type, entity_id, relation_type, target_type, target_id)
                desired_present = operation == "link"
                if not snapshot.get("deferred") and snapshot["present"] == desired_present:
                    raise ChangePlanValidationError("the requested relationship state already exists")
                normalized_ops.append({
                    "sequence": index, "operation": operation, "operation_key": None, "entity_type": entity_type,
                    "entity_id": entity_id, "entity_operation_key": source_op_key,
                    "target_entity_type": target_type, "target_entity_id": target_id, "target_operation_key": target_op_key,
                    "relation_type": relation_type, "before": snapshot,
                    "after": {**snapshot, "present": desired_present}, "changes": {},
                    "reason": reason, "source_refs": refs, "risk_level": op_risk,
                    "expected_hash": _hash(snapshot),
                })
                plan_risk = _max_risk(plan_risk, op_risk)
                continue

            entity_id = _integer(raw_op.get("entity_id"), "entity_id")
            source_key = (entity_type, entity_id)
            if source_key in touched_sources and operation not in {"link", "unlink"}:
                raise ChangePlanValidationError("the same source record cannot be clinically mutated twice in one plan")
            old = _entity_scope(c, entity_type, entity_id, selected)

            if operation in {"void", "restore"}:
                if raw_op.get("changes") not in (None, {}, ""):
                    raise ChangePlanValidationError("void/restore changes must be empty; describe the reason in reason")
                state = get_record_state(c, entity_type, entity_id)
                current_voided = bool(state and state.get("state") == "voided")
                if operation == "void" and current_voided:
                    raise ChangePlanValidationError("record is already voided")
                if operation == "restore" and not current_voided:
                    raise ChangePlanValidationError("record is not voided")
                snapshot = {"entity_type": entity_type, "entity_id": entity_id, "voided": current_voided}
                touched_sources.add(source_key)
                op_risk = _max_risk(op_risk, "high" if operation == "void" else "medium")
                if not refs:
                    warnings.append(f"{operation} {entity_type} #{entity_id} has no retrieved evidence reference; approval will be recorded as the evidence source.")
                normalized_ops.append({
                    "sequence": index, "operation": operation, "operation_key": None, "entity_type": entity_type,
                    "entity_id": entity_id, "entity_operation_key": None, "target_entity_type": None, "target_entity_id": None,
                    "target_operation_key": None, "relation_type": None, "before": {**old, "_record_state": "voided" if current_voided else "current"},
                    "after": {**old, "_record_state": "voided" if operation == "void" else "current"},
                    "changes": {}, "reason": reason, "source_refs": refs, "risk_level": op_risk,
                    "expected_hash": _hash(snapshot),
                })
                plan_risk = _max_risk(plan_risk, op_risk)
                continue

            if operation in {"update", "resolve"}:
                changes_raw = raw_op.get("changes") or {}
                if not isinstance(changes_raw, dict):
                    raise ChangePlanValidationError("changes must be an object")
                changes = _canonicalize_change_fields(entity_type, changes_raw)
                unsupported = sorted(set(changes) - ALLOWED_FIELDS[entity_type])
                if unsupported:
                    raise ChangePlanValidationError(f"field(s) cannot be changed: {', '.join(unsupported)}")
                if operation == "resolve" and "status" not in changes:
                    raise ChangePlanValidationError("resolve operations require a target status in changes.status")
                if not changes:
                    raise ChangePlanValidationError("update/resolve requires at least one change")
                normalized = {
                    field: _normalize_change_value(c, entity_type, field, value, old, selected)
                    for field, value in changes.items()
                }
                after = dict(old)
                after.update(normalized)
                _required_fields(entity_type, after)
                changed = {k: v for k, v in normalized.items() if old.get(k) != v}
                if not changed:
                    raise ChangePlanValidationError("the requested values already match the record")
                snapshot = _field_snapshot(entity_type, entity_id, old, changed.keys())
                touched_sources.add(source_key)
                if not refs:
                    warnings.append(f"{entity_type} #{entity_id} change has no retrieved evidence reference; approval will be recorded as the evidence source.")
                if operation == "resolve" or "status" in changed or "person_id" in changed:
                    op_risk = _max_risk(op_risk, "medium")
                normalized_ops.append({
                    "sequence": index, "operation": operation, "operation_key": None, "entity_type": entity_type,
                    "entity_id": entity_id, "entity_operation_key": None, "target_entity_type": None, "target_entity_id": None,
                    "target_operation_key": None, "relation_type": None, "before": old, "after": after, "changes": changed,
                    "reason": reason, "source_refs": refs, "risk_level": op_risk,
                    "expected_hash": _hash(snapshot),
                })
                plan_risk = _max_risk(plan_risk, op_risk)
                continue

            target_type = _normalize_entity_type(raw_op.get("target_entity_type") or entity_type, "target_entity_type")
            target_id_raw = raw_op.get("target_entity_id")

            if operation == "merge":
                if target_type != entity_type:
                    raise ChangePlanValidationError("merge requires records of the same entity type; use reclassify for cross-type correction")
                target_id = _integer(target_id_raw, "target_entity_id")
                if target_id == entity_id:
                    raise ChangePlanValidationError("a record cannot be merged into itself")
                target = _entity_scope(c, target_type, target_id, selected)
                merge_changes = raw_op.get("changes") or {}
                if not isinstance(merge_changes, dict) or merge_changes:
                    raise ChangePlanValidationError("merge changes must be an empty object; the domain layer computes the survivor")
                snapshot = {"source": old, "target": target}
                touched_sources.add(source_key)
                op_risk = _max_risk(op_risk, "high" if old.get("person_id") != target.get("person_id") else "medium")
                normalized_ops.append({
                    "sequence": index, "operation": operation, "operation_key": operation_key, "entity_type": entity_type,
                    "entity_id": entity_id, "entity_operation_key": None, "target_entity_type": target_type, "target_entity_id": target_id,
                    "target_operation_key": None, "relation_type": None, "before": snapshot, "after": {"survivor": target_id}, "changes": {},
                    "reason": reason, "source_refs": refs, "risk_level": op_risk,
                    "expected_hash": _hash(snapshot),
                })
                if operation_key:
                    produced_keys[operation_key] = (target_type, index)
                plan_risk = _max_risk(plan_risk, op_risk)
                continue

            if operation == "reclassify":
                if target_type == entity_type and target_id_raw in (None, ""):
                    raise ChangePlanValidationError("reclassify requires a different target type or an existing target record")
                target = None
                target_id = None
                target_changes: dict = {}
                if target_id_raw not in (None, ""):
                    target_id = _integer(target_id_raw, "target_entity_id")
                    target = _entity_scope(c, target_type, target_id, selected)
                    if raw_op.get("changes") not in (None, {}, ""):
                        raise ChangePlanValidationError("when reclassifying into an existing target, changes must be empty; update it separately if needed")
                else:
                    # Reclassification is anchored to the source record.  In a
                    # multi-person AI session the model should not have to repeat
                    # person_id merely to correct representation; inherit it
                    # before required-field validation.
                    raw_target_changes = dict(raw_op.get("changes") or {})
                    if "person_id" not in raw_target_changes and old.get("person_id"):
                        raw_target_changes["person_id"] = old["person_id"]
                    target_changes, provenance = _normalize_create_changes(c, target_type, raw_target_changes, selected, refs)
                    if provenance:
                        target_changes["_provenance"] = provenance
                snapshot = {"source": old, "target": target}
                touched_sources.add(source_key)
                op_risk = _max_risk(op_risk, "high")
                normalized_ops.append({
                    "sequence": index, "operation": operation, "operation_key": operation_key, "entity_type": entity_type,
                    "entity_id": entity_id, "entity_operation_key": None, "target_entity_type": target_type, "target_entity_id": target_id,
                    "target_operation_key": None, "relation_type": "represented_by", "before": snapshot,
                    "after": {"target": target or target_changes}, "changes": target_changes,
                    "reason": reason, "source_refs": refs, "risk_level": op_risk,
                    "expected_hash": _hash(snapshot),
                })
                if operation_key:
                    produced_keys[operation_key] = (target_type, index)
                plan_risk = _max_risk(plan_risk, op_risk)
                continue

            # link/unlink are handled before source-record mutation validation.
            raise ChangePlanValidationError(f"unsupported operation flow: {operation}")

            # legacy unreachable relationship block retained below only for old
            # source readability; execution never reaches it.
            # link / unlink
            target_id = _integer(target_id_raw, "target_entity_id")
            target = _entity_scope(c, target_type, target_id, selected)
            relation_type = (_text(raw_op.get("relation_type"), "relation_type", max_length=60, required=True) or "").lower()
            if relation_type not in RELATION_TYPES:
                raise ChangePlanValidationError(f"unsupported relation_type: {relation_type}")
            if raw_op.get("changes") not in (None, {}, ""):
                raise ChangePlanValidationError("link/unlink changes must be empty")
            relation_key = (operation, entity_type, entity_id, relation_type, target_type, target_id)
            if relation_key in seen_relations:
                raise ChangePlanValidationError("duplicate relationship operation")
            seen_relations.add(relation_key)
            snapshot = _relation_snapshot(c, entity_type, entity_id, relation_type, target_type, target_id)
            desired_present = operation == "link"
            if snapshot["present"] == desired_present:
                raise ChangePlanValidationError("the requested relationship state already exists")
            normalized_ops.append({
                "sequence": index, "operation": operation, "entity_type": entity_type,
                "entity_id": entity_id, "target_entity_type": target_type, "target_entity_id": target_id,
                "relation_type": relation_type, "before": snapshot,
                "after": {**snapshot, "present": desired_present}, "changes": {},
                "reason": reason, "source_refs": refs, "risk_level": op_risk,
                "expected_hash": _hash(snapshot),
            })
            plan_risk = _max_risk(plan_risk, op_risk)
        except ChangePlanValidationError as exc:
            raise _operation_error(index, str(exc)) from exc

    if response_type == "change_plan" and not normalized_ops:
        response_type = "no_changes"
        warnings.append("The assistant could not produce a safe, specific domain operation from the request.")
    status = "proposed" if response_type == "change_plan" else ("needs_clarification" if response_type == "clarification" else "no_changes")
    return {
        "response_type": response_type, "summary": summary, "clarification": clarification,
        "risk_level": plan_risk, "warnings": warnings, "status": status, "operations": normalized_ops,
    }


def _plan_from_row(c: sqlite3.Connection, row: sqlite3.Row | dict | None, *, include_operations: bool = True) -> dict | None:
    plan = _dict_row(row)
    if not plan:
        return None
    plan["person_ids"] = [int(v) for v in (_parse_json(plan.pop("person_ids_json", "[]"), []) or [])]
    plan["warnings"] = _parse_json(plan.pop("warnings_json", "[]"), []) or []
    if include_operations:
        ops = []
        for raw in c.execute("SELECT * FROM ai_change_operations WHERE plan_id=? ORDER BY sequence,id", (plan["id"],)).fetchall():
            op = _dict_row(raw)
            op["before"] = _parse_json(op.pop("before_json", "{}"), {})
            op["after"] = _parse_json(op.pop("after_json", "{}"), {})
            op["changes"] = _parse_json(op.pop("changes_json", "{}"), {})
            op["source_refs"] = _parse_json(op.pop("source_refs_json", "[]"), [])
            # v5 stores relation_type explicitly.  The fallback keeps any
            # already-created semantic plan readable if it was persisted during
            # an interrupted early-v5 preview before the column existed.
            if not op.get("relation_type"):
                op["relation_type"] = (op.get("before") or {}).get("relation_type") or (op.get("after") or {}).get("relation_type")
            ops.append(op)
        plan["operations"] = ops
    return plan


def create_change_plan(
    c: sqlite3.Connection,
    *,
    session_id: int | None,
    request: str,
    person_ids: list[int],
    model_plan: dict,
    available_refs: list[str],
    model: str | None = None,
) -> dict:
    """Validate and persist a proposal; canonical records remain untouched."""
    normalized = normalize_model_plan(c, model_plan, person_ids, available_refs)
    c.execute("BEGIN IMMEDIATE")
    try:
        cur = c.execute(
            """INSERT INTO ai_change_plans
               (session_id,request,person_ids_json,response_type,summary,clarification,risk_level,status,model,warnings_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                session_id, request, _json([int(v) for v in person_ids]), normalized["response_type"],
                normalized["summary"], normalized["clarification"], normalized["risk_level"],
                normalized["status"], model, _json(normalized["warnings"]),
            ),
        )
        plan_id = int(cur.lastrowid)
        for op in normalized["operations"]:
            c.execute(
                """INSERT INTO ai_change_operations
                   (plan_id,sequence,operation,operation_key,entity_type,entity_id,entity_operation_key,target_entity_id,target_entity_type,target_operation_key,relation_type,before_json,
                    after_json,changes_json,reason,source_refs_json,risk_level,status,expected_hash)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    plan_id, op["sequence"], op["operation"], op.get("operation_key"), op["entity_type"], op["entity_id"], op.get("entity_operation_key"),
                    op["target_entity_id"], op.get("target_entity_type"), op.get("target_operation_key"), op.get("relation_type"), _json(op["before"]), _json(op["after"]),
                    _json(op["changes"]), op["reason"], _json(op["source_refs"]), op["risk_level"], "proposed",
                    op["expected_hash"],
                ),
            )
        c.commit()
    except Exception:
        c.rollback()
        raise
    return _plan_from_row(c, c.execute("SELECT * FROM ai_change_plans WHERE id=?", (plan_id,)).fetchone()) or {}


def get_change_plan(c: sqlite3.Connection, plan_id: int) -> dict | None:
    return _plan_from_row(c, c.execute("SELECT * FROM ai_change_plans WHERE id=?", (plan_id,)).fetchone())


def _current_merge_snapshot(c: sqlite3.Connection, entity_type: str, source_id: int, target_id: int) -> dict:
    table = ENTITY_TABLES[entity_type]
    source = _dict_row(c.execute(f"SELECT * FROM {table} WHERE id=?", (source_id,)).fetchone())
    target = _dict_row(c.execute(f"SELECT * FROM {table} WHERE id=?", (target_id,)).fetchone())
    return {"source": source, "target": target}


def _current_snapshot(c: sqlite3.Connection, op: dict) -> dict:
    operation = op["operation"]
    if operation == "assert_correction":
        changes = op.get("changes") or op.get("after") or {}
        return _correction_snapshot(c, int(changes.get("person_id") or 0), str(changes.get("concept") or ""))
    if operation == "create":
        conflict = _create_conflict_snapshot(c, op)
        return conflict or {
            "absent": True, "entity_type": op["entity_type"],
            "person_id": (op.get("after") or {}).get("person_id"),
            "label": (op.get("after") or {}).get("name") or (op.get("after") or {}).get("title")
                     or (op.get("after") or {}).get("visit_date") or (op.get("after") or {}).get("event_date"),
            "source_document_id": ((op.get("after") or {}).get("_provenance") or {}).get("source_document_id"),
        }
    if operation == "merge":
        return _current_merge_snapshot(c, op["entity_type"], int(op["entity_id"]), int(op["target_entity_id"]))
    if operation == "reclassify":
        source_table = ENTITY_TABLES[op["entity_type"]]
        source = _dict_row(c.execute(f"SELECT * FROM {source_table} WHERE id=?", (op["entity_id"],)).fetchone())
        target = None
        if op.get("target_entity_id"):
            target_table = ENTITY_TABLES[op["target_entity_type"]]
            target = _dict_row(c.execute(f"SELECT * FROM {target_table} WHERE id=?", (op["target_entity_id"],)).fetchone())
        return {"source": source, "target": target}
    if operation in {"void", "restore"}:
        state = get_record_state(c, op["entity_type"], int(op["entity_id"]))
        return {
            "entity_type": op["entity_type"], "entity_id": int(op["entity_id"]),
            "voided": bool(state and state.get("state") == "voided"),
        }
    if operation in {"link", "unlink"}:
        if op.get("entity_operation_key") or op.get("target_operation_key"):
            return op.get("before") or {}
        return _relation_snapshot(
            c, op["entity_type"], int(op["entity_id"]), op["relation_type"],
            op["target_entity_type"], int(op["target_entity_id"]),
        )
    table = ENTITY_TABLES[op["entity_type"]]
    current = _dict_row(c.execute(f"SELECT * FROM {table} WHERE id=?", (op["entity_id"],)).fetchone())
    return _field_snapshot(op["entity_type"], int(op["entity_id"]), current, (op.get("changes") or {}).keys())


def _record_create_provenance(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    record: dict,
    source_refs: list[str],
    plan_id: int,
) -> None:
    """Connect AI-created rows to document provenance when one exists."""
    source_document_id = record.get("source_document_id") or record.get("order_source_document_id") or record.get("result_source_document_id")
    if not source_document_id:
        return
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='extraction_proposals'").fetchone():
        return
    payload = {field: record.get(field) for field in ALLOWED_FIELDS.get(entity_type, set()) if field in record}
    c.execute(
        """INSERT INTO extraction_proposals
           (document_id,person_id,fact_type,payload_json,source_text_source_id,status,origin,
            reliability_state,reliability_score,auto_decision_reason,canonical_entity_type,
            canonical_entity_id,decided_at)
           VALUES(?,?,?,?,?,'accepted','ai_change_plan','green',1.0,?,?,?,CURRENT_TIMESTAMP)""",
        (
            int(source_document_id), record.get("person_id"), entity_type, _json(payload), record.get("source_text_source_id"),
            f"Created from accepted AI change plan #{plan_id}; evidence: {', '.join(source_refs) or 'user approval'}",
            entity_type, entity_id,
        ),
    )


def _update_operation_after(c: sqlite3.Connection, op: dict, *, entity_type: str | None = None, entity_id: int | None = None,
                            target_entity_type: str | None = None, target_entity_id: int | None = None, after: Any = None) -> None:
    if entity_type is not None:
        op["entity_type"] = entity_type
    if entity_id is not None:
        op["entity_id"] = entity_id
    if target_entity_type is not None:
        op["target_entity_type"] = target_entity_type
    if target_entity_id is not None:
        op["target_entity_id"] = target_entity_id
    if after is not None:
        op["after"] = after
    c.execute(
        """UPDATE ai_change_operations SET entity_type=?,entity_id=?,target_entity_type=?,target_entity_id=?,after_json=? WHERE id=?""",
        (op["entity_type"], op["entity_id"], op.get("target_entity_type"), op.get("target_entity_id"), _json(op.get("after") or {}), op["id"]),
    )


def _apply_assert_correction(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    values = dict(op.get("changes") or {})
    person_id = int(values["person_id"])
    concept = re.sub(r"\s+", " ", str(values["concept"])).strip()
    concept_key = concept.casefold()
    # A newer approved correction supersedes an older active correction for the
    # same concept; history is retained instead of deleted.
    c.execute(
        """UPDATE clinical_corrections SET status='superseded',updated_at=CURRENT_TIMESTAMP
             WHERE person_id=? AND lower(trim(concept))=? AND status='active'""",
        (person_id, concept_key),
    )
    source_message_id = None
    for ref in op.get("source_refs") or []:
        m = re.fullmatch(r"AI-MSG-(\d+)", str(ref), flags=re.I)
        if m:
            source_message_id = int(m.group(1))
            break
    cur = c.execute(
        """INSERT INTO clinical_corrections
           (person_id,concept,original_claim,corrected_assertion,polarity,entity_type,entity_id,source_refs_json,
            source_message_id,change_plan_id,reason,verification,status)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,'user_asserted','active')""",
        (
            person_id, concept, values.get("original_claim"), values["corrected_assertion"], values.get("polarity") or "corrected",
            values.get("related_entity_type"), values.get("related_entity_id"), _json(op.get("source_refs") or []),
            source_message_id, plan_id, op.get("reason") or "User-approved clinical correction",
        ),
    )
    correction_id = int(cur.lastrowid)
    record = _dict_row(c.execute("SELECT * FROM clinical_corrections WHERE id=?", (correction_id,)).fetchone()) or {}
    _update_operation_after(c, op, entity_type="correction", entity_id=correction_id, after=record)
    return record


def _apply_create(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    provenance = dict((op.get("after") or {}).get("_provenance") or {})
    provenance["verification"] = "user_asserted"
    result = create_entity(
        c, op["entity_type"], op["changes"], provenance=provenance, actor="ai_change_plan",
        reason=f"AI change plan #{plan_id}: {op['reason']}",
    )
    actual_type = result["entity_type"]
    entity_id = int(result["entity_id"])
    record = result.get("record") or {}
    _update_operation_after(c, op, entity_type=actual_type, entity_id=entity_id, after=record)
    _record_create_provenance(c, actual_type, entity_id, record, op.get("source_refs") or [], plan_id)
    record_change_evidence(
        c, actual_type, entity_id, [k for k in op["changes"] if k != "person_id"], op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return record


def _apply_update(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    before_table = ENTITY_TABLES[op["entity_type"]]
    before = _dict_row(c.execute(f"SELECT * FROM {before_table} WHERE id=?", (op["entity_id"],)).fetchone()) or {}
    result = update_entity(
        c, op["entity_type"], int(op["entity_id"]), op["changes"], actor="ai_change_plan",
        reason=f"AI change plan #{plan_id}: {op['reason']}", source_refs=op.get("source_refs"),
    )
    if "person_id" in op["changes"] and op["changes"].get("person_id") != before.get("person_id"):
        c.execute(
            """UPDATE extraction_proposals SET person_id=?
                 WHERE canonical_entity_type=? AND canonical_entity_id=?""",
            (op["changes"]["person_id"], op["entity_type"], op["entity_id"]),
        )
    _update_operation_after(c, op, after=result)
    record_change_evidence(
        c, op["entity_type"], int(op["entity_id"]), list(op["changes"]), op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return result


def _apply_resolve(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    changes = dict(op["changes"])
    status = changes.pop("status")
    outcome = changes.pop("outcome_reason", None)
    evidence = changes.pop("completion_evidence", None)
    result = resolve_entity(
        c, op["entity_type"], int(op["entity_id"]), status=status,
        outcome_reason=outcome, completion_evidence=evidence, extra_changes=changes,
        actor="ai_change_plan", reason=f"AI change plan #{plan_id}: {op['reason']}",
        source_refs=op.get("source_refs"),
    )
    _update_operation_after(c, op, after=result)
    record_change_evidence(
        c, op["entity_type"], int(op["entity_id"]), list(op["changes"]), op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return result


def _apply_reclassify(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    target_values = dict(op.get("changes") or {})
    target_values.pop("_provenance", None)
    result = reclassify_entity(
        c, op["entity_type"], int(op["entity_id"]), op["target_entity_type"],
        target_values=target_values or None, target_id=op.get("target_entity_id"), actor="ai_change_plan",
        reason=f"AI change plan #{plan_id}: {op['reason']}", source_refs=op.get("source_refs"),
    )
    target_id = int(result["target_entity_id"])
    _update_operation_after(c, op, target_entity_id=target_id, after=result)
    record_change_evidence(
        c, op["target_entity_type"], target_id,
        [k for k in target_values if k != "person_id"] or ["representation"], op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return result


def _apply_merge(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    result = merge_entities(
        c, op["entity_type"], int(op["entity_id"]), int(op["target_entity_id"]),
        actor="ai_change_plan", reason=f"AI change plan #{plan_id}: {op['reason']}",
    )
    _update_operation_after(c, op, after=result)
    record_change_evidence(
        c, op["entity_type"], int(op["target_entity_id"]), ["merge"], op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return result


def _apply_void(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    result = void_entity(
        c, op["entity_type"], int(op["entity_id"]), actor="ai_change_plan",
        reason=f"AI change plan #{plan_id}: {op['reason']}", change_plan_id=plan_id,
    )
    _update_operation_after(c, op, after=result)
    record_change_evidence(
        c, op["entity_type"], int(op["entity_id"]), ["record_state:voided"], op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return result


def _apply_restore(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    result = restore_entity(
        c, op["entity_type"], int(op["entity_id"]), actor="ai_change_plan",
        reason=f"AI change plan #{plan_id}: {op['reason']}",
    )
    _update_operation_after(c, op, after=result)
    record_change_evidence(
        c, op["entity_type"], int(op["entity_id"]), ["record_state:restored"], op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return result


def _resolve_runtime_relation(c: sqlite3.Connection, op: dict, runtime_outputs: dict[str, tuple[str, int]]) -> None:
    source_key = op.get("entity_operation_key")
    target_key = op.get("target_operation_key")
    if source_key:
        if source_key not in runtime_outputs:
            raise ChangePlanValidationError(f"Relationship depends on unapplied operation_key: {source_key}")
        source_type, source_id = runtime_outputs[source_key]
        op["entity_type"], op["entity_id"] = source_type, int(source_id)
    if target_key:
        if target_key not in runtime_outputs:
            raise ChangePlanValidationError(f"Relationship depends on unapplied operation_key: {target_key}")
        target_type, target_id = runtime_outputs[target_key]
        op["target_entity_type"], op["target_entity_id"] = target_type, int(target_id)
    if source_key or target_key:
        c.execute(
            """UPDATE ai_change_operations
                  SET entity_type=?,entity_id=?,target_entity_type=?,target_entity_id=? WHERE id=?""",
            (op["entity_type"], op["entity_id"], op["target_entity_type"], op["target_entity_id"], op["id"]),
        )


def _apply_relation(c: sqlite3.Connection, op: dict, plan_id: int) -> dict:
    result = link_entities(
        c, op["entity_type"], int(op["entity_id"]), op["relation_type"], op["target_entity_type"],
        int(op["target_entity_id"]), actor="ai_change_plan", reason=f"AI change plan #{plan_id}: {op['reason']}",
        unlink=op["operation"] == "unlink",
    )
    _update_operation_after(c, op, after=result)
    record_change_evidence(
        c, op["entity_type"], int(op["entity_id"]), [f"relation:{op['relation_type']}"], op.get("source_refs"),
        plan_id=plan_id, assertion_text=op["reason"],
    )
    return result


def _operation_person_ids(op: dict) -> set[int]:
    ids: set[int] = set()
    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if value.get("person_id") not in (None, ""):
                try: ids.add(int(value["person_id"]))
                except (TypeError, ValueError): pass
            for nested in value.values(): walk(nested)
        elif isinstance(value, list):
            for nested in value: walk(nested)
    walk(op.get("before")); walk(op.get("after")); walk(op.get("changes"))
    return ids


def apply_change_plan(c: sqlite3.Connection, plan_id: int, operation_ids: list[int] | None = None) -> dict:
    """Apply selected semantic operations atomically, then derive consequences."""
    plan = get_change_plan(c, plan_id)
    if not plan:
        raise ChangePlanValidationError("Change plan not found")
    if plan["status"] != "proposed":
        raise ChangePlanValidationError(f"Change plan is already {plan['status']}")
    operations = [op for op in plan.get("operations", []) if op.get("status") == "proposed"]
    if operation_ids is None:
        selected = operations
    else:
        selected_ids = {_integer(v, "operation ID") for v in operation_ids}
        available_ids = {int(op["id"]) for op in operations}
        unknown = sorted(selected_ids - available_ids)
        if unknown:
            raise ChangePlanValidationError(f"Operation(s) are not available for acceptance: {', '.join(map(str, unknown))}")
        selected = [op for op in operations if int(op["id"]) in selected_ids]
    if not selected:
        raise ChangePlanValidationError("Select at least one proposed operation")

    selected_output_keys = {op.get("operation_key") for op in selected if op.get("operation_key")}
    for op in selected:
        for dep in (op.get("entity_operation_key"), op.get("target_operation_key")):
            if dep and dep not in selected_output_keys:
                raise ChangePlanValidationError(
                    f"Operation #{op['id']} depends on plan operation '{dep}'. Approve the coherent plan together."
                )

    try:
        c.execute("BEGIN IMMEDIATE")
        # All preconditions are evaluated before the first mutation.  Update and
        # resolve use field-level snapshots, while reclassify/merge stay strict.
        for op in selected:
            current = _current_snapshot(c, op)
            if _hash(current) != op["expected_hash"]:
                c.rollback()
                c.execute("UPDATE ai_change_plans SET status='stale',updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
                c.commit()
                return {
                    "ok": False, "status": "stale", "plan_id": plan_id, "stale_operation_id": op["id"],
                    "error": "Relevant record state changed after this proposal. I did not apply anything; generate a fresh plan.",
                }

        affected_people: set[int] = set(int(v) for v in plan.get("person_ids") or [])
        runtime_outputs: dict[str, tuple[str, int]] = {}
        for op in selected:
            if op["operation"] == "assert_correction":
                _apply_assert_correction(c, op, plan_id)
            elif op["operation"] == "create":
                _apply_create(c, op, plan_id)
            elif op["operation"] == "update":
                _apply_update(c, op, plan_id)
            elif op["operation"] == "resolve":
                _apply_resolve(c, op, plan_id)
            elif op["operation"] == "reclassify":
                _apply_reclassify(c, op, plan_id)
            elif op["operation"] == "merge":
                _apply_merge(c, op, plan_id)
            elif op["operation"] == "void":
                _apply_void(c, op, plan_id)
            elif op["operation"] == "restore":
                _apply_restore(c, op, plan_id)
            elif op["operation"] in {"link", "unlink"}:
                _resolve_runtime_relation(c, op, runtime_outputs)
                _apply_relation(c, op, plan_id)

            if op.get("operation_key"):
                if op["operation"] == "reclassify":
                    runtime_outputs[op["operation_key"]] = (op["target_entity_type"], int(op["target_entity_id"]))
                elif op["operation"] == "merge":
                    runtime_outputs[op["operation_key"]] = (op["target_entity_type"] or op["entity_type"], int(op["target_entity_id"]))
                else:  # create
                    runtime_outputs[op["operation_key"]] = (op["entity_type"], int(op["entity_id"]))
            affected_people |= _operation_person_ids(op)
            c.execute("UPDATE ai_change_operations SET status='applied',applied_at=CURRENT_TIMESTAMP WHERE id=?", (op["id"],))

        # User approval covers clinical assertions.  These deterministic
        # downstream consequences do not require extra approval cards.
        reconciliation: dict[str, dict] = {}
        for person_id in sorted(affected_people):
            if _person_exists(c, person_id):
                reconciliation[str(person_id)] = reconcile_person_state(c, person_id, actor="ai_change_plan_reconcile")

        selected_ids = {int(op["id"]) for op in selected}
        skipped = [op for op in operations if int(op["id"]) not in selected_ids]
        for op in skipped:
            c.execute("UPDATE ai_change_operations SET status='skipped' WHERE id=?", (op["id"],))
        final_status = "applied" if not skipped else "partially_applied"
        c.execute(
            """UPDATE ai_change_plans SET status=?,applied_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (final_status, plan_id),
        )
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {
        "ok": True, "status": final_status, "plan_id": plan_id,
        "applied_operation_ids": [op["id"] for op in selected], "reconciliation": reconciliation,
    }


def reject_change_plan(c: sqlite3.Connection, plan_id: int) -> dict:
    plan = get_change_plan(c, plan_id)
    if not plan:
        raise ChangePlanValidationError("Change plan not found")
    if plan["status"] not in {"proposed", "needs_clarification", "no_changes"}:
        raise ChangePlanValidationError(f"Change plan is already {plan['status']}")
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("UPDATE ai_change_plans SET status='rejected',updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
        c.execute("UPDATE ai_change_operations SET status='rejected' WHERE plan_id=? AND status='proposed'", (plan_id,))
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {"ok": True, "status": "rejected", "plan_id": plan_id}
