"""Small security primitives shared by the HTTP composition layer and services."""
from __future__ import annotations
import hmac
import os
import secrets
from http.cookies import SimpleCookie
from pathlib import Path

DEFAULT_JSON_LIMIT = 2 * 1024 * 1024
DEFAULT_DOCUMENT_LIMIT = 64 * 1024 * 1024
DEFAULT_BACKUP_LIMIT = 256 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 10000
MAX_ARCHIVE_MEMBER_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_TOTAL_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_RATIO = 200


def _bounded(name: str, default: int, ceiling: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(1, min(value, ceiling))


def request_limits() -> dict[str, int]:
    return {
        "json": _bounded("FHH_JSON_LIMIT", DEFAULT_JSON_LIMIT, 16 * 1024 * 1024),
        "document": _bounded("FHH_DOCUMENT_LIMIT", DEFAULT_DOCUMENT_LIMIT, 512 * 1024 * 1024),
        "backup": _bounded("FHH_BACKUP_LIMIT", DEFAULT_BACKUP_LIMIT, 1024 * 1024 * 1024),
    }


def new_capability() -> str:
    return secrets.token_urlsafe(32)


def valid_capability(expected: str, supplied: str | None) -> bool:
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))


def cookie_value(header: str | None, name: str = "fhh_session") -> str | None:
    if not header:
        return None
    try:
        c = SimpleCookie()
        c.load(header)
        return c[name].value if name in c else None
    except Exception:
        return None


def contained_path(root: str | Path, candidate: str | Path) -> Path:
    root_path = Path(root).resolve()
    target = Path(candidate).resolve()
    try:
        target.relative_to(root_path)
    except ValueError as exc:
        raise ValueError("Path is outside the allowed root") from exc
    return target


def request_id() -> str:
    return secrets.token_hex(8)
