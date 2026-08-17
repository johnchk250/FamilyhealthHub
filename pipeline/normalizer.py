"""Incremental pipeline modularization helpers.

The existing document_pipeline remains the public contract. New normalization
helpers live here and can be migrated stage-by-stage without a big-bang rewrite.
"""
from __future__ import annotations

from lifecycle import CONDITION, MEDICATION, TEST


def normalize_condition_status(value: str | None) -> str:
    raw = (value or "").strip().lower().replace(" ", "_")
    if not raw:
        return "active"
    try:
        return CONDITION.normalize(raw, allow_legacy=False)
    except ValueError:
        return "active"


def normalize_medication_status(value: str | None) -> str:
    if not value:
        return "needs_confirmation"
    try:
        return MEDICATION.normalize(value)
    except ValueError:
        return "needs_confirmation"


def normalize_test_status(value: str | None, *, has_result: bool) -> str:
    if value:
        try:
            return TEST.normalize(value)
        except ValueError:
            pass
    return "completed" if has_result else "ordered"


def resolve_patient_id(patient_name_hint: str | None, people: list[dict], primary_person_id: int | None) -> int | None:
    """Resolve an extracted patient name without unsafe multi-person fallback.

    A one-person document can safely fall back to its primary person. For a
    multi-person document, missing/unrecognised names return None so the fact is
    held for review instead of being silently attributed to the primary person.
    """
    def norm(value: str | None) -> str:
        import re
        import unicodedata
        text = unicodedata.normalize("NFKC", value or "").casefold()
        return re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE).strip()

    real_people = [p for p in people if p.get("id") is not None]
    if not patient_name_hint or not patient_name_hint.strip():
        return primary_person_id if len(real_people) <= 1 else None
    hint = norm(patient_name_hint)
    exact = [p for p in real_people if norm(p.get("name")) == hint]
    if len(exact) == 1:
        return exact[0]["id"]

    hint_tokens = set(hint.split())
    candidates: list[tuple[int, int]] = []
    for p in real_people:
        tokens = set(norm(p.get("name")).split())
        overlap = len(hint_tokens & tokens)
        if overlap:
            candidates.append((overlap, p["id"]))
    if candidates:
        best = max(x[0] for x in candidates)
        winners = [pid for score, pid in candidates if score == best]
        if len(winners) == 1:
            return winners[0]
    return primary_person_id if len(real_people) <= 1 else None
