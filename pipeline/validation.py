from __future__ import annotations

import json
import re
from datetime import datetime

from lifecycle import ACTION_STATUSES, CONDITION_STATUSES, MEDICATION_STATUSES, TEST_STATUSES


EXTRACTION_FACT_TYPES = frozenset({
    "condition", "medication", "test", "visit", "timeline", "action", "conflict",
    "diagnosis_assertion", "diagnosis_resolution",
    "medication_start", "medication_change", "medication_stop",
    "investigation_order", "investigation_result", "investigation_update",
    "followup_instruction", "procedure", "general_advice", "conditional_advice",
})

SEMANTIC_FACT_BASE = {
    "diagnosis_assertion": "condition", "diagnosis_resolution": "condition",
    "medication_start": "medication", "medication_change": "medication", "medication_stop": "medication",
    "investigation_order": "test", "investigation_result": "test", "investigation_update": "test",
    "followup_instruction": "action", "procedure": "timeline",
    "general_advice": "advice", "conditional_advice": "advice",
}
EXTRACTION_FACT_KEYS = frozenset({
    "type", "patient_name", "date", "name", "value", "unit", "status", "schedule",
    "duration", "doctor", "facility", "reason", "plan", "details", "event_type",
    "action_type", "source_quote", "confidence", "field", "primary_reading",
    "secondary_reading",
})
EXTRACTION_STRING_LIMITS = {
    "patient_name": 200,
    "name": 300,
    "unit": 80,
    "status": 50,
    "schedule": 200,
    "duration": 200,
    "doctor": 200,
    "facility": 240,
    "reason": 500,
    "plan": 600,
    "details": 600,
    "event_type": 100,
    "action_type": 40,
    "source_quote": 1200,
    "field": 200,
    "primary_reading": 400,
    "secondary_reading": 400,
}
ACTION_TYPES = frozenset({"task", "test", "appointment", "followup", "medication", "document", "other"})


def _valid_iso_date(value) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def validate_extracted_fact(fact) -> tuple[bool, str]:
    """Validate one model fact without starting providers or opening a vault."""
    if not isinstance(fact, dict):
        return False, "fact is not an object"
    unknown = sorted(set(fact) - EXTRACTION_FACT_KEYS)
    if unknown:
        return False, f"unknown fields: {', '.join(unknown[:4])}"

    fact_type = fact.get("type")
    if not isinstance(fact_type, str) or fact_type not in EXTRACTION_FACT_TYPES:
        return False, "type is not an allowed extraction fact type"
    base_type = SEMANTIC_FACT_BASE.get(fact_type, fact_type)

    for field, limit in EXTRACTION_STRING_LIMITS.items():
        value = fact.get(field)
        if value is None:
            continue
        if not isinstance(value, str):
            return False, f"{field} must be a string"
        if len(value) > limit:
            return False, f"{field} exceeds the {limit}-character limit"

    patient_name = fact.get("patient_name")
    if patient_name is not None and not str(patient_name).strip():
        return False, "patient_name must be null or non-empty"

    value = fact.get("value")
    if value is not None:
        if isinstance(value, bool) or not isinstance(value, (str, int, float, list, dict)):
            return False, "value has an unsupported type"
        try:
            if len(json.dumps(value, ensure_ascii=False, allow_nan=False)) > 1000:
                return False, "value exceeds the 1000-character limit"
        except (TypeError, ValueError):
            return False, "value is not JSON serializable"

    date = fact.get("date")
    if date not in (None, "") and not _valid_iso_date(date):
        return False, "date must be a valid YYYY-MM-DD value"

    confidence = fact.get("confidence")
    if confidence is not None:
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            return False, "confidence must be numeric"
        if not 0 <= float(confidence) <= 1:
            return False, "confidence must be between 0 and 1"

    status = fact.get("status")
    if status not in (None, ""):
        status = str(status)
        allowed_statuses = {
            "condition": CONDITION_STATUSES,
            "medication": MEDICATION_STATUSES,
            "test": TEST_STATUSES,
            "action": frozenset({"low", "normal", "high"}) | ACTION_STATUSES,
        }.get(base_type, frozenset())
        if base_type != "advice" and status not in allowed_statuses:
            return False, f"status is invalid for {fact_type}"

    action_type = fact.get("action_type")
    if action_type not in (None, ""):
        if base_type != "action" or action_type not in ACTION_TYPES:
            return False, "action_type is invalid"

    if fact.get("event_type") not in (None, "") and base_type != "timeline":
        return False, "event_type is only valid for timeline facts"
    if any(fact.get(field) not in (None, "") for field in ("field", "primary_reading", "secondary_reading")) and base_type != "conflict":
        return False, "conflict fields are only valid for conflict facts"

    required = {
        "condition": ("name",),
        "medication": ("name",),
        "test": ("name",),
        "visit": ("date",),
        "timeline": ("date", "name"),
        "action": ("name",),
    }.get(base_type, ())
    for field in required:
        if not str(fact.get(field) or "").strip():
            return False, f"required field missing: {field}"
    if base_type == "conflict" and not str(fact.get("name") or fact.get("field") or "").strip():
        return False, "required field missing: name or field"
    return True, ""


def validate_extraction_response(data) -> tuple[dict | None, list[str]]:
    """Validate and filter a structured model response fail-closed."""
    if not isinstance(data, dict):
        return None, ["response is not an object"]
    unknown = sorted(set(data) - {"summary", "facts"})
    if unknown:
        return None, [f"unknown response fields: {', '.join(unknown[:4])}"]
    if "facts" not in data or not isinstance(data.get("facts"), list):
        return None, ["response facts must be an array"]
    summary = data.get("summary", "")
    if not isinstance(summary, str) or len(summary) > 220:
        return None, ["summary must be a string of at most 220 characters"]

    valid_facts: list[dict] = []
    errors: list[str] = []
    for index, fact in enumerate(data["facts"]):
        valid, reason = validate_extracted_fact(fact)
        if valid:
            valid_facts.append(fact)
        else:
            errors.append(f"fact {index + 1}: {reason}")
    return {"summary": summary, "facts": valid_facts}, errors
