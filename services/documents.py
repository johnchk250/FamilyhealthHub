from __future__ import annotations

import sqlite3
import re
from datetime import datetime
from pathlib import Path


def safe_vault_path(root: Path, rel_path: str) -> Path:
    rel = (rel_path or "").replace("\\", "/")
    if rel.startswith("medical_files/"):
        rel = rel[len("medical_files/"):]
    result = (root / rel).resolve()
    result.relative_to(root.resolve())
    return result


def _file_slug(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return value[:120] or "file"


def build_upload_destination(
    medical_root: Path,
    person_name: str,
    date_value: str | None,
    title: str,
    original_name: str,
) -> tuple[str, Path]:
    """Validate upload metadata and choose a destination inside the vault."""
    raw_date = (date_value or "").strip()
    if raw_date:
        try:
            datetime.strptime(raw_date, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("Document date must use YYYY-MM-DD") from exc
    safe_date = raw_date or datetime.now().date().isoformat()
    root = medical_root.resolve()
    folder = (root / _file_slug(person_name) / safe_date[:4]).resolve()
    try:
        folder.relative_to(root)
    except ValueError as exc:
        raise ValueError("Upload destination is outside the medical vault") from exc

    safe_original = Path(original_name).name
    extension = Path(safe_original).suffix
    stem = _file_slug(title or Path(safe_original).stem)
    index = 1
    while True:
        suffix = "" if index == 1 else f"_{index}"
        candidate = (folder / f"{safe_date} - {stem}{suffix}{extension}").resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError("Upload destination is outside the medical vault") from exc
        if not candidate.exists():
            return safe_date, candidate
        index += 1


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
