from __future__ import annotations

"""Small, deterministic parser for user-facing relative schedule dates.

AI should describe relative timing; it should not be responsible for doing
calendar arithmetic or placing prose in a SQLite DATE column.  This module is
deliberately conservative: unsupported or vague timing remains unresolved
instead of being guessed.
"""

import calendar
import re
from datetime import date, timedelta
from typing import Any


_NUMBER_WORDS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_RELATIVE_RE = re.compile(
    r"(?:^|\b)(?:after|in|within|around|approximately|approx\.?|plus)\s+"
    r"(?P<amount>\d+|[a-z]+)\s*"
    r"(?P<unit>day|days|week|weeks|month|months|year|years)\b"
    r"|(?:^|\b)(?P<amount2>\d+|[a-z]+)\s*"
    r"(?P<unit2>day|days|week|weeks|month|months|year|years)\s*(?:later|from now)\b",
    re.IGNORECASE,
)
_NEXT_RE = re.compile(r"\bnext\s+(?P<unit>day|week|month|year)\b", re.IGNORECASE)


def _as_date(value: date | str | None, fallback: date | None = None) -> date | None:
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if text:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            pass
    return fallback


def add_months(anchor: date, months: int) -> date:
    """Add calendar months while clamping invalid month-end days."""
    month_index = anchor.month - 1 + int(months)
    year = anchor.year + month_index // 12
    month = month_index % 12 + 1
    day = min(anchor.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _amount(raw: str | None) -> int | None:
    text = str(raw or "").strip().casefold()
    if text.isdigit():
        value = int(text)
        return value if value > 0 else None
    return _NUMBER_WORDS.get(text)


def _delta(amount: int, unit: str) -> timedelta | None:
    unit = unit.casefold().rstrip("s")
    if unit == "day":
        return timedelta(days=amount)
    if unit == "week":
        return timedelta(weeks=amount)
    return None


def resolve_relative_date(value: Any, *, anchor: date | str | None = None) -> str | None:
    """Return an ISO date for an ISO or supported relative date expression.

    ``value`` may also be a compact object such as ``{"amount": 2,
    "unit": "months"}``, which is useful when a model emits structured
    timing.  A date supplied by the user is returned unchanged after strict
    validation.  Unknown prose returns ``None`` so the caller can produce a
    normal clarification instead of silently inventing a date.
    """
    base = _as_date(anchor, date.today()) or date.today()
    if isinstance(value, dict):
        raw_amount = value.get("amount", value.get("value", value.get("count")))
        raw_unit = value.get("unit", value.get("units"))
        amount = _amount(str(raw_amount))
        unit = str(raw_unit or "").strip().casefold()
        if amount and unit:
            match = (amount, unit)
        else:
            return None
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text[:10]).isoformat()
        except ValueError:
            pass
        lowered = text.casefold()
        if lowered in {"today", "now"}:
            return base.isoformat()
        if lowered in {"tomorrow", "the next day"}:
            return (base + timedelta(days=1)).isoformat()
        next_match = _NEXT_RE.search(lowered)
        if next_match:
            match = (1, next_match.group("unit"))
        else:
            relative = _RELATIVE_RE.search(lowered)
            if not relative:
                return None
            amount = _amount(relative.group("amount") or relative.group("amount2"))
            unit = relative.group("unit") or relative.group("unit2")
            if not amount or not unit:
                return None
            match = (amount, unit)

    amount, unit = match
    unit_key = str(unit).casefold().rstrip("s")
    if unit_key == "month":
        return add_months(base, amount).isoformat()
    if unit_key == "year":
        return add_months(base, amount * 12).isoformat()
    delta = _delta(amount, unit_key)
    return (base + delta).isoformat() if delta else None


def relative_timing_text(value: Any) -> str | None:
    """Extract a human-readable timing rule from a scalar or timing object."""
    if isinstance(value, dict):
        amount = value.get("amount", value.get("value", value.get("count")))
        unit = value.get("unit", value.get("units"))
        if amount not in (None, "") and unit:
            return f"after {amount} {unit}"
        return None
    text = str(value or "").strip()
    return text or None
