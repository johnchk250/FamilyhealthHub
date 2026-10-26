from __future__ import annotations

import sqlite3


def create_person(connection: sqlite3.Connection, payload: dict) -> int:
    name = (payload.get("name") or "").strip()
    if not name:
        raise ValueError("Name is required")
    cursor = connection.execute(
        "INSERT INTO persons(name,relation,is_patient,sex,date_of_birth,approx_age,overview,notes) VALUES(?,?,?,?,?,?,?,?)",
        (
            name,
            payload.get("relation") or "Family",
            1 if payload.get("is_patient", True) not in (False, 0, "0") else 0,
            payload.get("sex") or None,
            payload.get("date_of_birth") or None,
            payload.get("approx_age") or None,
            payload.get("overview") or None,
            payload.get("notes") or None,
        ),
    )
    return int(cursor.lastrowid)


def create_relationship(connection: sqlite3.Connection, payload: dict) -> int:
    person_a = int(payload.get("person_a_id"))
    person_b = int(payload.get("person_b_id"))
    if person_a == person_b:
        raise ValueError("A person cannot be related to themselves")
    biological = payload.get("biological")
    biological_value = None if biological in (None, "", "unknown") else int(biological in (1, True, "1", "true", "yes"))
    cursor = connection.execute(
        "INSERT OR REPLACE INTO family_relationships(person_a_id,person_b_id,relationship_type,biological,certainty,notes) VALUES(?,?,?,?,?,?)",
        (
            person_a,
            person_b,
            payload.get("relationship_type") or "relative",
            biological_value,
            "user_asserted",
            payload.get("notes") or None,
        ),
    )
    return int(cursor.lastrowid)
