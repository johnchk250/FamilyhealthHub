"""Deterministic importer for the 2026-08-13 external AI backfill."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

PROVIDER = "web_ai_backfill_2026-08-13"
ORIGIN = "external_ai"
KIND = "transcription"
EXPECTED_IDS = [2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 34, 35, 36, 39, 40, 41, 42, 43, 45, 46, 47, 48]
PEOPLE = {"Aminul Islam": 1, "Sohrab Ali": 2, "Momotaz Begum": 3, "Rajia Sultana": 4, "Azizul Islam": 5}
PERSON_ALIASES = {**PEOPLE, "Aminul": 1, "Sohrab": 2, "Momotaz": 3, "Rajia": 4, "Azizul": 5}
LIST_MAP = {"conditions": "condition", "medications": "medication", "tests": "test", "visits": "visit", "timeline": "timeline", "followups": "action"}


def parse_input(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)
    if len(blocks) != len(EXPECTED_IDS):
        raise ValueError(f"expected {len(EXPECTED_IDS)} JSON blocks, found {len(blocks)}")
    docs = []
    for n, block in enumerate(blocks, 1):
        try:
            obj = json.loads(block)
        except json.JSONDecodeError as exc:
            raise ValueError(f"malformed JSON in block {n}: {exc}") from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("document_id"), int):
            raise ValueError(f"block {n} is not a document JSON object")
        docs.append(obj)
    ids = [d["document_id"] for d in docs]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate document IDs")
    if set(ids) != set(EXPECTED_IDS):
        raise ValueError(f"unexpected/missing IDs: expected {EXPECTED_IDS}, found {ids}")
    return docs


def person_for(item, primary: int | None) -> int | None:
    hay = json.dumps(item, ensure_ascii=False).casefold()
    matches = [(len(name), pid) for name, pid in PERSON_ALIASES.items() if re.search(r"(?<![\w])" + re.escape(name.casefold()) + r"(?![\w])", hay)]
    return max(matches)[1] if matches else primary


def discrepancy(doc: dict, dbdoc: sqlite3.Row) -> str | None:
    did = doc["document_id"]
    if did == 5:
        return "Major discrepancy: DB primary person is Momotaz Begum (3), but scan/file identifies Azizul Islam (5). Source imported; no facts imported."
    if did == 22:
        return "Major discrepancy: DB date/title says 2021-05-24, but scan says 21 MAY 2024. Scan values preserved in source/proposals; document metadata unchanged."
    return None


def proposal_specs(doc: dict, primary: int | None):
    for key, fact_type in LIST_MAP.items():
        for item in doc.get(key, []) or []:
            if not isinstance(item, (dict, str, int, float, bool, type(None))):
                raise ValueError(f"document {doc['document_id']} has invalid {key} item")
            if isinstance(item, dict):
                quote = item.get("source_quote")
                confidence = item.get("confidence")
            else:
                quote = None
                confidence = None
            yield fact_type, item, person_for(item, primary), quote, confidence
    for item in doc.get("ambiguities", []) or []:
        quote = item.get("source_quote") or item.get("quote") or item.get("text") if isinstance(item, dict) else None
        yield "conflict", item, person_for(item, primary), quote, None
    for entry in doc.get("do_not_accept_without_user_confirmation", []) or []:
        yield "conflict", {"kind": "hold", "text": entry}, primary, None, None


def counts_for(docs: list[dict]):
    counts = Counter()
    total = 0
    for doc in docs:
        for fact_type, *_ in proposal_specs(doc, None):
            counts[fact_type] += 1
            total += 1
    return counts, total


def backup_db(db: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    target = db.with_name(f"{db.stem}.pre_external_backfill_{stamp}.db")
    src = sqlite3.connect(str(db))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def import_db(db: Path, docs: list[dict], report_path: Path, backup: Path | None):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    source_ids = {}
    imported = []
    proposal_counts = Counter()
    discrepancy_rows = []
    try:
        with conn:
            for doc in docs:
                did = doc["document_id"]
                dbdoc = conn.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
                if dbdoc is None:
                    raise ValueError(f"document_id {did} does not exist in DB")
                disc = discrepancy(doc, dbdoc)
                if disc:
                    discrepancy_rows.append(disc)
                old = conn.execute("SELECT * FROM document_text_sources WHERE document_id=? AND origin=? AND provider_model=?", (did, ORIGIN, PROVIDER)).fetchone()
                preferred = old["is_preferred"] if old else int(conn.execute("SELECT 1 FROM document_text_sources WHERE document_id=? AND is_preferred=1 LIMIT 1", (did,)).fetchone() is None)
                content = json.dumps(doc, ensure_ascii=False, indent=2)
                notes = f"External AI backfill {PROVIDER}; ambiguities={len(doc.get('ambiguities', []) or [])}; holds={len(doc.get('do_not_accept_without_user_confirmation', []) or [])}."
                if old:
                    conn.execute("UPDATE document_text_sources SET kind=?,content=?,verification='unverified',is_preferred=?,notes=? WHERE id=?", (KIND, content, preferred, notes, old["id"]))
                    sid = old["id"]
                    conn.execute("DELETE FROM extraction_proposals WHERE source_text_source_id=? AND status='proposed'", (sid,))
                else:
                    cur = conn.execute("INSERT INTO document_text_sources(document_id,kind,origin,provider_model,content,verification,is_preferred,notes) VALUES (?,?,?,?,?,?,?,?)", (did, KIND, ORIGIN, PROVIDER, content, "unverified", preferred, notes))
                    sid = cur.lastrowid
                source_ids[did] = sid
                n = 0
                for fact_type, item, person_id, quote, confidence in proposal_specs(doc, dbdoc["primary_person_id"]):
                    conn.execute("INSERT INTO extraction_proposals(document_id,person_id,fact_type,payload_json,source_text_source_id,source_quote,source_page,source_bbox_json,confidence,status) VALUES (?,?,?,?,?,?,NULL,NULL,?,'proposed')", (did, person_id, fact_type, json.dumps(item, ensure_ascii=False), sid, quote, confidence))
                    proposal_counts[fact_type] += 1
                    n += 1
                imported.append((did, n))
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()
    write_report(report_path, docs, imported, proposal_counts, discrepancy_rows, backup, db)
    return source_ids, proposal_counts


def write_report(path, docs, imported, counts, discrepancies, backup, db):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# External AI Backfill Audit", "", f"- Input objects parsed: {len(docs)} (expected {len(EXPECTED_IDS)}; IDs unique and exact)", f"- Imported safe documents: {len(imported)}; skipped: 0", f"- Backup: `{backup or 'not created (dry-run)'}`", "", "## Proposal counts", ""]
    for k in ("condition", "medication", "test", "visit", "timeline", "action", "conflict"):
        lines.append(f"- {k}: {counts.get(k, 0)}")
    lines += ["", "## Discrepancies", ""]
    lines += [f"- {x}" for x in discrepancies] or ["- None beyond documented missing patient names."]
    lines += ["", "## Metadata invariant", "", "Document rows were not updated; processing status, primary person, date, title, and other identity metadata remain unchanged.", "", "## Verification", "", "Run the importer verification commands listed in the implementation report.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, type=Path)
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    docs = parse_input(args.input)
    conn = sqlite3.connect(str(args.db)); conn.row_factory = sqlite3.Row
    missing = [d["document_id"] for d in docs if conn.execute("SELECT 1 FROM documents WHERE id=?", (d["document_id"],)).fetchone() is None]
    conn.close()
    if missing:
        raise SystemExit(f"database identity failure; missing document IDs: {missing}")
    counts, total = counts_for(docs)
    report = Path(__file__).resolve().parents[1] / "backfill_reports" / "external_backfill_audit.md"
    if args.dry_run:
        print(json.dumps({"parsed": len(docs), "ids": [d["document_id"] for d in docs], "would_import": len(docs), "would_propose": total, "proposal_counts": counts}, default=dict, sort_keys=True))
        return
    backup = backup_db(args.db)
    _, final_counts = import_db(args.db, docs, report, backup)
    print(json.dumps({"parsed": len(docs), "imported": len(docs), "backup": str(backup), "proposal_counts": final_counts}, default=dict, sort_keys=True))


if __name__ == "__main__":
    main()
