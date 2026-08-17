from __future__ import annotations

"""Generic canonical-record visibility state.

A medical fact can be historically real as an extracted/entered row but later
be confirmed erroneous.  Physical deletion destroys provenance, so v5 uses a
small polymorphic state table for safe void/restore operations.  Current-state
projections exclude voided rows while mutation/audit views can still inspect
and restore them.
"""

import sqlite3
from datetime import datetime

from services.entity_registry import ENTITY_SPECS, get_entity_spec, normalize_entity_type


VALID_RECORD_STATES = {"voided"}


def current_record_clause(entity_type: str, table_expr: str) -> str:
    """Return SQL predicate for a canonical row that should appear as current.

    `table_expr` is a trusted table name/alias supplied by application code, not
    user input. Entity type is validated through the registry before embedding.
    """
    key = normalize_entity_type(entity_type)
    get_entity_spec(key)  # validate before interpolation
    return (
        "NOT EXISTS (SELECT 1 FROM record_relations rr "
        f"WHERE rr.source_entity_type='{key}' AND rr.source_entity_id={table_expr}.id "
        "AND rr.relation_type='represented_by') "
        "AND NOT EXISTS (SELECT 1 FROM record_states rs "
        f"WHERE rs.entity_type='{key}' AND rs.entity_id={table_expr}.id AND rs.state='voided')"
    )



def current_record_clause_for_connection(c: sqlite3.Connection, entity_type: str, table_expr: str) -> str:
    """Compatibility form of :func:`current_record_clause`.

    Some service-level tests and very early migration steps intentionally use a
    minimal pre-v5 schema.  Until the two v5 visibility tables exist there is no
    hidden/superseded state to filter, so return a neutral predicate.  Normal
    application databases always use the full predicate after initialization.
    """
    tables = {str(r[0]) for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "record_relations" not in tables or "record_states" not in tables:
        return "1=1"
    return current_record_clause(entity_type, table_expr)

def get_record_state(c: sqlite3.Connection, entity_type: str, entity_id: int) -> dict | None:
    key = normalize_entity_type(entity_type)
    get_entity_spec(key)
    try:
        row = c.execute(
            "SELECT * FROM record_states WHERE entity_type=? AND entity_id=?",
            (key, int(entity_id)),
        ).fetchone()
    except sqlite3.OperationalError:
        # Pre-v5/minimal schemas have no visibility-state table yet; such rows
        # are current by definition until the additive migration creates it.
        return None
    return dict(row) if row else None


def is_voided(c: sqlite3.Connection, entity_type: str, entity_id: int) -> bool:
    row = get_record_state(c, entity_type, entity_id)
    return bool(row and row.get("state") == "voided")


def set_voided(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    *,
    reason: str,
    actor: str = "user",
    change_plan_id: int | None = None,
) -> dict:
    key = normalize_entity_type(entity_type)
    spec = get_entity_spec(key)
    row = c.execute(f"SELECT * FROM {spec.table} WHERE id=?", (int(entity_id),)).fetchone()
    if not row:
        raise ValueError(f"{key} record #{entity_id} not found")
    now = datetime.now().isoformat(timespec="seconds")
    c.execute(
        """INSERT INTO record_states(entity_type,entity_id,state,reason,actor,change_plan_id,created_at,updated_at)
           VALUES(?,?,'voided',?,?,?,?,?)
           ON CONFLICT(entity_type,entity_id) DO UPDATE SET
             state='voided',reason=excluded.reason,actor=excluded.actor,
             change_plan_id=excluded.change_plan_id,updated_at=excluded.updated_at""",
        (key, int(entity_id), reason or "Record voided as erroneous", actor, change_plan_id, now, now),
    )
    return get_record_state(c, key, int(entity_id)) or {}


def restore_record(
    c: sqlite3.Connection,
    entity_type: str,
    entity_id: int,
    *,
    reason: str,
    actor: str = "user",
) -> dict:
    key = normalize_entity_type(entity_type)
    spec = get_entity_spec(key)
    row = c.execute(f"SELECT * FROM {spec.table} WHERE id=?", (int(entity_id),)).fetchone()
    if not row:
        raise ValueError(f"{key} record #{entity_id} not found")
    c.execute("DELETE FROM record_states WHERE entity_type=? AND entity_id=?", (key, int(entity_id)))
    return dict(row)


def voided_records_for_people(c: sqlite3.Connection, person_ids: list[int] | tuple[int, ...], *, limit: int = 120) -> list[dict]:
    if not person_ids:
        return []
    placeholders = ",".join("?" for _ in person_ids)
    result: list[dict] = []
    for key, spec in ENTITY_SPECS.items():
        rows = c.execute(
            f"""SELECT rs.*,r.person_id FROM record_states rs
                 JOIN {spec.table} r ON r.id=rs.entity_id
                WHERE rs.entity_type=? AND rs.state='voided' AND r.person_id IN ({placeholders})
                ORDER BY rs.updated_at DESC,rs.entity_id DESC LIMIT ?""",
            (key, *person_ids, int(limit)),
        ).fetchall()
        for row in rows:
            item = dict(row)
            item["entity_type"] = key
            result.append(item)
    result.sort(key=lambda r: (str(r.get("updated_at") or ""), int(r.get("entity_id") or 0)), reverse=True)
    return result[:limit]


def historical_records_for_people(c: sqlite3.Connection, person_ids: list[int] | tuple[int, ...], *, limit: int = 160) -> list[dict]:
    """Return canonical rows hidden from current projections, with why.

    Mutation planning must be able to see both explicitly voided records and
    older representations retained by a ``represented_by`` relation.  Normal
    research/current-state projections deliberately exclude these rows.
    """
    if not person_ids:
        return []
    placeholders = ",".join("?" for _ in person_ids)
    result: list[dict] = []
    seen: set[tuple[str, int]] = set()
    try:
        tables = {str(r[0]) for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    except sqlite3.OperationalError:
        return []
    if "record_states" not in tables or "record_relations" not in tables:
        return []
    for key, spec in ENTITY_SPECS.items():
        rows = c.execute(
            f"""SELECT r.id AS entity_id,r.person_id,
                       rs.state AS record_state,rs.reason AS state_reason,rs.updated_at AS state_updated_at,
                       rr.target_entity_type,rr.target_entity_id,rr.reason AS relation_reason,rr.created_at AS relation_created_at
                  FROM {spec.table} r
             LEFT JOIN record_states rs
                    ON rs.entity_type=? AND rs.entity_id=r.id AND rs.state='voided'
             LEFT JOIN record_relations rr
                    ON rr.source_entity_type=? AND rr.source_entity_id=r.id AND rr.relation_type='represented_by'
                 WHERE r.person_id IN ({placeholders}) AND (rs.entity_id IS NOT NULL OR rr.id IS NOT NULL)
              ORDER BY COALESCE(rs.updated_at,rr.created_at,'') DESC,r.id DESC
                 LIMIT ?""",
            (key, key, *person_ids, int(limit)),
        ).fetchall()
        for raw in rows:
            item = dict(raw)
            ident = (key, int(item["entity_id"]))
            if ident in seen:
                # One source should normally have a single represented_by edge.
                # De-duplicate defensively so mutation context stays compact.
                continue
            seen.add(ident)
            item["entity_type"] = key
            item["hidden_reason"] = "voided" if item.get("record_state") == "voided" else "represented_by"
            result.append(item)
    result.sort(
        key=lambda r: (str(r.get("state_updated_at") or r.get("relation_created_at") or ""), int(r.get("entity_id") or 0)),
        reverse=True,
    )
    return result[:limit]
