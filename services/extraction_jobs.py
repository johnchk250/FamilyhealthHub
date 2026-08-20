"""Durable snapshots for background document-analysis jobs."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from core.db import connect


PERSISTED_FIELDS = (
    "id", "ai_run_id", "document_id", "job_kind", "model", "status", "phase",
    "message", "completed", "total", "facts_found", "model_calls", "result_json",
    "error", "created_at", "updated_at",
)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _record(snapshot: dict[str, Any]) -> dict[str, Any]:
    job_id = int(snapshot.get("job_id") or snapshot.get("id") or snapshot.get("run_id"))
    result = snapshot.get("result")
    return {
        "id": job_id,
        "ai_run_id": int(snapshot.get("run_id") or snapshot.get("ai_run_id") or job_id),
        "document_id": snapshot.get("document_id"),
        "job_kind": snapshot.get("job_kind") or "structured_extraction",
        "model": snapshot.get("model"),
        "status": snapshot.get("status") or "queued",
        "phase": snapshot.get("phase"),
        "message": snapshot.get("message"),
        "completed": int(snapshot.get("completed") or 0),
        "total": int(snapshot.get("total") or 0),
        "facts_found": int(snapshot.get("facts_found") or 0),
        "model_calls": int(snapshot.get("model_calls") or 0),
        "result_json": json.dumps(result, ensure_ascii=False) if result is not None else None,
        "error": snapshot.get("error"),
        "created_at": snapshot.get("created_at") or _now(),
        "updated_at": snapshot.get("updated_at") or _now(),
    }


def save(snapshot: dict[str, Any], *, path: str | Path) -> None:
    record = _record(snapshot)
    values = tuple(record[field] for field in PERSISTED_FIELDS)
    connection = connect(path)
    try:
        connection.execute(
            f"""INSERT INTO extraction_jobs({','.join(PERSISTED_FIELDS)})
                VALUES({','.join('?' for _ in PERSISTED_FIELDS)})
                ON CONFLICT(id) DO UPDATE SET
                  ai_run_id=excluded.ai_run_id, document_id=excluded.document_id,
                  job_kind=excluded.job_kind, model=excluded.model, status=excluded.status,
                  phase=excluded.phase, message=excluded.message, completed=excluded.completed,
                  total=excluded.total, facts_found=excluded.facts_found,
                  model_calls=excluded.model_calls, result_json=excluded.result_json,
                  error=excluded.error, updated_at=excluded.updated_at""",
            values,
        )
        connection.commit()
    finally:
        connection.close()


def get(job_id: int, *, path: str | Path) -> dict[str, Any] | None:
    connection = connect(path)
    try:
        row = connection.execute("SELECT * FROM extraction_jobs WHERE id=?", (int(job_id),)).fetchone()
    finally:
        connection.close()
    if not row:
        return None
    item = dict(row)
    result_json = item.pop("result_json", None)
    try:
        item["result"] = json.loads(result_json) if result_json else None
    except json.JSONDecodeError:
        item["result"] = None
    item["job_id"] = item["id"]
    item["run_id"] = item.get("ai_run_id") or item["id"]
    return item


def reconcile_interrupted(*, path: str | Path) -> int:
    connection = connect(path)
    try:
        changed = connection.execute(
            """UPDATE extraction_jobs
               SET status='interrupted', phase='interrupted',
                   message='Interrupted by application restart', updated_at=?
               WHERE status IN ('queued','running')""",
            (_now(),),
        ).rowcount
        connection.commit()
        return changed
    finally:
        connection.close()
