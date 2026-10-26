from __future__ import annotations

import os
import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


def resource_base() -> Path:
    if getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


APP_BASE = resource_base()
SOURCE_BASE = Path(__file__).resolve().parent


def default_data_home() -> Path:
    explicit = os.environ.get("FHH_DATA_HOME")
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.environ.get("FHH_PORTABLE") == "1":
        return SOURCE_BASE / "user_data"
    system = platform.system()
    if system == "Windows":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return root / "FamilyHealthHub"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "FamilyHealthHub"
    root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return root / "FamilyHealthHub"


DATA_HOME = default_data_home()
DB_PATH = DATA_HOME / "health.db"
MEDICAL = DATA_HOME / "medical_files"
BACKUPS = DATA_HOME / "backups"
EXPORTS = DATA_HOME / "exports"
AI_LOGS = DATA_HOME / "ai_logs"
TEMP = DATA_HOME / "temp"
STATIC = APP_BASE / "static"


@dataclass(frozen=True)
class StorageConfig:
    """Resolved storage paths for one application process.

    Set ``FHH_DATA_HOME`` before importing application modules to select an
    isolated vault, then pass this object through startup so initialization is
    explicit rather than an import side effect.
    """

    data_home: Path
    db_path: Path
    medical: Path
    backups: Path
    exports: Path
    ai_logs: Path
    temp: Path
    static: Path


def current_storage_config() -> StorageConfig:
    return StorageConfig(DATA_HOME, DB_PATH, MEDICAL, BACKUPS, EXPORTS, AI_LOGS, TEMP, STATIC)


def ensure_dirs(config: StorageConfig | None = None) -> None:
    config = config or current_storage_config()
    for p in (config.data_home, config.medical, config.backups, config.exports, config.ai_logs, config.temp):
        p.mkdir(parents=True, exist_ok=True)


def migrate_legacy_storage() -> list[str]:
    """Copy v1-style data beside the source into app data on first run.

    The original files are deliberately left untouched.
    """
    ensure_dirs()
    notes: list[str] = []
    legacy_db = SOURCE_BASE / "data" / "health.db"
    legacy_med = SOURCE_BASE / "medical_files"
    if not DB_PATH.exists() and legacy_db.exists():
        shutil.copy2(legacy_db, DB_PATH)
        notes.append(f"Copied legacy database to {DB_PATH}")
    if legacy_med.exists() and legacy_med.is_dir():
        copied = 0
        for src in legacy_med.rglob("*"):
            if not src.is_file():
                continue
            rel = src.relative_to(legacy_med)
            dst = MEDICAL / rel
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied += 1
        if copied:
            notes.append(f"Copied {copied} legacy medical files")
    return notes
