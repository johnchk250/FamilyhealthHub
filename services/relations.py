from __future__ import annotations

import sqlite3
from datetime import datetime

from services.entity_registry import ENTITY_TABLES, RELATION_TYPES


def _entity_exists(c: sqlite3.Connection, entity_type: str, entity_id: int) -> dict | None:
    table = ENTITY_TABLES.get(entity_type)
    if not table:
        return None
    row = c.execute(f"SELECT * FROM {table} WHERE id=?", (entity_id,)).fetchone()
    return dict(row) if row else None


def add_relation(
    c: sqlite3.Connection,
    source_type: str,
    source_id: int,
    relation_type: str,
    target_type: str,
    target_id: int,
    *,
    person_id: int | None = None,
    confidence: float | None = None,
    provenance: str = "system",
    reason: str | None = None,
) -> int:
    if relation_type not in RELATION_TYPES:
        raise ValueError(f"Unsupported relation type: {relation_type}")
    src = _entity_exists(c, source_type, source_id)
    dst = _entity_exists(c, target_type, target_id)
    if not src or not dst:
        raise ValueError("Both records must exist before they can be related")
    if person_id is None:
        person_id = src.get("person_id") or dst.get("person_id")
    existing = c.execute(
        """SELECT id FROM record_relations
           WHERE source_entity_type=? AND source_entity_id=? AND relation_type=?
             AND target_entity_type=? AND target_entity_id=?""",
        (source_type, source_id, relation_type, target_type, target_id),
    ).fetchone()
    if existing:
        return int(existing[0])
    cur = c.execute(
        """INSERT INTO record_relations(person_id,source_entity_type,source_entity_id,relation_type,
                  target_entity_type,target_entity_id,confidence,provenance,reason,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (person_id, source_type, source_id, relation_type, target_type, target_id, confidence, provenance, reason,
         datetime.now().isoformat(timespec="seconds")),
    )
    return int(cur.lastrowid)


def remove_relation(
    c: sqlite3.Connection,
    source_type: str,
    source_id: int,
    relation_type: str,
    target_type: str,
    target_id: int,
) -> int:
    cur = c.execute(
        """DELETE FROM record_relations
           WHERE source_entity_type=? AND source_entity_id=? AND relation_type=?
             AND target_entity_type=? AND target_entity_id=?""",
        (source_type, source_id, relation_type, target_type, target_id),
    )
    return int(cur.rowcount)


def relations_for_people(c: sqlite3.Connection, person_ids: list[int], limit: int = 200) -> list[dict]:
    if not person_ids:
        return []
    ph = ",".join("?" for _ in person_ids)
    rows = c.execute(
        f"""SELECT * FROM record_relations
              WHERE person_id IN ({ph})
              ORDER BY created_at DESC,id DESC LIMIT ?""",
        [*person_ids, limit],
    ).fetchall()
    return [dict(r) for r in rows]


def redirect_relations(c: sqlite3.Connection, entity_type: str, source_id: int, target_id: int) -> None:
    """Redirect polymorphic relation endpoints during a same-type merge."""
    rows = c.execute(
        """SELECT * FROM record_relations
           WHERE (source_entity_type=? AND source_entity_id=?)
              OR (target_entity_type=? AND target_entity_id=?)""",
        (entity_type, source_id, entity_type, source_id),
    ).fetchall()
    for raw in rows:
        r = dict(raw)
        s_type, s_id = r["source_entity_type"], int(r["source_entity_id"])
        t_type, t_id = r["target_entity_type"], int(r["target_entity_id"])
        if s_type == entity_type and s_id == source_id:
            s_id = target_id
        if t_type == entity_type and t_id == source_id:
            t_id = target_id
        if s_type == t_type and s_id == t_id:
            c.execute("DELETE FROM record_relations WHERE id=?", (r["id"],))
            continue
        try:
            c.execute(
                """UPDATE record_relations SET source_entity_id=?,target_entity_id=? WHERE id=?""",
                (s_id, t_id, r["id"]),
            )
        except sqlite3.IntegrityError:
            c.execute("DELETE FROM record_relations WHERE id=?", (r["id"],))
