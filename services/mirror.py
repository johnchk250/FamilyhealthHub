from __future__ import annotations

import gc
import gzip
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional

import core.db
import init_db
from core.version import APP_VERSION
from storage import BACKUPS, DATA_HOME, DB_PATH, MEDICAL
from services.backup import (
    create_backup as create_zip_backup,
    get_live_vault_summary,
    sha256_file,
)

MAX_DB_REVISIONS = 2
# Minimum age (minutes) between consecutive DB revision slots.
# Auto-syncs that fire within this window still update the active
# mirror health.db but do NOT consume a revision history slot.
# This prevents a rapid editing session from burning all revision slots
# in seconds and wiping out older meaningful recovery points.
MIN_REVISION_AGE_MINUTES = 30
DEFAULT_INCLUDE_MEDICAL_FILES = False

_AUTO_SYNC_LOCK = threading.Lock()
_AUTO_SYNC_TIMER: Optional[threading.Timer] = None
_LAST_SYNC_RESULT: dict[str, Any] = {}


def safe_db_snapshot(src_db: Path, dst_db: Path):
    """Safely snapshots an active SQLite database to destination with WAL checkpointing."""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    live_conn = sqlite3.connect(str(src_db))
    try:
        try:
            live_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        dst_conn = sqlite3.connect(str(dst_db))
        try:
            live_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
    finally:
        live_conn.close()


def get_table_row_counts(db_file: Path) -> dict[str, int]:
    """Inspects row counts for primary tables in a sqlite database file."""
    counts = {}
    c = sqlite3.connect(str(db_file))
    try:
        c.row_factory = sqlite3.Row
        for tbl in ("persons", "documents", "medications", "tests", "conditions", "visits", "actions", "ai_providers"):
            try:
                row = c.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()
                counts[tbl] = row["c"] if row else 0
            except Exception:
                counts[tbl] = 0
    finally:
        c.close()
    return counts


def get_mirror_config() -> dict[str, Any]:
    """Retrieves mirror configuration from app_meta or returns defaults."""
    path = ""
    auto_sync = False
    last_synced = None
    include_medical_files = DEFAULT_INCLUDE_MEDICAL_FILES
    try:
        with core.db.transaction() as conn:
            rows = conn.execute(
                "SELECT key, value FROM app_meta WHERE key IN ("
                "'cloud_mirror_path', 'cloud_mirror_auto_sync', "
                "'cloud_mirror_last_synced', 'cloud_mirror_include_medical_files')"
            ).fetchall()
            for r in rows:
                if r["key"] == "cloud_mirror_path":
                    path = r["value"] or ""
                elif r["key"] == "cloud_mirror_auto_sync":
                    auto_sync = r["value"] in ("1", "true", "True", True)
                elif r["key"] == "cloud_mirror_last_synced":
                    last_synced = r["value"]
                elif r["key"] == "cloud_mirror_include_medical_files":
                    include_medical_files = r["value"] in ("1", "true", "True", True)
    except Exception:
        pass
    return {
        "path": path,
        "auto_sync": auto_sync,
        "last_synced": last_synced,
        "include_medical_files": include_medical_files,
    }


def set_mirror_config(
    path: Optional[str] = None,
    auto_sync: Optional[bool] = None,
    include_medical_files: Optional[bool] = None,
) -> dict[str, Any]:
    """Updates mirror configuration in app_meta and ensures directory is accessible."""
    cfg = get_mirror_config()
    new_path = path if path is not None else cfg["path"]
    new_auto_sync = auto_sync if auto_sync is not None else cfg["auto_sync"]
    new_include_medical = (
        bool(include_medical_files)
        if include_medical_files is not None
        else cfg["include_medical_files"]
    )

    new_path = str(new_path).strip()
    if new_path:
        p = Path(new_path).resolve()
        p.mkdir(parents=True, exist_ok=True)
        # Test write permission
        test_file = p / ".fhh_write_test"
        try:
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
        except Exception as e:
            raise ValueError(f"Cannot write to mirror folder: {e}")

    with core.db.transaction() as conn:
        conn.execute(
            "INSERT INTO app_meta(key, value) VALUES('cloud_mirror_path', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (new_path,),
        )
        conn.execute(
            "INSERT INTO app_meta(key, value) VALUES('cloud_mirror_auto_sync', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("1" if new_auto_sync else "0",),
        )
        conn.execute(
            "INSERT INTO app_meta(key, value) VALUES('cloud_mirror_include_medical_files', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("1" if new_include_medical else "0",),
        )
        conn.commit()

    return get_mirror_config()


def record_last_sync_time():
    now_iso = datetime.now().isoformat()
    try:
        with core.db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_meta(key, value) VALUES('cloud_mirror_last_synced', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (now_iso,),
            )
            conn.commit()
    except Exception:
        pass


def _iter_revision_files(rev_dir: Path) -> list[Path]:
    """Return both compressed (.db.gz) and legacy uncompressed (.db) revision files."""
    if not rev_dir.exists() or not rev_dir.is_dir():
        return []
    files = [
        p
        for p in rev_dir.iterdir()
        if p.is_file()
        and p.name.startswith("health_")
        and (p.name.endswith(".db.gz") or p.name.endswith(".db"))
    ]
    files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return files


@contextmanager
def _materialized_db_path(db_or_gz: Path) -> Iterator[Path]:
    """Yield a readable SQLite file path, decompressing .gz revisions into a temp dir."""
    if db_or_gz.name.endswith(".gz"):
        with tempfile.TemporaryDirectory(prefix="fhh_rev_") as td:
            out_path = Path(td) / "health.db"
            with gzip.open(db_or_gz, "rb") as src, open(out_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            yield out_path
    else:
        yield db_or_gz


def _write_compressed_revision(src_db: Path, dst_gz: Path) -> None:
    """Atomically gzip-compress src_db into dst_gz while preserving source mtime."""
    dst_gz.parent.mkdir(parents=True, exist_ok=True)
    tmp_gz = dst_gz.with_name(dst_gz.name + ".tmp")
    if tmp_gz.exists():
        tmp_gz.unlink(missing_ok=True)
    try:
        st = src_db.stat()
        with open(src_db, "rb") as src, gzip.open(tmp_gz, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst)
        os.utime(tmp_gz, (st.st_atime, st.st_mtime))
        tmp_gz.replace(dst_gz)
    except Exception:
        tmp_gz.unlink(missing_ok=True)
        raise


def list_db_revisions(mirror_dir: Path) -> list[dict[str, Any]]:
    """Lists the retained historical database snapshots in the mirror."""
    rev_dir = mirror_dir / "db_revisions"
    if not rev_dir.exists() or not rev_dir.is_dir():
        return []

    revisions = []
    for f in _iter_revision_files(rev_dir):
        try:
            size_mb = round(f.stat().st_size / (1024 * 1024), 2)
            mtime = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            # Parse record counts quickly (supports both .db.gz and legacy .db)
            counts = {}
            with _materialized_db_path(f) as db_path:
                c = sqlite3.connect(str(db_path))
                try:
                    c.row_factory = sqlite3.Row
                    for tbl in ("persons", "documents", "medications", "tests", "conditions", "visits"):
                        try:
                            row = c.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()
                            counts[tbl] = row["c"] if row else 0
                        except Exception:
                            counts[tbl] = 0
                finally:
                    c.close()
            revisions.append({
                "filename": f.name,
                "size_mb": size_mb,
                "compressed": f.name.endswith(".gz"),
                "created_at": mtime,
                "counts": counts,
            })
        except Exception:
            continue
    return revisions


def prune_db_revisions(mirror_dir: Path, keep: int = MAX_DB_REVISIONS):
    """Keeps strictly the newest `keep` database revisions in db_revisions/."""
    rev_dir = mirror_dir / "db_revisions"
    if not rev_dir.exists():
        return
    files = _iter_revision_files(rev_dir)
    for old_file in files[keep:]:
        try:
            old_file.unlink(missing_ok=True)
        except Exception:
            pass


def _should_rotate_revision(mirror_dir: Path, force: bool = False) -> bool:
    """
    Returns True only if a new DB revision slot should be created.

    A revision is created when at least one of these is true:
      - force=True (manual sync always rotates)
      - No revisions exist yet (first-ever rotation)
      - The newest existing revision is older than MIN_REVISION_AGE_MINUTES

    This prevents rapid auto-syncs within a short editing session from
    burning all revision slots in seconds, which would wipe meaningful
    older recovery points.
    """
    if force:
        return True
    rev_dir = mirror_dir / "db_revisions"
    if not rev_dir.exists():
        return True
    existing = _iter_revision_files(rev_dir)
    if not existing:
        return True
    newest_mtime = existing[0].stat().st_mtime
    age_minutes = (time.time() - newest_mtime) / 60.0
    return age_minutes >= MIN_REVISION_AGE_MINUTES


def sync_mirror(
    target_path: Optional[str] = None,
    force: bool = False,
    app_version: str = APP_VERSION,
    include_medical_files: Optional[bool] = None,
) -> dict[str, Any]:
    """
    Executes an incremental synchronization of the live vault to the configured mirror directory:
    1. Pre-sync SQLite integrity gate on live database.
    2. Anti-wipe negative delta check against existing mirror manifest.
    3. Rotation of previous mirror DB into db_revisions/ as compressed .db.gz (keeping strictly MAX_DB_REVISIONS).
    4. Two-phase atomic SQLite backup to health.db.tmp -> health.db.
    5. Optional non-destructive incremental copy of medical files (disabled by default in DB-only mode).
    6. Manifest generation and record of sync timestamp.
    """
    global _LAST_SYNC_RESULT
    cfg = get_mirror_config()
    chosen_path = target_path or cfg["path"]
    if not chosen_path:
        raise ValueError("No mirror folder path configured. Please specify a mirror directory.")
    mirror_medical = (
        bool(include_medical_files)
        if include_medical_files is not None
        else cfg["include_medical_files"]
    )

    mirror_dir = Path(chosen_path).resolve()
    mirror_dir.mkdir(parents=True, exist_ok=True)
    rev_dir = mirror_dir / "db_revisions"
    rev_dir.mkdir(parents=True, exist_ok=True)
    mirror_med_dir = mirror_dir / "medical_files"
    if mirror_medical:
        mirror_med_dir.mkdir(parents=True, exist_ok=True)

    # 1. Pre-Sync Integrity Gate on live DB
    if not DB_PATH.exists():
        raise FileNotFoundError("Live database not found.")
    
    conn = sqlite3.connect(str(DB_PATH))
    try:
        cursor = conn.cursor()
        integrity = cursor.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0].lower() != "ok":
            raise ValueError(f"Live database integrity check failed: {integrity[0] if integrity else 'unknown'}. Aborting sync.")
    finally:
        conn.close()

    live_summary = get_live_vault_summary()
    live_counts = live_summary["counts"]
    live_persons = live_counts.get("persons", 0)
    live_total_records = sum(live_counts.values())

    # 2. Anti-Wipe / Negative Delta Guard
    manifest_file = mirror_dir / "manifest.json"
    if manifest_file.exists() and not force:
        try:
            old_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            old_counts = old_manifest.get("database", {}).get("table_counts", {})
            old_persons = old_counts.get("persons", 0)
            old_total_records = sum(old_counts.values())

            # If mirror has data but live is empty or severely reduced (>50% drop)
            if old_persons > 0 and live_persons == 0:
                return {
                    "ok": False,
                    "regression_warning": True,
                    "reason": f"Data loss detected: Live vault has 0 patients while mirror backup has {old_persons} patients. Overwrite blocked.",
                    "live_counts": live_counts,
                    "mirror_counts": old_counts,
                }
            if old_total_records > 20 and live_total_records < (old_total_records * 0.5):
                return {
                    "ok": False,
                    "regression_warning": True,
                    "reason": f"Severe record reduction detected: Live vault has {live_total_records} records vs {old_total_records} in mirror backup. Overwrite blocked.",
                    "live_counts": live_counts,
                    "mirror_counts": old_counts,
                }
        except Exception:
            pass

    # 3. Compressed Database Revision Rotation (age-gated)
    # The active mirror health.db is ALWAYS updated (step 4 below).
    # A new revision slot is only consumed if the newest existing revision
    # is older than MIN_REVISION_AGE_MINUTES, so rapid auto-syncs within a
    # short editing session don't burn all slots in seconds.
    active_mirror_db = mirror_dir / "health.db"
    revision_created = False
    if active_mirror_db.exists() and active_mirror_db.stat().st_size > 0:
        if _should_rotate_revision(mirror_dir, force=force):
            now_ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            rev_target = rev_dir / f"health_{now_ts}.db.gz"
            try:
                _write_compressed_revision(active_mirror_db, rev_target)
                revision_created = True
            except Exception:
                pass
            prune_db_revisions(mirror_dir, keep=MAX_DB_REVISIONS)

    # 4. Two-Phase Atomic DB Snapshot
    tmp_db = mirror_dir / "health.db.tmp"
    if tmp_db.exists():
        tmp_db.unlink(missing_ok=True)

    safe_db_snapshot(DB_PATH, tmp_db)
    
    # Verify snapshot integrity
    chk_conn = sqlite3.connect(str(tmp_db))
    try:
        chk = chk_conn.execute("PRAGMA integrity_check").fetchone()
        if not chk or chk[0].lower() != "ok":
            tmp_db.unlink(missing_ok=True)
            raise ValueError("Created snapshot failed integrity check.")
    finally:
        chk_conn.close()

    # Move/Copy to active mirror DB
    try:
        tmp_db.replace(active_mirror_db)
    except Exception:
        shutil.copy2(tmp_db, active_mirror_db)
        tmp_db.unlink(missing_ok=True)

    # 5. Optional Non-Destructive Incremental Medical Files Synchronization
    files_synced = 0
    files_skipped = 0
    bytes_transferred = 0
    medical_inventory = []

    if mirror_medical and MEDICAL.exists():
        for root, _, files in os.walk(str(MEDICAL)):
            for f in files:
                src_path = Path(root) / f
                if not src_path.is_file():
                    continue
                rel = src_path.relative_to(MEDICAL)
                dst_path = mirror_med_dir / rel
                file_size = src_path.stat().st_size
                file_mtime = src_path.stat().st_mtime

                # Check if file already exists in mirror with matching size
                needs_copy = True
                if dst_path.exists() and dst_path.stat().st_size == file_size:
                    needs_copy = False
                    files_skipped += 1

                if needs_copy:
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, dst_path)
                    files_synced += 1
                    bytes_transferred += file_size

                medical_inventory.append({
                    "relative_path": str(rel).replace("\\", "/"),
                    "size_bytes": file_size,
                    "sha256": sha256_file(src_path),
                })

    # 6. Update Manifest & Revisions List
    db_sha256 = sha256_file(active_mirror_db)
    revisions = list_db_revisions(mirror_dir)
    now_iso = datetime.now().isoformat()

    manifest = {
        "format_version": "2.2",
        "backup_type": "folder_mirror" if mirror_medical else "db_only_mirror",
        "include_medical_files": mirror_medical,
        "app_version": app_version,
        "created_at": now_iso,
        "database": {
            "file": "health.db",
            "sha256": db_sha256,
            "size_bytes": active_mirror_db.stat().st_size,
            "table_counts": live_counts,
        },
        "db_revisions": revisions,
        "medical_files": medical_inventory,
        "summary": {
            "persons_count": live_counts.get("persons", 0),
            "documents_count": live_counts.get("documents", 0),
            "medications_count": live_counts.get("medications", 0),
            "tests_count": live_counts.get("tests", 0),
            "conditions_count": live_counts.get("conditions", 0),
            "visits_count": live_counts.get("visits", 0),
            "medical_files_count": len(medical_inventory),
            "medical_files_size_bytes": sum(m["size_bytes"] for m in medical_inventory),
            "db_size_bytes": active_mirror_db.stat().st_size,
        },
    }
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    record_last_sync_time()

    res = {
        "ok": True,
        "timestamp": now_iso,
        "mirror_path": str(mirror_dir),
        "files_synced": files_synced,
        "files_skipped": files_skipped,
        "bytes_transferred_mb": round(bytes_transferred / (1024 * 1024), 2),
        "db_size_mb": round(active_mirror_db.stat().st_size / (1024 * 1024), 2),
        "revisions_count": len(revisions),
        "revisions": revisions,
        "revision_created": revision_created,
        "summary": manifest["summary"],
    }
    _LAST_SYNC_RESULT = res
    return res



def inspect_mirror(mirror_path: Optional[str] = None, revision_file: Optional[str] = None) -> dict[str, Any]:
    """Inspects the mirror folder or a specific historical database revision."""
    cfg = get_mirror_config()
    chosen_path = mirror_path or cfg["path"]
    if not chosen_path:
        raise ValueError("No mirror folder path configured.")

    mirror_dir = Path(chosen_path).resolve()
    if not mirror_dir.exists():
        raise FileNotFoundError(f"Mirror directory does not exist: {mirror_dir}")

    target_db = mirror_dir / "health.db"
    is_revision = False
    if revision_file:
        rev_db = mirror_dir / "db_revisions" / Path(revision_file).name
        if rev_db.exists():
            target_db = rev_db
            is_revision = True
        else:
            raise FileNotFoundError(f"Revision file not found: {revision_file}")

    if not target_db.exists():
        raise FileNotFoundError("Mirrored database file not found in directory.")

    # Check integrity (supports compressed .db.gz revisions transparently)
    with _materialized_db_path(target_db) as readable_db:
        conn = sqlite3.connect(str(readable_db))
        try:
            chk = conn.execute("PRAGMA integrity_check").fetchone()
            integrity = chk[0] if chk else "failed"
        finally:
            conn.close()
        db_counts = get_table_row_counts(readable_db)
    revisions = list_db_revisions(mirror_dir)
    live_summary = get_live_vault_summary()

    # Count medical files in mirror
    med_dir = mirror_dir / "medical_files"
    med_files_count = 0
    med_files_size = 0
    if med_dir.exists():
        for root, _, files in os.walk(str(med_dir)):
            for f in files:
                p = Path(root) / f
                if p.is_file():
                    med_files_count += 1
                    med_files_size += p.stat().st_size

    manifest_file = mirror_dir / "manifest.json"
    manifest_data = {}
    if manifest_file.exists():
        try:
            manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    return {
        "ok": True,
        "mirror_path": str(mirror_dir),
        "target_db": target_db.name,
        "is_revision": is_revision,
        "integrity_check": integrity,
        "created_at": datetime.fromtimestamp(target_db.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "db_size_mb": round(target_db.stat().st_size / (1024 * 1024), 2),
        "backup_summary": {
            "persons_count": db_counts.get("persons", 0),
            "documents_count": db_counts.get("documents", 0),
            "medications_count": db_counts.get("medications", 0),
            "tests_count": db_counts.get("tests", 0),
            "conditions_count": db_counts.get("conditions", 0),
            "visits_count": db_counts.get("visits", 0),
            "medical_files_count": med_files_count,
            "medical_files_size_mb": round(med_files_size / (1024 * 1024), 2),
            "db_size_mb": round(target_db.stat().st_size / (1024 * 1024), 2),
        },
        "live_summary": live_summary,
        "revisions": revisions,
    }


def restore_from_mirror(
    mirror_path: Optional[str] = None,
    revision_file: Optional[str] = None,
    create_snapshot: bool = True,
    app_version: str = APP_VERSION,
) -> dict[str, Any]:
    """
    Safely restores the live health vault from the mirror folder or a specific historical database revision:
    1. Pre-validates integrity of the source database in the mirror.
    2. Automatically creates a timestamped rollback snapshot of the live vault first.
    3. Restores database pages cleanly via SQLite backup API.
    4. Restores medical files.
    5. Initializes schema via init_db.initialize().
    """
    cfg = get_mirror_config()
    chosen_path = mirror_path or cfg["path"]
    if not chosen_path:
        raise ValueError("No mirror folder path configured.")

    mirror_dir = Path(chosen_path).resolve()
    if not mirror_dir.exists():
        raise FileNotFoundError(f"Mirror directory does not exist: {mirror_dir}")

    target_db = mirror_dir / "health.db"
    if revision_file:
        rev_db = mirror_dir / "db_revisions" / Path(revision_file).name
        if rev_db.exists():
            target_db = rev_db
        else:
            raise FileNotFoundError(f"Revision file not found: {revision_file}")

    if not target_db.exists() or target_db.stat().st_size == 0:
        raise FileNotFoundError("Source database in mirror does not exist or is empty.")

    # 1. Pre-validation & 2. Safety Rollback Snapshot & 3. Restore Database via SQLite backup API
    with _materialized_db_path(target_db) as readable_db:
        conn = sqlite3.connect(str(readable_db))
        try:
            chk = conn.execute("PRAGMA integrity_check").fetchone()
            if not chk or chk[0].lower() != "ok":
                raise ValueError(f"Source database integrity check failed: {chk[0] if chk else 'unknown'}")
        finally:
            conn.close()

        # 2. Safety Rollback Snapshot
        safety_snapshot_name = None
        if create_snapshot and DB_PATH.exists() and DB_PATH.stat().st_size > 0:
            snap_res = create_zip_backup(label="pre_restore_snapshot", app_version=app_version)
            safety_snapshot_name = snap_res.get("name")

        # 3. Restore Database via SQLite backup API
        src_conn = sqlite3.connect(str(readable_db))
        try:
            dst_conn = sqlite3.connect(str(DB_PATH))
            try:
                src_conn.backup(dst_conn)
                dst_conn.commit()
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

    # 4. Restore Medical Files
    mirror_med_dir = mirror_dir / "medical_files"
    restored_files_count = 0
    if mirror_med_dir.exists():
        MEDICAL.mkdir(parents=True, exist_ok=True)
        for root, _, files in os.walk(str(mirror_med_dir)):
            for f in files:
                src_file = Path(root) / f
                if not src_file.is_file():
                    continue
                rel = src_file.relative_to(mirror_med_dir)
                dst_file = MEDICAL / rel
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
                restored_files_count += 1

    # 5. Schema Migration / Initialization
    init_db.initialize()

    return {
        "ok": True,
        "restored_from": target_db.name,
        "is_revision": bool(revision_file),
        "safety_snapshot": safety_snapshot_name,
        "restored_medical_files_count": restored_files_count,
        "live_summary": get_live_vault_summary(),
    }


def get_mirror_status() -> dict[str, Any]:
    """Returns full mirror status, connectivity, auto-sync setting, and revision list."""
    cfg = get_mirror_config()
    path_str = cfg["path"]
    is_configured = bool(path_str)
    exists = False
    is_writable = False
    revisions = []
    summary = {}
    last_synced = cfg.get("last_synced")

    if is_configured:
        p = Path(path_str).resolve()
        exists = p.exists() and p.is_dir()
        if exists:
            # Check write permission
            try:
                tf = p / ".fhh_status_test"
                tf.write_text("ok", encoding="utf-8")
                tf.unlink(missing_ok=True)
                is_writable = True
            except Exception:
                is_writable = False
            
            revisions = list_db_revisions(p)
            manifest_file = p / "manifest.json"
            if manifest_file.exists():
                try:
                    m = json.loads(manifest_file.read_text(encoding="utf-8"))
                    summary = m.get("summary", {})
                except Exception:
                    pass

    # healthy = configured + folder exists + writable + at least one sync has run (manifest present)
    has_manifest = bool(is_configured and exists and (Path(path_str).resolve() / "manifest.json").exists())
    healthy = is_configured and exists and is_writable and has_manifest

    # Surface last sync time and stats for the UI strip
    last_sync_at = None
    last_sync_stats = None
    if has_manifest:
        last_sync_at = summary.get("synced_at") or cfg.get("last_synced")
    if _LAST_SYNC_RESULT and _LAST_SYNC_RESULT.get("ok"):
        r = _LAST_SYNC_RESULT
        last_sync_stats = {
            "files_copied": r.get("files_synced", 0),
            "db_updated": True,
            "total_files": r.get("files_synced", 0) + r.get("files_skipped", 0),
        }
        last_sync_at = last_sync_at or r.get("timestamp")

    return {
        "configured": is_configured,
        "path": path_str,
        "exists": exists,
        "writable": is_writable,
        "healthy": healthy,
        "auto_sync": cfg["auto_sync"],
        "include_medical_files": cfg["include_medical_files"],
        "last_synced": cfg.get("last_synced"),
        "last_sync_at": last_sync_at,
        "last_sync_stats": last_sync_stats,
        "revisions": revisions,
        "summary": summary,
        "max_revisions": MAX_DB_REVISIONS,
        "last_sync_result": _LAST_SYNC_RESULT,
    }


def trigger_auto_sync(debounce_seconds: float = 2.0):
    """
    Triggers a debounced background auto-sync if auto_sync is enabled and path is configured.
    Runs asynchronously so live HTTP requests are never blocked.
    """
    global _AUTO_SYNC_TIMER
    cfg = get_mirror_config()
    if not cfg["auto_sync"] or not cfg["path"]:
        return

    with _AUTO_SYNC_LOCK:
        if _AUTO_SYNC_TIMER is not None:
            _AUTO_SYNC_TIMER.cancel()

        def _do_sync():
            try:
                sync_mirror(force=False)
            except Exception as e:
                print(f"[Auto-Sync Warning] Background sync failed: {e}")

        _AUTO_SYNC_TIMER = threading.Timer(debounce_seconds, _do_sync)
        _AUTO_SYNC_TIMER.daemon = True
        _AUTO_SYNC_TIMER.start()
