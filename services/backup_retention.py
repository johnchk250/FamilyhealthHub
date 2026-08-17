from __future__ import annotations

from pathlib import Path


BACKUP_RETENTION_LIMIT = 5


def managed_backup_paths(backup_dir: Path) -> list[Path]:
    """Return only backup files managed by the application."""
    paths = [
        path
        for path in backup_dir.glob("*.zip")
        if path.is_file()
    ]
    paths.extend(
        path
        for path in backup_dir.glob("pre_schema_v*_health.db")
        if path.is_file()
    )
    paths.extend(
        path
        for path in backup_dir.glob("health.pre_*.db")
        if path.is_file()
    )
    return paths


def prune_backups(
    backup_dir: Path,
    keep: int = BACKUP_RETENTION_LIMIT,
) -> dict[str, list[str]]:
    """Keep the newest managed backup files and remove older copies safely."""
    if keep < 1:
        raise ValueError("Backup retention must keep at least one copy")

    paths = managed_backup_paths(backup_dir)
    paths.sort(key=lambda path: (path.stat().st_mtime_ns, path.name), reverse=True)
    deleted: list[str] = []
    errors: list[str] = []
    for path in paths[keep:]:
        try:
            path.unlink()
            deleted.append(path.name)
        except OSError as exc:
            errors.append(f"{path.name}: {exc}")
    return {"deleted": deleted, "errors": errors}
