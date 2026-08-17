from __future__ import annotations

import sqlite3
from pathlib import Path


def safe_vault_path(root: Path, rel_path: str) -> Path:
    rel = (rel_path or "").replace("\\", "/")
    if rel.startswith("medical_files/"):
        rel = rel[len("medical_files/"):]
    result = (root / rel).resolve()
    result.relative_to(root.resolve())
    return result


def canonical_exclusively_sourced_by_document(c, entity_type: str, entity_id: int, row: dict, document_id: int) -> bool:
    """Return True only when removing document_id cannot orphan shared canonical evidence."""
    other = c.execute(
        """SELECT 1 FROM extraction_proposals
           WHERE canonical_entity_type=? AND canonical_entity_id=? AND status='accepted' AND document_id<>? LIMIT 1""",
        (entity_type, entity_id, document_id),
    ).fetchone()
    if other:
        return False
    # v5 change-level evidence can outlive or supplement the original document.
    # A later user/AI-approved correction is independent evidence and must keep
    # the canonical record alive when an older source document is removed.
    try:
        other_evidence = c.execute(
            """SELECT 1 FROM record_evidence
                 WHERE entity_type=? AND entity_id=?
                   AND (source_document_id IS NULL OR source_document_id<>?) LIMIT 1""",
            (entity_type, entity_id, document_id),
        ).fetchone()
        if other_evidence:
            return False
    except sqlite3.OperationalError:
        pass

    # A cross-record repair/merge/reclassification is itself part of the audit
    # graph.  Never silently delete either endpoint just because its original
    # source document is being removed.
    try:
        related = c.execute(
            """SELECT 1 FROM record_relations
                 WHERE (source_entity_type=? AND source_entity_id=?)
                    OR (target_entity_type=? AND target_entity_id=?) LIMIT 1""",
            (entity_type, entity_id, entity_type, entity_id),
        ).fetchone()
        if related:
            return False
    except sqlite3.OperationalError:
        pass

    # A deliberately voided record is historical/audit evidence.  Deleting the
    # source document must not erase the row the user explicitly corrected.
    try:
        state = c.execute(
            "SELECT 1 FROM record_states WHERE entity_type=? AND entity_id=? LIMIT 1",
            (entity_type, entity_id),
        ).fetchone()
        if state:
            return False
    except sqlite3.OperationalError:
        pass

    # A merged care intent may be supported by several documents even when only
    # one accepted proposal points at the live action.  action_sources is the
    # authoritative provenance graph for that case; deleting one source must not
    # delete the shared canonical action.
    if entity_type == "action":
        try:
            other_source = c.execute(
                "SELECT 1 FROM action_sources WHERE action_id=? AND document_id IS NOT NULL AND document_id<>? LIMIT 1",
                (entity_id, document_id),
            ).fetchone()
            if other_source:
                return False
        except sqlite3.OperationalError:
            # Compatibility with pre-v4 databases while the additive migration is
            # still being applied.
            pass
    refs = {row.get("source_document_id")}
    if entity_type == "test":
        refs.update({row.get("order_source_document_id"), row.get("result_source_document_id")})
    refs.discard(None)
    return bool(refs) and refs == {document_id}
