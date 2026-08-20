from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.db import connect as db_connect
from core.security import (
    MAX_ARCHIVE_MEMBER_BYTES,
    MAX_ARCHIVE_MEMBERS,
    MAX_ARCHIVE_RATIO,
    MAX_ARCHIVE_TOTAL_BYTES,
    contained_path,
)
from core.version import APP_VERSION, BACKUP_FORMAT_VERSION
import init_db
from storage import BACKUPS, DATA_HOME, DB_PATH, MEDICAL, ensure_dirs
from services.backup_retention import BACKUP_RETENTION_LIMIT, managed_backup_paths, prune_backups

APP_NAME = "Family Health Hub"
BACKUP_PREFIX = "FamilyHealthHub_backup_"
SNAPSHOT_PREFIX = "pre_restore_backup_"


def _validate_archive_members(zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Validate the archive layout before reading any member to disk.

    Backups are user-importable files, so member names and file types must be
    treated as untrusted. Only the backup layout produced by this application
    is accepted: manifest.json, health.db, and files below medical_files/.
    """
    members = zf.infolist()
    if len(members) > MAX_ARCHIVE_MEMBERS:
        raise ValueError("Backup archive contains too many members")
    total_uncompressed = 0
    for info in members:
        if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
            raise ValueError("Backup archive member is too large")
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_ARCHIVE_TOTAL_BYTES:
            raise ValueError("Backup archive expands beyond the allowed limit")
        if info.file_size and (not info.compress_size or info.file_size / info.compress_size > MAX_ARCHIVE_RATIO):
            raise ValueError("Backup archive has a suspicious compression ratio")
    seen: set[str] = set()
    for info in members:
        name = info.filename
        if not name or "\x00" in name:
            raise ValueError("Unsafe backup archive member name.")
        if "\\" in name:
            raise ValueError(f"Unsafe backup archive member path: {name!r}")

        # ZIP uses POSIX separators, but reject Windows absolute/drive paths
        # as well because the application runs on Windows.
        windows_name = Path(name)
        if name.startswith("/") or windows_name.is_absolute() or windows_name.drive:
            raise ValueError(f"Unsafe backup archive member path: {name!r}")

        parts = name.rstrip("/").split("/")
        if any(not part or part in {".", ".."} for part in parts):
            raise ValueError(f"Unsafe backup archive member path: {name!r}")
        if name in seen:
            raise ValueError(f"Duplicate backup archive member: {name!r}")
        seen.add(name)

        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            raise ValueError(f"Symlink members are not allowed in backup archives: {name!r}")

        normalized = name.rstrip("/")
        if info.is_dir():
            allowed = normalized == "medical_files" or normalized.startswith("medical_files/")
        else:
            allowed = normalized in {"manifest.json", "health.db"} or normalized.startswith("medical_files/")
        if not allowed:
            raise ValueError(f"Unexpected backup archive member: {name!r}")

    return members


def _archive_destination(root: Path, member_name: str) -> Path:
    """Return a validated destination for a ZIP member."""
    root = root.resolve()
    candidate = root.joinpath(*member_name.rstrip("/").split("/")).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Unsafe backup archive member path: {member_name!r}") from exc
    return candidate


def _extract_archive_members(
    zf: zipfile.ZipFile,
    destination: Path,
    members: list[zipfile.ZipInfo],
) -> None:
    """Extract already-validated members without using extractall."""
    destination.mkdir(parents=True, exist_ok=True)
    for info in members:
        target = _archive_destination(destination, info.filename)
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info, "r") as source, target.open("wb") as output:
            shutil.copyfileobj(source, output)

TRACKED_TABLES = (
    "persons",
    "family_relationships",
    "documents",
    "document_people",
    "document_text_sources",
    "episodes",
    "conditions",
    "visits",
    "medications",
    "tests",
    "actions",
    "action_sources",
    "action_events",
    "timeline",
    "extraction_proposals",
    "record_revisions",
    "record_relations",
    "record_states",
    "record_evidence",
    "clinical_corrections",
    "ai_api_keys",
    "ai_change_plans",
    "ai_change_operations",
    "ai_providers",
    "ai_settings",
    "ai_runs",
    "extraction_jobs",
    "ai_sessions",
    "ai_messages",
    "generated_artifacts",
    "app_meta",
)


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest for a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Compute SHA-256 hex digest for in-memory bytes."""
    return hashlib.sha256(data).hexdigest()


def get_live_vault_summary(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Gather live table counts and medical files statistics."""
    close_after = False
    if conn is None:
        conn = db_connect()
        close_after = True

    table_counts: dict[str, int] = {}
    try:
        for tbl in TRACKED_TABLES:
            try:
                row = conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()
                if row is None:
                    table_counts[tbl] = 0
                elif isinstance(row, (tuple, list)):
                    table_counts[tbl] = int(row[0])
                else:
                    table_counts[tbl] = int(row["c"])
            except (sqlite3.OperationalError, sqlite3.DatabaseError):
                table_counts[tbl] = 0

        persons_count = table_counts.get("persons", 0)
        docs_count = table_counts.get("documents", 0)
        meds_count = table_counts.get("medications", 0)
        tests_count = table_counts.get("tests", 0)
        conditions_count = table_counts.get("conditions", 0)
        visits_count = table_counts.get("visits", 0)
        actions_count = table_counts.get("actions", 0)
        artifacts_count = table_counts.get("generated_artifacts", 0)
    finally:
        if close_after:
            conn.close()

    medical_files: list[dict[str, Any]] = []
    total_medical_bytes = 0
    if MEDICAL.exists() and MEDICAL.is_dir():
        for p in MEDICAL.rglob("*"):
            if p.is_file():
                size = p.stat().st_size
                rel = str(p.relative_to(MEDICAL)).replace("\\", "/")
                medical_files.append({"path": rel, "size_bytes": size})
                total_medical_bytes += size

    db_size_bytes = DB_PATH.stat().st_size if DB_PATH.exists() else 0

    return {
        "db_size_bytes": db_size_bytes,
        "db_size_mb": round(db_size_bytes / 1024 / 1024, 2),
        "medical_files_count": len(medical_files),
        "medical_files_size_bytes": total_medical_bytes,
        "medical_files_size_mb": round(total_medical_bytes / 1024 / 1024, 2),
        "total_vault_size_mb": round((db_size_bytes + total_medical_bytes) / 1024 / 1024, 2),
        "table_counts": table_counts,
        "counts": {
            "persons": persons_count,
            "documents": docs_count,
            "medications": meds_count,
            "tests": tests_count,
            "conditions": conditions_count,
            "visits": visits_count,
            "actions": actions_count,
            "artifacts": artifacts_count,
        },
    }


def create_backup(
    target_path: Path | None = None,
    *,
    label: str = "manual_backup",
    app_version: str = APP_VERSION,
) -> dict[str, Any]:
    """Create a single scheme atomic backup zip archive containing database, files, and manifest."""
    ensure_dirs()
    now = datetime.now()
    now_utc_iso = datetime.now(timezone.utc).isoformat()
    ts = now.strftime("%Y%m%d_%H%M%S")

    prefix = SNAPSHOT_PREFIX if ("snapshot" in label or "pre_restore" in label) else BACKUP_PREFIX
    filename = f"{prefix}{ts}.zip"
    dest_path = (target_path or (BACKUPS / filename)).resolve()

    with tempfile.TemporaryDirectory(prefix="fhh_backup_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        tmp_db = tmp_dir / "health.db"

        # 1. Safely snapshot live database via SQLite backup API with WAL checkpointing
        live_conn = db_connect()
        try:
            try:
                live_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            backup_conn = sqlite3.connect(str(tmp_db))
            try:
                live_conn.backup(backup_conn)
            finally:
                backup_conn.close()
        finally:
            live_conn.close()

        # Run integrity check on the snapshot database
        test_conn = sqlite3.connect(str(tmp_db))
        test_conn.row_factory = sqlite3.Row
        try:
            cur = test_conn.execute("PRAGMA integrity_check")
            check_res = cur.fetchone()
            if not check_res or check_res[0] != "ok":
                raise RuntimeError(f"Database integrity check failed during backup: {check_res}")

            summary = get_live_vault_summary(test_conn)
        finally:
            test_conn.close()

        db_sha256 = sha256_file(tmp_db)
        db_size = tmp_db.stat().st_size

        # 2. Inventory and hash all medical files
        medical_inventory: list[dict[str, Any]] = []
        total_med_bytes = 0
        if MEDICAL.exists() and MEDICAL.is_dir():
            for src in sorted(MEDICAL.rglob("*")):
                if src.is_file():
                    rel = str(src.relative_to(MEDICAL)).replace("\\", "/")
                    f_size = src.stat().st_size
                    f_hash = sha256_file(src)
                    total_med_bytes += f_size
                    medical_inventory.append({
                        "path": rel,
                        "size_bytes": f_size,
                        "sha256": f_hash,
                    })

        # 3. Create manifest.json
        manifest = {
            "format_version": BACKUP_FORMAT_VERSION,
            "app_name": APP_NAME,
            "app_version": app_version,
            "created_at": now_utc_iso,
            "created_local": now.strftime("%Y-%m-%d %H:%M:%S"),
            "label": label,
            "database": {
                "filename": "health.db",
                "sha256": db_sha256,
                "size_bytes": db_size,
                "table_counts": summary["table_counts"],
            },
            "medical_files": {
                "count": len(medical_inventory),
                "total_bytes": total_med_bytes,
                "files": medical_inventory,
            },
            "summary": {
                "persons_count": summary["counts"]["persons"],
                "documents_count": summary["counts"]["documents"],
                "medications_count": summary["counts"]["medications"],
                "tests_count": summary["counts"]["tests"],
                "conditions_count": summary["counts"]["conditions"],
                "visits_count": summary["counts"]["visits"],
                "actions_count": summary["counts"]["actions"],
                "artifacts_count": summary["counts"]["artifacts"],
                "medical_files_count": len(medical_inventory),
                "total_size_mb": round((db_size + total_med_bytes) / 1024 / 1024, 2),
            },
        }

        # 4. Write into ZIP archive atomically
        tmp_zip = tmp_dir / "vault.zip"
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
            zf.write(tmp_db, "health.db")
            for item in medical_inventory:
                src_file = MEDICAL / item["path"]
                if src_file.exists():
                    zf.write(src_file, f"medical_files/{item['path']}")

        # Move to destination
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_zip), str(dest_path))

    retention = prune_backups(BACKUPS, keep=BACKUP_RETENTION_LIMIT)
    return {
        "ok": True,
        "name": dest_path.name,
        "path": str(dest_path),
        "size_bytes": dest_path.stat().st_size,
        "size_mb": round(dest_path.stat().st_size / 1024 / 1024, 2),
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "manifest": manifest,
        "summary": manifest["summary"],
        "retention_deleted": retention["deleted"],
        "retention_errors": retention["errors"],
    }


def inspect_backup(zip_path: Path) -> dict[str, Any]:
    """Inspect and validate a backup archive without altering live data.

    Supports both single-scheme v2 backups (with manifest.json) and legacy v1/v2 backups.
    """
    if not zip_path.exists() or not zip_path.is_file():
        raise FileNotFoundError(f"Backup file not found: {zip_path}")

    if not zipfile.is_zipfile(zip_path):
        raise ValueError(f"File is not a valid zip backup archive: {zip_path.name}")

    with tempfile.TemporaryDirectory(prefix="fhh_inspect_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        with zipfile.ZipFile(zip_path, "r") as zf:
            members = _validate_archive_members(zf)
            members_by_name = {info.filename: info for info in members}
            namelist = list(members_by_name)

            has_db = "health.db" in namelist
            has_manifest = "manifest.json" in namelist
            med_files_in_zip = [n for n in namelist if n.startswith("medical_files/") and not n.endswith("/")]

            if not has_db:
                raise ValueError("Corrupt backup archive: missing 'health.db'.")

            manifest_data: dict[str, Any] | None = None
            if has_manifest:
                try:
                    manifest_data = json.loads(zf.read("manifest.json").decode("utf-8"))
                except Exception:
                    manifest_data = None

            _extract_archive_members(zf, tmp_dir, [members_by_name["health.db"]])
            extracted_db = tmp_dir / "health.db"

            integrity_status = "ok"
            warnings: list[str] = []
            db_summary: dict[str, Any] = {
                "counts": {"persons": 0, "documents": 0, "medications": 0, "tests": 0, "conditions": 0, "visits": 0, "actions": 0, "artifacts": 0},
                "table_counts": {},
            }

            try:
                test_conn = sqlite3.connect(str(extracted_db))
                test_conn.row_factory = sqlite3.Row
                try:
                    cur = test_conn.execute("PRAGMA integrity_check")
                    integrity_row = cur.fetchone()
                    integrity_status = integrity_row[0] if integrity_row else "unknown"

                    if integrity_status == "ok":
                        db_summary = get_live_vault_summary(test_conn)
                    else:
                        warnings.append(f"Database integrity issue: {integrity_status}")
                finally:
                    test_conn.close()
            except sqlite3.Error as err:
                integrity_status = f"error: {err}"
                warnings.append(f"SQLite database error: {err}")

            db_sha256 = sha256_file(extracted_db) if extracted_db.exists() else ""
            db_size = extracted_db.stat().st_size if extracted_db.exists() else 0

        checksums_valid = (integrity_status == "ok")

        if manifest_data:
            expected_db_sha = manifest_data.get("database", {}).get("sha256")
            if expected_db_sha and expected_db_sha != db_sha256:
                checksums_valid = False
                warnings.append("Database SHA-256 checksum does not match manifest.")

        created_at = None
        app_version = None
        label = "backup"
        if manifest_data:
            created_at = manifest_data.get("created_local") or manifest_data.get("created_at")
            app_version = manifest_data.get("app_version")
            label = manifest_data.get("label", "backup")
        else:
            mtime = datetime.fromtimestamp(zip_path.stat().st_mtime)
            created_at = mtime.strftime("%Y-%m-%d %H:%M:%S")
            app_version = "Legacy (pre-manifest)"

        summary_counts = db_summary.get("counts", {})

        try:
            live_summary = get_live_vault_summary()
        except Exception:
            live_summary = None

        return {
            "ok": True,
            "filename": zip_path.name,
            "size_bytes": zip_path.stat().st_size,
            "size_mb": round(zip_path.stat().st_size / 1024 / 1024, 2),
            "created_at": created_at,
            "app_version": app_version,
            "label": label,
            "has_manifest": bool(manifest_data),
            "is_legacy": not bool(manifest_data),
            "integrity_check": integrity_status,
            "checksums_valid": checksums_valid,
            "warnings": warnings,
            "backup_summary": {
                "persons_count": summary_counts.get("persons", 0),
                "documents_count": summary_counts.get("documents", 0),
                "medications_count": summary_counts.get("medications", 0),
                "tests_count": summary_counts.get("tests", 0),
                "conditions_count": summary_counts.get("conditions", 0),
                "visits_count": summary_counts.get("visits", 0),
                "actions_count": summary_counts.get("actions", 0),
                "artifacts_count": summary_counts.get("artifacts", 0),
                "medical_files_count": len(med_files_in_zip),
                "db_size_mb": round(db_size / 1024 / 1024, 2),
            },
            "live_summary": live_summary,
            "table_counts": db_summary.get("table_counts", {}),
            "manifest": manifest_data,
        }


def verify_backup_integrity(zip_path: Path) -> dict[str, Any]:
    """Perform a deep cryptographic and structural verification of a backup file."""
    if not zip_path.exists():
        return {"ok": False, "valid": False, "error": "File not found"}

    try:
        inspection = inspect_backup(zip_path)
    except Exception as e:
        return {"ok": False, "valid": False, "error": str(e)}

    issues: list[str] = list(inspection.get("warnings", []))
    files_checked = 0
    files_failed = 0

    manifest = inspection.get("manifest")
    if manifest and "medical_files" in manifest and "files" in manifest["medical_files"]:
        expected_files = manifest["medical_files"]["files"]
        with zipfile.ZipFile(zip_path, "r") as zf:
            for item in expected_files:
                rel = item["path"]
                zip_member = f"medical_files/{rel}"
                files_checked += 1
                try:
                    data = zf.read(zip_member)
                    actual_sha = sha256_bytes(data)
                    if actual_sha != item.get("sha256"):
                        files_failed += 1
                        issues.append(f"Checksum mismatch for file: {rel}")
                except KeyError:
                    files_failed += 1
                    issues.append(f"Missing medical file in archive: {rel}")

    is_valid = len(issues) == 0 and inspection["integrity_check"] == "ok" and inspection.get("checksums_valid", True)

    return {
        "ok": True,
        "valid": is_valid,
        "filename": zip_path.name,
        "files_checked": files_checked + 1,
        "files_failed": files_failed,
        "integrity_check": inspection["integrity_check"],
        "issues": issues,
        "inspection": inspection,
    }


def restore_backup(
    zip_path: Path,
    *,
    create_snapshot: bool = True,
    app_version: str = APP_VERSION,
) -> dict[str, Any]:
    """Safely restore vault from a backup archive with automatic rollback snapshot."""
    ensure_dirs()
    if not zip_path.exists():
        raise FileNotFoundError(f"Backup file not found: {zip_path}")

    # 1. Pre-validation and inspection
    inspection = inspect_backup(zip_path)
    if inspection["integrity_check"] != "ok":
        raise ValueError(f"Cannot restore corrupt backup. Integrity check reported: {inspection['integrity_check']}")

    # 2. Create automatic safety rollback snapshot if requested
    snapshot_info = None
    if create_snapshot and DB_PATH.exists():
        snapshot_info = create_backup(
            label=f"pre_restore_safety_snapshot_before_{zip_path.stem}",
            app_version=app_version,
        )

    # 3. Extract and restore into live vault
    with tempfile.TemporaryDirectory(prefix="fhh_restore_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        with zipfile.ZipFile(zip_path, "r") as zf:
            members = _validate_archive_members(zf)
            _extract_archive_members(zf, tmp_dir, members)

        restored_db_file = tmp_dir / "health.db"
        if not restored_db_file.exists():
            raise RuntimeError("Restored archive is missing health.db.")

        # Safe database restore using SQLite online backup API
        source_conn = sqlite3.connect(str(restored_db_file))
        dest_conn = db_connect()
        try:
            try:
                dest_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            source_conn.backup(dest_conn)
        finally:
            source_conn.close()
            dest_conn.close()

        # Run initialize on live DB to apply any migrations if restoring from older version
        init_db.initialize()

        # Restore medical files
        restored_med_dir = tmp_dir / "medical_files"
        restored_files_count = 0
        if restored_med_dir.exists() and restored_med_dir.is_dir():
            MEDICAL.mkdir(parents=True, exist_ok=True)
            for src in restored_med_dir.rglob("*"):
                if src.is_file():
                    rel = src.relative_to(restored_med_dir)
                    dst = MEDICAL / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    restored_files_count += 1

    updated_summary = get_live_vault_summary()

    return {
        "ok": True,
        "message": f"Successfully restored vault from {zip_path.name}",
        "restored_from": zip_path.name,
        "safety_snapshot": snapshot_info["name"] if snapshot_info else None,
        "restored_medical_files_count": restored_files_count,
        "vault_summary": updated_summary,
    }


def list_backups() -> list[dict[str, Any]]:
    """List all available vault backup archives with summary metadata."""
    ensure_dirs()
    backup_files = managed_backup_paths(BACKUPS)
    results: list[dict[str, Any]] = []

    for p in backup_files:
        size_mb = round(p.stat().st_size / 1024 / 1024, 2)
        mtime = datetime.fromtimestamp(p.stat().st_mtime)
        mtime_str = mtime.strftime("%Y-%m-%d %H:%M:%S")

        is_snapshot = p.name.startswith(SNAPSHOT_PREFIX)
        entry: dict[str, Any] = {
            "name": p.name,
            "path": str(p),
            "size_mb": size_mb,
            "size_bytes": p.stat().st_size,
            "modified_at": mtime_str,
            "is_snapshot": is_snapshot,
            "is_zip": p.suffix.lower() == ".zip",
        }

        if p.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(p, "r") as zf:
                    if "manifest.json" in zf.namelist():
                        m_raw = zf.read("manifest.json")
                        m = json.loads(m_raw.decode("utf-8"))
                        entry["has_manifest"] = True
                        entry["created_at"] = m.get("created_local") or m.get("created_at") or mtime_str
                        entry["app_version"] = m.get("app_version")
                        entry["label"] = m.get("label", "backup")
                        entry["summary"] = m.get("summary")
                    else:
                        entry["has_manifest"] = False
                        entry["created_at"] = mtime_str
                        entry["label"] = "legacy_backup"
            except Exception:
                entry["has_manifest"] = False
                entry["created_at"] = mtime_str
                entry["label"] = "unknown"
        else:
            entry["has_manifest"] = False
            entry["created_at"] = mtime_str
            entry["label"] = "legacy_db_snapshot"

        results.append(entry)

    results.sort(key=lambda x: x.get("created_at", x["modified_at"]), reverse=True)
    return results


def delete_backup(filename: str) -> bool:
    """Safely delete a backup file within the BACKUPS directory."""
    ensure_dirs()
    clean_name = Path(filename).name
    target = (BACKUPS / clean_name).resolve()
    try:
        target = contained_path(BACKUPS, target)
    except ValueError as exc:
        raise FileNotFoundError(f"Backup file not found: {filename}") from exc
    if not target.exists():
        raise FileNotFoundError(f"Backup file not found: {filename}")

    target.unlink()
    return True
