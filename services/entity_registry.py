from __future__ import annotations

"""Single machine-readable definition of Family Health Hub canonical entities.

Every layer that needs to know a record's table, field vocabulary, lifecycle,
retrieval representation or aliases should derive it from this registry instead
of carrying a private copy.  This keeps extraction, AI planning, manual editing
and domain mutation aligned as the schema evolves.
"""

from dataclasses import dataclass
from typing import Mapping

from lifecycle import ACTION, CONDITION, MEDICATION, TEST, DomainLifecycle


@dataclass(frozen=True)
class EntitySpec:
    key: str
    table: str
    ref_prefix: str
    identity_field: str | None
    date_field: str
    required_fields: tuple[str, ...]
    editable_fields: frozenset[str]
    read_fields: tuple[str, ...]
    aliases: Mapping[str, str]
    lifecycle: DomainLifecycle | None = None
    system_fields: frozenset[str] = frozenset()


_COMMON_SYSTEM = frozenset({
    "id", "created_at", "verification", "source_document_id", "source_text_source_id",
})

ENTITY_SPECS: dict[str, EntitySpec] = {
    "condition": EntitySpec(
        key="condition", table="conditions", ref_prefix="COND", identity_field="name", date_field="onset_date",
        required_fields=("person_id", "name"),
        editable_fields=frozenset({"person_id", "name", "status", "onset_date", "notes"}),
        read_fields=("name", "status", "onset_date", "notes", "verification", "source_document_id", "source_text_source_id"),
        aliases={"condition_name": "name", "diagnosis": "name", "condition_status": "status"},
        lifecycle=CONDITION,
        system_fields=_COMMON_SYSTEM,
    ),
    "medication": EntitySpec(
        key="medication", table="medications", ref_prefix="MED", identity_field="name", date_field="start_date",
        required_fields=("person_id", "name"),
        editable_fields=frozenset({
            "person_id", "name", "strength", "schedule", "duration", "status", "start_date", "end_date",
            "reason", "prescriber", "notes",
        }),
        read_fields=(
            "name", "strength", "schedule", "duration", "status", "start_date", "end_date", "reason",
            "prescriber", "notes", "verification", "source_document_id", "source_text_source_id",
        ),
        aliases={
            "medication_name": "name", "medicine_name": "name", "drug_name": "name",
            "medication_status": "status", "dose": "strength", "frequency": "schedule",
        },
        lifecycle=MEDICATION,
        system_fields=_COMMON_SYSTEM,
    ),
    "test": EntitySpec(
        key="test", table="tests", ref_prefix="TEST", identity_field="name", date_field="test_date",
        required_fields=("person_id", "name"),
        editable_fields=frozenset({
            "person_id", "name", "test_date", "result_value", "unit", "result_text", "status", "ordered_date",
            "scheduled_date", "sample_collected_date", "completed_date", "cancelled_date",
        }),
        read_fields=(
            "name", "status", "test_date", "ordered_date", "scheduled_date", "sample_collected_date",
            "completed_date", "cancelled_date", "result_value", "unit", "result_text", "verification",
            "source_document_id", "source_text_source_id", "order_source_document_id", "result_source_document_id",
        ),
        aliases={
            "test_name": "name", "investigation_name": "name", "lab_name": "name",
            "test_status": "status", "test_result": "result_text", "test_result_text": "result_text",
            "test_result_value": "result_value", "result": "result_text", "date": "test_date",
        },
        lifecycle=TEST,
        system_fields=_COMMON_SYSTEM | frozenset({"order_source_document_id", "result_source_document_id"}),
    ),
    "visit": EntitySpec(
        key="visit", table="visits", ref_prefix="VISIT", identity_field=None, date_field="visit_date",
        required_fields=("person_id", "visit_date"),
        editable_fields=frozenset({
            "person_id", "visit_date", "doctor", "specialty", "facility", "reason", "findings", "plan",
        }),
        read_fields=(
            "visit_date", "doctor", "specialty", "facility", "reason", "findings", "plan", "episode_id",
            "verification", "source_document_id", "source_text_source_id",
        ),
        aliases={"visit_doctor": "doctor", "clinician": "doctor", "visit_reason": "reason", "date": "visit_date"},
        system_fields=_COMMON_SYSTEM | frozenset({"episode_id"}),
    ),
    "timeline": EntitySpec(
        key="timeline", table="timeline", ref_prefix="EVENT", identity_field="title", date_field="event_date",
        required_fields=("person_id", "event_date", "event_type", "title"),
        editable_fields=frozenset({"person_id", "event_date", "event_type", "title", "summary"}),
        read_fields=(
            "event_date", "event_type", "title", "summary", "episode_id", "verification", "source_document_id",
            "source_text_source_id",
        ),
        aliases={"event_title": "title", "event_summary": "summary", "date": "event_date"},
        system_fields=_COMMON_SYSTEM | frozenset({"episode_id"}),
    ),
    "action": EntitySpec(
        key="action", table="actions", ref_prefix="ACTION", identity_field="title", date_field="due_date",
        required_fields=("title",),
        editable_fields=frozenset({
            "person_id", "title", "due_date", "order_date", "status", "priority", "action_type", "reason",
            "due_time", "recurrence", "responsible_person", "notes", "outcome_reason", "completion_evidence",
        }),
        read_fields=(
            "title", "status", "due_date", "order_date", "priority", "action_type", "reason", "due_time",
            "recurrence", "responsible_person", "notes", "outcome_reason", "completion_evidence", "resolved_at",
            "completed_at", "linked_test_id", "intent_kind", "intent_key", "intent_confidence", "attention_state",
            "attention_reason", "last_reaffirmed_at", "satisfied_by_type", "satisfied_by_id", "match_confidence",
            "provenance", "auto_managed", "verification", "source_document_id",
        ),
        aliases={
            "action_title": "title", "task_title": "title", "action_status": "status", "task_status": "status",
            "outcome": "outcome_reason", "resolution_reason": "outcome_reason", "evidence": "completion_evidence",
            "schedule_date": "due_date", "scheduled_date": "due_date", "scheduled_for": "due_date",
            "followup_date": "due_date", "follow_up_date": "due_date", "planned_date": "due_date",
            "date": "due_date", "task_type": "action_type", "repeat_rule": "recurrence",
        },
        lifecycle=ACTION,
        system_fields=_COMMON_SYSTEM | frozenset({
            "episode_id", "provenance", "escalation_note", "resolved_at", "superseded_by_action_id", "linked_test_id",
            "intent_kind", "intent_key", "intent_confidence", "attention_state", "attention_reason",
            "last_reaffirmed_at", "satisfied_by_type", "satisfied_by_id", "match_confidence", "auto_managed",
            "completed_at",
        }),
    ),
}


# Semantic statements used by document extraction and AI orchestration.  These
# describe what happened clinically; canonical storage is derived here rather
# than independently guessed by each pipeline stage.
SEMANTIC_ENTITY_MAP = {
    "condition": "condition", "diagnosis": "condition", "problem": "condition",
    "diagnosis_assertion": "condition", "diagnosis_resolution": "condition",
    "medication": "medication", "medicine": "medication", "drug": "medication",
    "medication_start": "medication", "medication_change": "medication", "medication_stop": "medication",
    "test": "test", "lab": "test", "investigation": "test", "imaging": "test",
    "investigation_order": "test", "investigation_result": "test", "investigation_update": "test",
    "visit": "visit", "consultation": "visit", "encounter": "visit",
    "timeline": "timeline", "event": "timeline", "procedure": "timeline", "note": "timeline",
    "action": "action", "followup": "action", "follow_up": "action", "task": "action",
    "followup_instruction": "action",
    "general_advice": "advice", "conditional_advice": "advice",
    "conflict": "conflict", "disagreement": "conflict",
}


def canonical_entity_for_semantic(value: str) -> str | None:
    key = str(value or "").strip().lower().replace(" ", "_")
    return SEMANTIC_ENTITY_MAP.get(key)

ENTITY_TYPE_ALIASES = {
    "investigation": "test", "lab": "test", "laboratory_test": "test",
    "diagnosis": "condition", "problem": "condition",
    "medicine": "medication", "drug": "medication",
    "appointment": "visit", "consultation": "visit",
    "event": "timeline", "task": "action", "followup": "action",
}


def normalize_entity_type(entity_type: str) -> str:
    key = str(entity_type or "").strip().lower()
    return ENTITY_TYPE_ALIASES.get(key, key)


ENTITY_TABLES = {k: v.table for k, v in ENTITY_SPECS.items()}
REF_PREFIX_TO_ENTITY = {v.ref_prefix: k for k, v in ENTITY_SPECS.items()}

DATE_FIELDS = frozenset({
    "onset_date", "start_date", "end_date", "test_date", "ordered_date", "scheduled_date",
    "sample_collected_date", "completed_date", "cancelled_date", "visit_date", "event_date", "due_date",
    "order_date",
})

RELATION_TYPES = frozenset({
    "represented_by", "same_clinical_intent", "satisfies", "supersedes", "result_of", "followup_of",
    "alternative_to", "replaces", "related_to",
})


def get_entity_spec(entity_type: str) -> EntitySpec:
    entity_type = normalize_entity_type(entity_type)
    try:
        return ENTITY_SPECS[entity_type]
    except KeyError as exc:
        raise ValueError(f"Unsupported entity type: {entity_type}") from exc


def canonicalize_fields(entity_type: str, values: dict) -> dict:
    spec = get_entity_spec(entity_type)
    out: dict = {}
    for field, value in (values or {}).items():
        canonical = spec.aliases.get(field, field)
        if canonical in out:
            raise ValueError(f"multiple values were supplied for canonical field: {canonical}")
        out[canonical] = value
    return out


def mutation_schema_text() -> str:
    lines = []
    for key, spec in ENTITY_SPECS.items():
        fields = ", ".join(sorted(spec.editable_fields))
        states = ", ".join(spec.lifecycle.states) if spec.lifecycle else "n/a"
        aliases = ", ".join(f"{alias}->{field}" for alias, field in sorted(spec.aliases.items())) or "none"
        required = ", ".join(spec.required_fields)
        transitions = "n/a"
        if spec.lifecycle:
            transitions = "; ".join(
                f"{source}->{','.join(sorted(targets))}"
                for source, targets in spec.lifecycle.transitions.items()
            )
        lines.append(
            f"- {key}: editable fields=[{fields}]; required on create=[{required}]; valid statuses=[{states}]; "
            f"normal lifecycle transitions=[{transitions}]; accepted field aliases=[{aliases}]"
        )
    lines.append(
        "- schedule command: action-only create/reschedule; use changes.title/action_type/person_id and either "
        "an ISO due_date or timing='after 2 months'/'in 3 weeks'. The server resolves relative timing from "
        "today by default (or an explicit order/anchor date) and "
        "performs a compatible reopen-then-schedule transition for previously terminal actions."
    )
    lines.append(
        "- correction command: use update for factual field/status corrections; illegal lifecycle edges are "
        "accepted only on this explicit correction path, recorded as high-risk revisions, and never used by resolve. "
        "Historical/voided rows require restore before update. Existing records may be addressed by entity_ref/target_entity_ref "
        "such as TEST-12 in addition to numeric IDs."
    )
    return "\n".join(lines)
