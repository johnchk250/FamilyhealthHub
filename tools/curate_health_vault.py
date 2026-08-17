"""Conservative, deterministic FamilyHealthHub vault curation.

The default is a dry-run.  Only explicitly allow-listed semantic mappings are
used; proposals, source text, documents, people, and AI audit history are not
deleted or rewritten.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from lifecycle import ACTION, CONDITION, MEDICATION
DEFAULT_DB = Path(r"C:\Users\EO005119\AppData\Local\FamilyHealthHub\health.db")
BACKUP_SOURCE = Path(r"C:\Users\EO005119\AppData\Local\FamilyHealthHub\health.before_full_curation_20260814_013434_063938.db")
DEFAULT_REPORT = ROOT / "curation_reports" / "pre_curation_analysis.md"

# These are intentionally explicit.  IDs are from the inspected live vault.
CONDITION_GROUPS = [
    # key, member ids, explicit survivor, canonical name, lifecycle status
    ("sohrab_htn", [27, 28], 27, "Hypertension", "reported"),
    ("sohrab_gad", [26, 29], 26, "Generalized anxiety disorder (GAD)", "reported"),
    ("sohrab_pud", [25, 30], 25, "Peptic ulcer disease (PUD)", "reported"),
    ("sohrab_oral_ulcer", [12, 13], 13, "Aphthous oral ulcer", "historical"),
    ("momotaz_anxiety", [11, 37], 37, "Anxiety with sleep disturbance", "reported"),
    ("momotaz_asthma", [7, 33], 33, "Bronchial asthma", "reported"),
    ("momotaz_fatty_liver", [8, 32], 32, "Mild fatty liver change", "reported"),
    ("rajia_adhesion", [5, 24], 24, "Left peri-tubal adhesion", "active"),
    # Serial 2025 ovarian findings form one history item. The distinct 23 Jul
    # 2026 left and right findings remain separate current problem-list rows.
    ("rajia_ovarian_history", [2, 15, 16, 17, 18, 19, 20, 21], 21,
     "Bilateral ovarian endometrioma (chocolate cyst) history", "active"),
    ("rajia_left_2026", [3, 54], 54, "Left ovarian cysts / endometrioma (23 Jul 2026)", "active"),
    ("rajia_right_2026", [4, 53], 53, "Right hemorrhagic ovarian cyst (23 Jul 2026)", "active"),
]

# These are complaints/examination snippets, not longitudinal diagnoses.
# Their accepted proposal/source and visit/timeline evidence remain intact.
SYMPTOM_CONDITION_IDS = [31, 36, 38, 41, 42, 43, 44, 45, 46, 48, 49, 50, 51, 52]

EXPLICIT_TEST_DUPLICATES = {1: 21, 2: 19, 5: 24, 6: 37, 7: 17, 8: 25}
EXPLICIT_VISIT_DUPLICATES = {1: 38, 2: 34, 3: 21}
EXPLICIT_TIMELINE_DUPLICATES = {
    1: 59, 3: 60, 4: 32, 5: 61, 6: 63, 7: 66, 9: 36,
    11: 70, 12: 71, 13: 33, 14: 37, 15: 51, 19: 52,
}
EXPLICIT_ACTION_DUPLICATES = {28: 23, 29: 24, 30: 25}

# Plans whose completion is directly represented by accepted canonical tests.
FULFILLED_ACTIONS = {
    6: "Repeat semen analysis completed on 2026-06-07 (TEST-25).",
    20: "Fertility work-up components are represented by accepted tests, including urine R/M/E, TSH, glucose, hemoglobin, pelvic imaging and partner semen analysis.",
    21: "Subsequent TVS/folliculometry results are present (including TEST-37).",
    22: "Subsequent day-13 TVS/folliculometry results are present.",
    23: "Partner semen analysis completed on 2026-06-07 (TEST-25).",
    24: "TVS, AMH and hemoglobin results are present (TEST-3, TEST-4 and TEST-37).",
    25: "Hysterosalpingography completed on 2026-06-07 (TEST-24).",
    26: "Subsequent TVS/folliculometry completed on 2026-07-23 (TEST-37).",
}

PERSON_OVERVIEWS = {
    1: "Archive includes screening, dermatology and dental care plus partner fertility testing. Semen analysis changed from pyospermia reported in Feb 2025 to normozoospermia in Jun 2026. Dental extraction/scaling completion is not yet confirmed.",
    2: "Documented history includes hypertension, generalized anxiety disorder and peptic ulcer disease. The latest uploaded prescription (2 Jun 2025) records a historical aphthous oral ulcer; no current medication list is confirmed.",
    3: "Documented history includes hypertension, bronchial asthma, anxiety with sleep disturbance, GERD and mild fatty liver change. May 2026 records describe pneumonia/left pleural effusion and normocytic anemia; June records include normal upper-GI endoscopy and normal 2D echocardiography. Current medicines remain partly uncertain.",
    4: "Active fertility record: primary infertility, ovarian endometrioma/chocolate-cyst history and left peri-tubal adhesion with both tubes patent. July 2026 TVS documents distinct left ovarian cysts and a right hemorrhagic cyst; stimulation was stopped and a 3-month dinogest course with repeat TVS was planned.",
    5: "No patient medical record is assigned to Azizul. Earlier medicines/visits bearing doctor Azizul's name were corrected to the patients named on their source documents.",
}

STATUS_ORDER = {"documented": 0, "user_asserted": 0, "ai_derived": 1, "summary_derived": 1}
DATE_FIELDS = {"documents": "date", "conditions": "onset_date", "visits": "visit_date", "medications": "start_date", "tests": "test_date", "actions": "due_date", "timeline": "event_date"}


def norm(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()


def date_iso(value: str | None) -> str | None:
    if not value:
        return value
    s = str(value).strip()
    trans = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
    s = s.translate(trans)
    for fmt in (
        "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y",
        "%d/%m/%y", "%d.%m.%y", "%d-%m-%y",
        "%d %b %Y", "%d %B %Y", "%d %b %y", "%d %B %y",
        "%d-%b-%Y", "%d-%B-%Y", "%d-%b-%y", "%d-%B-%y",
        "%d-%m-%Y %I:%M:%S %p",
    ):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    # A four-digit year is required for ambiguous slash/dot dates.
    return value


def conn_for(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(path))
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def counts(c: sqlite3.Connection) -> dict[str, int]:
    tables = ["persons", "documents", "document_text_sources", "episodes", "conditions", "visits", "medications", "tests", "actions", "timeline", "extraction_proposals", "ai_runs", "ai_sessions", "ai_messages"]
    return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}


def schema_columns(c: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}


def proposal_counts(c: sqlite3.Connection) -> dict[str, int]:
    return {f"{r['fact_type']}:{r['status']}": r["n"] for r in c.execute("SELECT fact_type,status,COUNT(*) n FROM extraction_proposals GROUP BY fact_type,status ORDER BY fact_type,status")}


def provenance(row: sqlite3.Row) -> tuple[int, int, int]:
    keys = row.keys()
    linked = row["source_text_source_id"] if "source_text_source_id" in keys else row["source_document_id"] if "source_document_id" in keys else None
    return (0 if linked else 1, STATUS_ORDER.get(row["verification"], 2), row["id"])


def append_note(old: str | None, text: str) -> str:
    return (old + "\n" if old else "") + text


def append_note_once(old: str | None, text: str) -> str:
    if old and text in old:
        return old
    return append_note(old, text)


def update_row(c: sqlite3.Connection, table: str, row_id: int, changes: dict, plan: dict, why: str) -> None:
    row = c.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()
    if not row:
        return
    actual = {key: value for key, value in changes.items() if row[key] != value}
    if not actual:
        return
    setters = ",".join(f"{key}=?" for key in actual)
    c.execute(f"UPDATE {table} SET {setters} WHERE id=?", (*actual.values(), row_id))
    plan["updates"][table].append((row_id, why))


def delete_explicit(c: sqlite3.Connection, table: str, row_id: int, survivor_id: int | None, plan: dict, why: str) -> None:
    if not c.execute(f"SELECT 1 FROM {table} WHERE id=?", (row_id,)).fetchone():
        return
    c.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
    suffix = f"; survivor {survivor_id}" if survivor_id else ""
    plan["deletions"][table].append((row_id, why + suffix))


def canonical_condition(c: sqlite3.Connection, plan: dict) -> None:
    for key, ids, survivor_id, name, status in CONDITION_GROUPS:
        status = CONDITION.normalize(status)
        rows = [c.execute("SELECT * FROM conditions WHERE id=?", (i,)).fetchone() for i in ids]
        rows = [r for r in rows if r]
        if not rows:
            continue
        survivor = next((r for r in rows if r["id"] == survivor_id), min(rows, key=provenance))
        all_sources = sorted({x for r in rows for x in (r["source_document_id"],) if x is not None})
        source_texts = sorted({x for r in rows for x in (r["source_text_source_id"],) if x is not None})
        note_text = "Consolidated aliases/serial findings. Supporting source documents: " + ", ".join(f"DOC-{x}" for x in all_sources) + "."
        if source_texts:
            note_text += " Supporting source-text IDs: " + ", ".join(map(str, source_texts)) + "."
        notes = survivor["notes"] if survivor["notes"] and "Consolidated aliases/serial findings." in survivor["notes"] else append_note(survivor["notes"], note_text)
        onset_values = [date_iso(r["onset_date"]) for r in rows if date_iso(r["onset_date"])]
        onset = min(onset_values) if onset_values else None
        update_row(c, "conditions", survivor["id"], {
            "name": name, "status": status, "notes": notes, "onset_date": onset,
        }, plan, f"canonical problem-list entry for {key}")
        for r in rows:
            if r["id"] != survivor["id"]:
                delete_explicit(c, "conditions", r["id"], survivor["id"], plan, f"alias/serial group {key}")

    for i in SYMPTOM_CONDITION_IDS:
        if c.execute("SELECT 1 FROM conditions WHERE id=?", (i,)).fetchone():
            delete_explicit(c, "conditions", i, None, plan, "complaint/examination row; evidence remains in source and visit/timeline")

    update_row(c, "conditions", 14, {"status": "resolved", "notes": append_note_once(
        c.execute("SELECT notes FROM conditions WHERE id=14").fetchone()[0],
        "A repeat semen analysis on 2026-06-07 was reported as normozoospermia (TEST-25).",
    )} if c.execute("SELECT 1 FROM conditions WHERE id=14").fetchone() else {}, plan, "later semen analysis recorded")
    update_row(c, "conditions", 47, {"status": "resolved"}, plan, "dated dermatology episode retained as history")


def normalize_dates(c: sqlite3.Connection, plan: dict) -> None:
    for table, field in DATE_FIELDS.items():
        for r in c.execute(f"SELECT id,{field} FROM {table} WHERE {field} IS NOT NULL"):
            new = date_iso(r[field])
            if new != r[field]:
                c.execute(f"UPDATE {table} SET {field}=? WHERE id=?", (new, r["id"]))
                plan["updates"][table].append((r["id"], f"{field}: {r[field]!r} -> {new!r}"))
            elif r[field] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(r[field])):
                plan["unclear_dates"].append(f"{table} id {r['id']} {field}={r[field]!r}")


def normalize_med_name(name: str) -> tuple[str, str | None]:
    s = re.sub(r"\s+", " ", name or "").strip()
    s = re.sub(r"^(tab|cap|syp|inj)\.?\s+", "", s, flags=re.I)
    m = re.match(r"^(.*?)[, ]+(\d+(?:\.\d+)?\s*(?:mg|mcg|g|iu|%))$", s, re.I)
    return (m.group(1).strip() if m else s, m.group(2).replace(" ", "") if m else None)


def medications(c: sqlite3.Connection, plan: dict) -> None:
    # Correct unambiguous doctor-name/patient-name attribution mistakes.
    for med_id in (51, 52, 53, 80, 81, 82):
        update_row(c, "medications", med_id, {"person_id": 3}, plan, "source document names Momotaz as patient; Azizul is the prescriber name")

    rows = list(c.execute("SELECT * FROM medications ORDER BY id"))
    for r in rows:
        name, embedded = normalize_med_name(r["name"])
        strength = r["strength"] or embedded
        doc_date = None
        if r["source_document_id"]:
            doc = c.execute("SELECT date FROM documents WHERE id=?", (r["source_document_id"],)).fetchone()
            doc_date = date_iso(doc[0]) if doc and doc[0] else None
        changes = {"name": name, "strength": strength}
        if not r["start_date"] and doc_date:
            changes["start_date"] = doc_date
        update_row(c, "medications", r["id"], changes, plan, "normalized medicine label and prescription date")

    # The original summary rows and the later accepted detailed rows describe
    # the same five entries on DOC-20. Keep the detailed rows and move p-count
    # notation out of the schedule field.
    momotaz_detail = {
        88: ("Hemofix FZ", "48.5+22.5 mg", "30p"),
        89: ("Rabeca", "20 mg", "60p"),
        90: ("Itokine", "50 mg", "60p"),
        91: ("Oxapro", "5 mg", "30p"),
        92: ("Trilock", "10 mg", "30p"),
    }
    for med_id, (name, strength, quantity) in momotaz_detail.items():
        row = c.execute("SELECT * FROM medications WHERE id=?", (med_id,)).fetchone()
        if row:
            notes = append_note_once(row["notes"], f"Quantity/dispensing notation was transcribed as {quantity}; it is not treated as a dosing schedule.")
            update_row(c, "medications", med_id, {"name": name, "strength": strength, "schedule": None, "notes": notes}, plan, "removed quantity notation from dosing schedule")
    for old_id, survivor in {8: 92, 9: 91, 10: 90, 11: 89, 12: 88}.items():
        delete_explicit(c, "medications", old_id, survivor, plan, "duplicate DOC-20 summary medication")

    # The documented July prescription supersedes the summary duplicate.
    update_row(c, "medications", 138, {"status": "active", "start_date": "2026-07-23"}, plan, "current 3-month dinogest plan documented on 2026-07-23")
    delete_explicit(c, "medications", 1, 138, plan, "duplicate current dinogest summary row")

    # Keep only genuinely current/uncertain records in the current-medicine
    # view. Other accepted prescription events remain queryable as history.
    current_uncertain_ids = {88, 89, 90, 91, 92}
    for med_id in (16, 17, 25, 26):
        update_row(c, "medications", med_id, {"status": "historical_order"}, plan, "dated prescription retained as history, not a current medicine")
    for r in c.execute("SELECT id,status FROM medications WHERE status='needs_confirmation'"):
        if r["id"] not in current_uncertain_ids:
            update_row(c, "medications", r["id"], {"status": "historical_order"}, plan, "accepted historical prescription; not evidence of a current medicine")

    rows = list(c.execute("SELECT * FROM medications ORDER BY id"))
    groups = defaultdict(list)
    for r in rows:
        groups[(r["person_id"], r["source_document_id"], norm(r["name"]), norm(r["strength"]), norm(r["schedule"]), norm(r["duration"]))].append(r)
    for group in groups.values():
        if len(group) < 2 or group[0]["source_document_id"] is None:
            continue
        survivor = min(group, key=provenance)
        for r in group:
            if r["id"] != survivor["id"]:
                c.execute("UPDATE medications SET notes=? WHERE id=?", (append_note(survivor["notes"], f"Merged exact duplicate MED-{r['id']} from DOC-{r['source_document_id']}; source provenance retained."), survivor["id"]))
                c.execute("DELETE FROM medications WHERE id=?", (r["id"],))
                plan["deletions"]["medications"].append((r["id"], f"exact same person/source/name/strength/schedule/duration; survivor {survivor['id']}"))
    # Only finite courses with an explicit end date are safely completed.
    for r in c.execute("SELECT id,status,end_date FROM medications WHERE end_date IS NOT NULL"):
        if r["status"] == "needs_confirmation" and date_iso(r["end_date"]) and date_iso(r["end_date"]) < date.today().isoformat():
            c.execute("UPDATE medications SET status='completed' WHERE id=?", (r["id"],))
            plan["updates"]["medications"].append((r["id"], "finite course with explicit past end_date -> completed"))


def merge_same(c: sqlite3.Connection, table: str, key_fields: tuple[str, ...], plan: dict) -> None:
    rows = list(c.execute(f"SELECT * FROM {table} ORDER BY id"))
    groups = defaultdict(list)
    for r in rows:
        groups[tuple(norm(r[f]) if isinstance(r[f], str) else r[f] for f in key_fields)].append(r)
    for group in groups.values():
        if len(group) < 2:
            continue
        survivor = min(group, key=provenance)
        # Only exact/near duplicates with identical identity fields are merged.
        for r in group:
            if r["id"] != survivor["id"]:
                c.execute(f"DELETE FROM {table} WHERE id=?", (r["id"],))
                plan["deletions"][table].append((r["id"], f"exact duplicate identity; survivor {survivor['id']}"))


def canonical_events(c: sqlite3.Connection, plan: dict) -> None:
    # Correct patient attribution where the extractor mistook a doctor's name
    # for family member Azizul. Source documents make these assignments clear.
    update_row(c, "visits", 6, {"person_id": 1}, plan, "DOC-2 names Aminul as patient")
    update_row(c, "visits", 13, {"person_id": 3}, plan, "DOC-7 names Momotaz as patient")
    update_row(c, "visits", 20, {"person_id": 3}, plan, "DOC-15 names Momotaz as patient")

    for duplicate, survivor in EXPLICIT_TEST_DUPLICATES.items():
        delete_explicit(c, "tests", duplicate, survivor, plan, "summary duplicate of documented test")
    for duplicate, survivor in EXPLICIT_VISIT_DUPLICATES.items():
        delete_explicit(c, "visits", duplicate, survivor, plan, "summary duplicate of documented visit")
    for duplicate, survivor in EXPLICIT_TIMELINE_DUPLICATES.items():
        delete_explicit(c, "timeline", duplicate, survivor, plan, "summary duplicate of documented timeline event")


def actions(c: sqlite3.Connection, plan: dict) -> None:
    for duplicate, survivor in EXPLICIT_ACTION_DUPLICATES.items():
        delete_explicit(c, "actions", duplicate, survivor, plan, "duplicate plan on reused prescription")
    completed_at = "2026-08-14T00:00:00"
    for action_id, evidence in FULFILLED_ACTIONS.items():
        row = c.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
        if not row:
            continue
        note = append_note_once(row["notes"], "Completion evidence: " + evidence)
        update_row(c, "actions", action_id, {"status": "done", "notes": note, "completed_at": row["completed_at"] or completed_at}, plan, "fulfilled by accepted canonical evidence")

    # User explicitly recorded that this test was not needed after symptoms
    # cleared following cef-3; retain the plan as terminal history.
    row = c.execute("SELECT * FROM actions WHERE id=27").fetchone()
    if row:
        note = append_note_once(row["notes"], "Outcome: cancelled/not performed after the post-HSG infection symptoms cleared following cef-3, as user-confirmed.")
        update_row(c, "actions", 27, {"status": "cancelled", "notes": note, "completed_at": row["completed_at"] or completed_at}, plan, "user-confirmed no longer required")


def documents(c: sqlite3.Connection, plan: dict) -> None:
    for r in c.execute("SELECT id FROM documents"):
        did = r["id"]
        proposed = c.execute("SELECT 1 FROM extraction_proposals WHERE document_id=? AND status='proposed' LIMIT 1", (did,)).fetchone()
        decided = c.execute("SELECT 1 FROM extraction_proposals WHERE document_id=? AND status<>'proposed' LIMIT 1", (did,)).fetchone()
        text = c.execute("SELECT 1 FROM document_text_sources WHERE document_id=? LIMIT 1", (did,)).fetchone()
        wanted = "review_ready" if proposed else "reviewed" if decided else "text_ready" if text else "stored"
        old = c.execute("SELECT processing_status FROM documents WHERE id=?", (did,)).fetchone()[0]
        if old != wanted:
            c.execute("UPDATE documents SET processing_status=? WHERE id=?", (wanted, did))
            plan["updates"]["documents"].append((did, f"processing_status {old!r} -> {wanted!r}"))


def overviews(c: sqlite3.Connection, plan: dict) -> None:
    for person_id, summary in PERSON_OVERVIEWS.items():
        update_row(c, "persons", person_id, {"overview": summary}, plan, "refreshed evidence-based overview")

    update_row(c, "episodes", 2, {
        "status": "monitoring",
        "summary": "May 2026 records describe pneumonia with left pleural effusion, GI symptoms and anemia. June records add a normal upper-GI endoscopy and normal 2D echocardiography; no clearly identified follow-up chest-imaging result is present.",
    }, plan, "reconciled with accepted June investigations without claiming radiographic resolution")


def make_plan(c: sqlite3.Connection) -> dict:
    plan = {"updates": defaultdict(list), "deletions": defaultdict(list), "unclear_dates": []}
    normalize_dates(c, plan)
    canonical_condition(c, plan)
    medications(c, plan)
    canonical_events(c, plan)
    merge_same(c, "visits", ("person_id", "visit_date", "doctor", "specialty", "facility", "reason", "findings", "plan"), plan)
    merge_same(c, "timeline", ("person_id", "event_date", "event_type", "title", "summary"), plan)
    actions(c, plan)
    documents(c, plan)
    overviews(c, plan)
    return plan


def compact_plan(plan: dict) -> dict:
    return {"updates": {k: list(v) for k, v in plan["updates"].items()}, "deletions": {k: list(v) for k, v in plan["deletions"].items()}, "unclear_dates": plan["unclear_dates"]}


def state_snapshot(c: sqlite3.Connection) -> dict:
    placeholders = ",".join("?" for _ in ACTION.active)
    open_actions = [dict(r) for r in c.execute(f"SELECT id,title,status FROM actions WHERE status IN ({placeholders}) ORDER BY id", ACTION.active)]
    return {"documents": [dict(r) for r in c.execute("SELECT id,processing_status FROM documents ORDER BY id")], "open_actions": open_actions}


def write_report(path: Path, before: dict, after: dict, before_props: dict, after_props: dict, plan: dict, db_path: Path, backup: Path | None, dry: bool, states: dict) -> None:
    p = compact_plan(plan)
    lines = ["# FamilyHealthHub pre-curation analysis", "", f"- Database: `{db_path}`", f"- Mode: **{'dry-run' if dry else 'apply'}**", f"- Backup: `{backup or 'not created (dry-run)'}`", "", "## Policy", "", "This report is generated by an allow-listed, deterministic curation tool. Persons, demographics, documents, source text, proposals, resolutions, AI sessions/messages, and audit history are preserved. No proposed item is accepted or inferred.", "", "## Before / after counts", "", "| Table | Before | After | Δ |", "|---|---:|---:|---:|"]
    for t in before:
        lines.append(f"| {t} | {before[t]} | {after[t]} | {after[t]-before[t]:+d} |")
    lines += ["", "## Proposed updates", ""]
    for t, items in p["updates"].items():
        if items:
            lines.append(f"### {t} ({len(items)})")
            lines += [f"- ID {i}: {why}" for i, why in items]
    lines += ["", "## Proposed deletions", ""]
    for t, items in p["deletions"].items():
        if items:
            lines.append(f"### {t} ({len(items)})")
            lines += [f"- ID {i}: {why}" for i, why in items]
    doc_status = Counter(x["processing_status"] for x in states["documents"])
    lines += ["", "## Retained uncertainties", "", "- Unclear dates preserved: " + ("; ".join(p["unclear_dates"]) if p["unclear_dates"] else "none detected by the parser."), "- Five medicines from Momotaz's 7 Jun 2026 medication list remain needs_confirmation; historical prescriptions are explicitly archived as historical_order.", "- Open proposals remain open; any document with a proposed item remains review_ready.", "", "## Proposal invariant", "", f"Before: `{json.dumps(before_props, sort_keys=True)}`", f"After:  `{json.dumps(after_props, sort_keys=True)}`", "", "## Remaining confirmations", "", "- Confirm whether Aminul's tooth-8 extraction and dental scaling were completed.", "- Confirm whether Rajia's post-HSG Urine-R/E and CBC/ESR/CRP/urine tests were ultimately performed; no accepted result is present.", "- Assign the family diagnostic receipt bundle only if its individual patient names can be established.", "", "## Exact post-apply open states", "", "Document processing-status counts: " + ", ".join(f"{k}={v}" for k, v in sorted(doc_status.items())), "", "Open/needs-confirmation actions:"]
    lines += [f"- ACTION-{x['id']} [{x['status']}]: {x['title']}" for x in states["open_actions"]] or ["- None."]
    lines += ["", "## Expected post-apply app states", "", "- Review inbox: all documents with proposed items are review_ready; no proposed item is changed.", "- Conditions: curated problem list with serial ovarian imaging retained in tests/timeline/source evidence.", "- Medications: distinct prescription events retained; only exact same-source duplicates merge.", "- Actions: explicit completed items remain completed; proven fulfilled plans are done; unknown plans stay open.", "- Second apply: zero additional updates/deletions (idempotent).", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def backup_db(path: Path) -> Path:
    target = path.with_name(f"{path.stem}.pre_curation_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.db")
    src, dst = sqlite3.connect(str(path)), sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close(); src.close()
    return target


def run(args: argparse.Namespace) -> dict:
    db_path = args.db.resolve(); report = args.report.resolve()
    before_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
    before_stat = db_path.stat().st_mtime_ns
    before_c = conn_for(db_path)
    before = counts(before_c)
    before_props = proposal_counts(before_c)
    immutable_table_counts = {t: before[t] for t in ("persons", "documents", "document_text_sources", "extraction_proposals", "ai_runs", "ai_sessions", "ai_messages")}
    immutable_columns = {t: schema_columns(before_c, t) for t in before}
    before_c.close()
    if args.dry_run:
        # A private in-memory copy makes the dry-run plan real without touching the DB.
        src, work = conn_for(db_path), sqlite3.connect(":memory:")
        src.backup(work); src.close(); work.row_factory = sqlite3.Row; work.execute("PRAGMA foreign_keys=ON")
        plan = make_plan(work); after = counts(work); after_props = proposal_counts(work); states = state_snapshot(work); work.close(); backup = None
    else:
        backup = backup_db(db_path)
        c = conn_for(db_path)
        try:
            with c:
                plan = make_plan(c)
                after = counts(c); after_props = proposal_counts(c); states = state_snapshot(c)
        finally:
            c.close()
    check = conn_for(db_path) if not args.dry_run else None
    if not args.dry_run:
        try:
            if before_props != after_props:
                raise RuntimeError("proposal history changed during curation")
            if any(after[t] != n for t, n in immutable_table_counts.items()):
                raise RuntimeError("an immutable audit/source table count changed during curation")
            if any(schema_columns(check, t) != cols for t, cols in immutable_columns.items()):
                raise RuntimeError("database schema changed during curation")
            fk_errors = list(check.execute("PRAGMA foreign_key_check"))
            if fk_errors:
                raise RuntimeError(f"foreign-key check failed: {fk_errors!r}")
        finally:
            check.close()
    write_report(report, before, after, before_props, after_props, plan, db_path, backup, args.dry_run, states)
    result = {"mode": "dry-run" if args.dry_run else "apply", "report": str(report), "before": before, "after": after, "proposals_unchanged": before_props == after_props, "updates": sum(len(v) for v in plan["updates"].values()), "deletions": sum(len(v) for v in plan["deletions"].values())}
    if args.dry_run:
        result["db_unchanged"] = hashlib.sha256(db_path.read_bytes()).hexdigest() == before_hash and db_path.stat().st_mtime_ns == before_stat
    else:
        result["backup"] = str(backup)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan only (default)")
    mode.add_argument("--apply", action="store_true", help="apply in one transaction after making a backup")
    args = ap.parse_args()
    args.dry_run = not args.apply
    run(args)


if __name__ == "__main__":
    main()
