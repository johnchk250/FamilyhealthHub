from __future__ import annotations

import csv
import shutil
import sqlite3
import zipfile
from pathlib import Path


VAULT = Path(r"C:\Users\EO005119\AppData\Local\FamilyHealthHub")
PROJECT = Path(__file__).resolve().parents[1]
STAGE = PROJECT / "_web_backfill_stage"
OUTPUT = PROJECT / "FamilyHealthHub_web_ai_backfill.zip"

# Documents already handled through native text or existing external-AI sources.
SKIP = {1, 4, 18, 19, 20, 33, 37, 38, 44}


def main() -> None:
    if STAGE.exists():
        shutil.rmtree(STAGE)
    documents_dir = STAGE / "documents"
    documents_dir.mkdir(parents=True)

    with sqlite3.connect(VAULT / "health.db") as connection:
        connection.row_factory = sqlite3.Row
        records = connection.execute(
            """
            SELECT d.id, d.title, d.date, d.doc_type, d.rel_path, p.name person
            FROM documents d
            LEFT JOIN persons p ON p.id = d.primary_person_id
            ORDER BY d.id
            """
        ).fetchall()

    manifest: list[dict[str, str | int]] = []
    for record in records:
        if record["id"] in SKIP:
            continue
        source = VAULT / record["rel_path"]
        if not source.is_file():
            print(f"MISSING document {record['id']}: {source}")
            continue
        package_name = f"doc-{record['id']:02d}__{source.name}"
        shutil.copy2(source, documents_dir / package_name)
        manifest.append(
            {
                "document_id": record["id"],
                "person": record["person"] or "Unassigned / multi-person",
                "date": record["date"] or "undated",
                "doc_type": record["doc_type"],
                "original_filename": source.name,
                "package_filename": f"documents/{package_name}",
            }
        )

    with (STAGE / "MANIFEST.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(manifest[0]))
        writer.writeheader()
        writer.writerows(manifest)

    tools_dir = Path(__file__).resolve().parent
    shutil.copy2(tools_dir / "BACKFILL_WEB_AI_PROMPT.txt", STAGE)
    shutil.copy2(tools_dir / "BACKFILL_WEB_AI_README.md", STAGE)

    if OUTPUT.exists():
        OUTPUT.unlink()
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in STAGE.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(STAGE))

    print(f"PACKAGED_DOCUMENTS={len(manifest)}")
    print(f"ZIP={OUTPUT}")
    print(f"BYTES={OUTPUT.stat().st_size}")


if __name__ == "__main__":
    main()
