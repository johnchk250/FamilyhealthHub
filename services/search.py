"""Typed, bounded search across the local health-record domains."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from core.db import connect

MAX_QUERY_CHARS = 200
MAX_RESULTS = 100
PER_DOMAIN_LIMIT = 25


def _fts_term(value: str) -> str:
    words = re.findall(r"[^\W_][\w-]{0,63}", value or "", flags=re.UNICODE)
    return " AND ".join('"' + word.replace('"', '') + '"' for word in words[:12])


def _snippet(value: Any, maximum: int = 240) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _within(date: str | None, date_from: str | None, date_to: str | None) -> bool:
    if not date:
        return not (date_from or date_to)
    return (not date_from or date >= date_from) and (not date_to or date <= date_to)


def _person_ids(raw: Any) -> list[int]:
    try:
        values = json.loads(raw or "[]")
        return [int(value) for value in values if str(value).isdigit()]
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def search(term: str, *, person_id: int | str | None = None, date_from: str | None = None,
           date_to: str | None = None, limit: int = 50, path: str | Path | None = None) -> list[dict[str, Any]]:
    term = (term or "").strip()[:MAX_QUERY_CHARS]
    if not term:
        return []
    requested_person = int(person_id) if str(person_id or "").isdigit() else None
    total_limit = max(1, min(int(limit), MAX_RESULTS))
    per_domain = min(PER_DOMAIN_LIMIT, total_limit)
    like = f"%{term}%"
    results: list[dict[str, Any]] = []
    connection = connect(path)
    try:
        domains = (
            ("person", """SELECT p.id,p.name title,p.overview detail,p.created_at date,
                         p.id person_id,p.name person_name,p.relation subtype
                         FROM persons p WHERE (p.name LIKE ? OR p.overview LIKE ? OR p.notes LIKE ?)""",
             (like, like, like), "person"),
            ("document", """SELECT d.id,d.title,COALESCE(d.notes,d.doc_type) detail,d.date,
                         d.primary_person_id person_id,p.name person_name,d.doc_type subtype
                         FROM documents d LEFT JOIN persons p ON p.id=d.primary_person_id
                         WHERE (d.title LIKE ? OR d.notes LIKE ? OR d.doctor LIKE ? OR d.facility LIKE ?)""",
             (like, like, like, like), "document"),
            ("condition", """SELECT c.id,c.name title,c.notes detail,c.onset_date date,c.person_id,
                         p.name person_name,c.status subtype FROM conditions c JOIN persons p ON p.id=c.person_id
                         WHERE (c.name LIKE ? OR c.notes LIKE ?)""", (like, like), "person"),
            ("medication", """SELECT m.id,m.name title,TRIM(COALESCE(m.strength,'')||' '||COALESCE(m.notes,'')) detail,
                         m.start_date date,m.person_id,p.name person_name,m.status subtype
                         FROM medications m JOIN persons p ON p.id=m.person_id
                         WHERE (m.name LIKE ? OR m.strength LIKE ? OR m.notes LIKE ? OR m.prescriber LIKE ?)""",
             (like, like, like, like), "person"),
            ("test", """SELECT t.id,t.name title,TRIM(COALESCE(t.result_value,'')||' '||COALESCE(t.unit,'')||' '||COALESCE(t.result_text,'')) detail,
                         t.test_date date,t.person_id,p.name person_name,t.status subtype
                         FROM tests t JOIN persons p ON p.id=t.person_id
                         WHERE (t.name LIKE ? OR t.result_value LIKE ? OR t.result_text LIKE ?)""",
             (like, like, like), "person"),
            ("visit", """SELECT v.id,COALESCE(NULLIF(v.reason,''),'Visit') title,
                         TRIM(COALESCE(v.findings,'')||' '||COALESCE(v.plan,'')||' '||COALESCE(v.doctor,'')||' '||COALESCE(v.facility,'')) detail,
                         v.visit_date date,v.person_id,p.name person_name,v.specialty subtype
                         FROM visits v JOIN persons p ON p.id=v.person_id
                         WHERE (v.reason LIKE ? OR v.findings LIKE ? OR v.plan LIKE ? OR v.doctor LIKE ? OR v.facility LIKE ?)""",
             (like, like, like, like, like), "person"),
            ("timeline", """SELECT t.id,t.title,t.summary detail,t.event_date date,t.person_id,
                         p.name person_name,t.event_type subtype FROM timeline t JOIN persons p ON p.id=t.person_id
                         WHERE (t.title LIKE ? OR t.summary LIKE ?)""", (like, like), "person"),
            ("action", """SELECT a.id,a.title,TRIM(COALESCE(a.reason,'')||' '||COALESCE(a.notes,'')) detail,
                         COALESCE(a.due_date,a.created_at) date,a.person_id,p.name person_name,a.status subtype
                         FROM actions a LEFT JOIN persons p ON p.id=a.person_id
                         WHERE (a.title LIKE ? OR a.reason LIKE ? OR a.notes LIKE ?)""", (like, like, like), "action"),
        )
        for kind, sql, parameters, route_kind in domains:
            args = list(parameters)
            outer_where = " WHERE person_id=?" if requested_person is not None else ""
            if requested_person is not None:
                args.append(requested_person)
            try:
                rows = connection.execute(
                    f"SELECT * FROM ({sql}){outer_where} ORDER BY COALESCE(date,'') DESC,id DESC LIMIT ?",
                    (*args, per_domain),
                ).fetchall()
            except Exception:
                continue
            for row in rows:
                item = dict(row)
                if not _within(item.get("date"), date_from, date_to):
                    continue
                item.update(type=kind, snippet=_snippet(item.pop("detail", "")),
                            route={"view": route_kind, "id": item["id"], "person_id": item.get("person_id")})
                results.append(item)

        fts_rows = []
        fts = _fts_term(term)
        if fts:
            try:
                fts_rows = connection.execute(
                    """SELECT dts.document_id id,d.title,d.date,d.primary_person_id person_id,
                              p.name person_name,d.doc_type subtype,
                              snippet(document_text_fts,0,'','', ' … ',32) detail
                       FROM document_text_fts
                       JOIN document_text_sources dts ON dts.id=document_text_fts.rowid
                       JOIN documents d ON d.id=dts.document_id
                       LEFT JOIN persons p ON p.id=d.primary_person_id
                       WHERE document_text_fts MATCH ? AND (? IS NULL OR d.primary_person_id=?)
                       ORDER BY rank LIMIT ?""", (fts, requested_person, requested_person, per_domain)).fetchall()
            except Exception:
                fts_rows = []
        if not fts_rows:
            try:
                fts_rows = connection.execute(
                    """SELECT dts.document_id id,d.title,d.date,d.primary_person_id person_id,
                              p.name person_name,d.doc_type subtype,substr(dts.content,1,800) detail
                       FROM document_text_sources dts JOIN documents d ON d.id=dts.document_id
                       LEFT JOIN persons p ON p.id=d.primary_person_id
                       WHERE dts.content LIKE ? AND (? IS NULL OR d.primary_person_id=?)
                       ORDER BY COALESCE(d.date,'') DESC,d.id DESC LIMIT ?""",
                    (like, requested_person, requested_person, per_domain)).fetchall()
            except Exception:
                fts_rows = []
        for row in fts_rows:
            item = dict(row)
            if _within(item.get("date"), date_from, date_to):
                item.update(type="document_text", snippet=_snippet(item.pop("detail", "")),
                            route={"view": "document", "id": item["id"]})
                results.append(item)

        for kind, table, content_column, date_column in (
            ("artifact", "generated_artifacts", "content", "created_at"),
            ("ai_session", "ai_sessions", "title", "updated_at"),
        ):
            try:
                rows = connection.execute(
                    f"SELECT id,title,{content_column} detail,{date_column} date,person_ids_json "
                    f"FROM {table} WHERE title LIKE ? OR {content_column} LIKE ? "
                    f"ORDER BY {date_column} DESC,id DESC LIMIT ?", (like, like, per_domain)).fetchall()
            except Exception:
                continue
            for row in rows:
                item = dict(row)
                ids = _person_ids(item.pop("person_ids_json", None))
                if requested_person is not None and requested_person not in ids:
                    continue
                if not _within(item.get("date"), date_from, date_to):
                    continue
                item.update(type=kind, person_id=ids[0] if len(ids) == 1 else None,
                            person_ids=ids, snippet=_snippet(item.pop("detail", "")),
                            route={"view": "ai", "id": item["id"]})
                results.append(item)
    finally:
        connection.close()

    results.sort(key=lambda item: (item.get("date") or "", item.get("type") or "", int(item.get("id") or 0)), reverse=True)
    return results[:total_limit]
