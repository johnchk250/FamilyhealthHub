from __future__ import annotations

"""Canonical lifecycle definitions for Family Health Hub domain records.

This module is intentionally dependency-free so the same status vocabulary can be
used by database migrations, extraction, API validation, services, tests, and UI.
Legacy aliases remain readable for backward compatibility, but new writes should
use canonical states.
"""

from dataclasses import dataclass
from typing import Mapping


class LifecycleError(ValueError):
    pass


@dataclass(frozen=True)
class DomainLifecycle:
    states: tuple[str, ...]
    active: tuple[str, ...]
    terminal: tuple[str, ...]
    transitions: Mapping[str, frozenset[str]]
    legacy_aliases: Mapping[str, str] | None = None

    def normalize(self, status: str | None, *, allow_legacy: bool = True) -> str:
        value = (status or "").strip().lower().replace(" ", "_")
        if value in self.states:
            return value
        if allow_legacy and self.legacy_aliases and value in self.legacy_aliases:
            return self.legacy_aliases[value]
        raise LifecycleError(f"Unsupported status: {status!r}")

    def validate_transition(self, current: str, target: str, *, allow_same: bool = True) -> tuple[str, str]:
        cur = self.normalize(current)
        dst = self.normalize(target)
        if allow_same and cur == dst:
            return cur, dst
        if dst not in self.transitions.get(cur, frozenset()):
            raise LifecycleError(f"Illegal status transition: {cur} -> {dst}")
        return cur, dst


ACTION = DomainLifecycle(
    states=("open", "needs_confirmation", "scheduled", "deferred", "done", "cancelled", "declined", "superseded"),
    active=("open", "needs_confirmation", "scheduled", "deferred"),
    terminal=("done", "cancelled", "declined", "superseded"),
    transitions={
        "open": frozenset({"needs_confirmation", "scheduled", "deferred", "done", "cancelled", "declined", "superseded"}),
        "needs_confirmation": frozenset({"open", "scheduled", "deferred", "done", "cancelled", "declined", "superseded"}),
        "scheduled": frozenset({"open", "deferred", "done", "cancelled", "declined", "superseded"}),
        "deferred": frozenset({"open", "scheduled", "done", "cancelled", "declined", "superseded"}),
        "done": frozenset({"open"}),
        "cancelled": frozenset({"open"}),
        "declined": frozenset({"open"}),
        "superseded": frozenset({"open"}),
    },
)

MEDICATION = DomainLifecycle(
    states=("active", "needs_confirmation", "completed", "discontinued", "historical_order", "on_hold"),
    active=("active", "needs_confirmation", "on_hold"),
    terminal=("completed", "discontinued", "historical_order"),
    transitions={
        "needs_confirmation": frozenset({"active", "historical_order", "on_hold", "discontinued", "completed"}),
        "active": frozenset({"completed", "discontinued", "on_hold"}),
        "on_hold": frozenset({"active", "completed", "discontinued"}),
        "historical_order": frozenset({"active", "discontinued", "completed"}),
        "completed": frozenset({"active"}),
        "discontinued": frozenset({"active"}),
    },
    legacy_aliases={
        "stopped": "discontinued",
        "stopped_or_paused": "on_hold",
        "withheld": "on_hold",
    },
)

TEST = DomainLifecycle(
    states=("ordered", "scheduled", "sample_collected", "completed", "cancelled"),
    active=("ordered", "scheduled", "sample_collected"),
    terminal=("completed", "cancelled"),
    # Clinical records often skip intermediate documentation, so forward jumps
    # are valid (e.g. an order followed directly by a scanned result).
    transitions={
        "ordered": frozenset({"scheduled", "sample_collected", "completed", "cancelled"}),
        "scheduled": frozenset({"sample_collected", "completed", "cancelled"}),
        "sample_collected": frozenset({"completed", "cancelled"}),
        "completed": frozenset(),
        "cancelled": frozenset({"ordered"}),
    },
)

CONDITION = DomainLifecycle(
    states=("active", "chronic", "resolved", "recurrence", "ruled_out"),
    active=("active", "chronic", "recurrence"),
    terminal=("resolved", "ruled_out"),
    transitions={
        "active": frozenset({"chronic", "resolved", "ruled_out"}),
        "chronic": frozenset({"resolved", "recurrence", "ruled_out"}),
        "resolved": frozenset({"recurrence", "active"}),
        "recurrence": frozenset({"active", "chronic", "resolved", "ruled_out"}),
        "ruled_out": frozenset({"active"}),
    },
    # Read compatibility only. These aliases are deliberately conservative and
    # are not used to rewrite legacy rows during migration.
    legacy_aliases={
        "historical": "resolved",
        "needs_followup": "active",
        "unknown": "active",
        "unconfirmed": "active",
        "reported": "active",
    },
)

ACTIVE_ACTION_STATUSES = ACTION.active
TERMINAL_ACTION_STATUSES = ACTION.terminal
ACTION_STATUSES = frozenset(ACTION.states)
MEDICATION_STATUSES = frozenset(MEDICATION.states)
TEST_STATUSES = frozenset(TEST.states)
CONDITION_STATUSES = frozenset(CONDITION.states)


def tombstone_superseded_corrections(conn, person_id: int, entity_type: str, subject_key: str):
    """Deactivate clinical_corrections overlay entries when canonical data supersedes them."""
    if not subject_key:
        return
    conn.execute(
        """
        UPDATE clinical_corrections
        SET is_active = 0, status = 'superseded', updated_at = CURRENT_TIMESTAMP
        WHERE person_id = ? AND entity_type = ? AND is_active = 1
          AND (lower(subject) = lower(?) OR instr(lower(?), lower(subject)) > 0)
        """,
        (person_id, entity_type, subject_key, subject_key)
    )
