from __future__ import annotations

import json
import os
from pathlib import Path

from storage import DATA_HOME

MANIFEST_NAME = "hub_inbox.json"
FORMAT_VERSION = 1


def manifest_path() -> Path:
    return Path(DATA_HOME) / MANIFEST_NAME


def empty_manifest() -> dict:
    return {"format_version": FORMAT_VERSION, "generated": None, "items": [], "ignored": []}


def normalize_rel(rel) -> str:
    return str(rel or "").replace("/", "\\")


def load_manifest() -> dict:
    p = manifest_path()
    if not p.exists():
        return empty_manifest()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty_manifest()
    if not isinstance(data, dict):
        return empty_manifest()
    raw_items = data.get("items") if isinstance(data.get("items"), list) else []
    raw_ignored = data.get("ignored") if isinstance(data.get("ignored"), list) else []
    items = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        rel = normalize_rel(it.get("rel"))
        path = str(it.get("path") or "")
        person = str(it.get("person") or "")
        if not rel or not path or not person:
            continue
        items.append({
            "rel": rel,
            "person": person,
            "path": path,
            "sha256": str(it.get("sha256") or ""),
            "size_mb": it.get("size_mb"),
        })
    ignored = sorted({normalize_rel(r) for r in raw_ignored if normalize_rel(r)})
    return {
        "format_version": FORMAT_VERSION,
        "generated": data.get("generated"),
        "items": items,
        "ignored": ignored,
    }


def save_manifest(manifest: dict) -> None:
    p = manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def ignore_rel(rel: str) -> list:
    m = load_manifest()
    r = normalize_rel(rel)
    if r and r not in m["ignored"]:
        m["ignored"] = sorted(m["ignored"] + [r])
        save_manifest(m)
    return m["ignored"]


def restore_rel(rel: str) -> list:
    m = load_manifest()
    r = normalize_rel(rel)
    if r in m["ignored"]:
        m["ignored"] = sorted(x for x in m["ignored"] if x != r)
        save_manifest(m)
    return m["ignored"]


def find_item(path: str) -> dict | None:
    try:
        target = Path(path).resolve()
    except OSError:
        return None
    for it in load_manifest()["items"]:
        try:
            if Path(it["path"]).resolve() == target:
                return it
        except OSError:
            continue
    return None


def remove_item(path: str) -> dict:
    m = load_manifest()
    try:
        target = Path(path).resolve()
    except OSError:
        return m
    m["items"] = [
        it for it in m["items"]
        if not _same_path(it["path"], target)
    ]
    save_manifest(m)
    return m


def _same_path(a: str, b: Path) -> bool:
    try:
        return Path(a).resolve() == b
    except OSError:
        return False
