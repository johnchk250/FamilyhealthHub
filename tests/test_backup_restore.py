from __future__ import annotations

import gc
from contextlib import closing
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import core.db
import init_db
import services.backup
from services.backup_retention import prune_backups
import storage
from services.backup import (
    create_backup,
    delete_backup,
    get_live_vault_summary,
    inspect_backup,
    list_backups,
    restore_backup,
    verify_backup_integrity,
)


class TestBackupRestore(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.td.name)
        self.data_home = self.root / "data"
        self.db_path = self.data_home / "health.db"
        self.backups_dir = self.data_home / "backups"
        self.medical_dir = self.data_home / "medical_files"
        self.exports_dir = self.data_home / "exports"
        self.ai_logs_dir = self.data_home / "ai_logs"
        self.temp_dir = self.data_home / "temp"

        self.patches = [
            patch.object(storage, "DATA_HOME", self.data_home),
            patch.object(storage, "DB_PATH", self.db_path),
            patch.object(storage, "BACKUPS", self.backups_dir),
            patch.object(storage, "MEDICAL", self.medical_dir),
            patch.object(storage, "EXPORTS", self.exports_dir),
            patch.object(storage, "AI_LOGS", self.ai_logs_dir),
            patch.object(storage, "TEMP", self.temp_dir),
            patch.object(core.db, "DB_PATH", self.db_path),
            patch.object(init_db, "DB_PATH", self.db_path),
            patch.object(init_db, "BACKUPS", self.backups_dir),
            patch.object(services.backup, "DATA_HOME", self.data_home),
            patch.object(services.backup, "DB_PATH", self.db_path),
            patch.object(services.backup, "BACKUPS", self.backups_dir),
            patch.object(services.backup, "MEDICAL", self.medical_dir),
        ]
        for p in self.patches:
            p.start()

        storage.ensure_dirs()
        init_db.initialize()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        gc.collect()
        self.td.cleanup()

    def test_backup_retention_keeps_newest_five_managed_copies(self):
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        names = [
            "pre_schema_v3_20260815_231049_health.db",
            "pre_schema_v4_20260816_152514_health.db",
            "pre_schema_v4_20260816_154513_health.db",
            "pre_schema_v4_20260816_155335_health.db",
            "pre_schema_v5_20260817_052753_health.db",
            "pre_schema_v6_20260817_062419_health.db",
            "FamilyHealthHub_backup_20260817_062322.zip",
            "health.pre_old_tool_snapshot_20260817.db",
        ]
        for index, name in enumerate(names):
            path = self.backups_dir / name
            path.write_bytes(name.encode("utf-8"))
            timestamp = 1_700_000_000 + index
            os.utime(path, (timestamp, timestamp))

        result = prune_backups(self.backups_dir)

        self.assertEqual(len(result["deleted"]), 3)
        self.assertEqual(len(list(self.backups_dir.iterdir())), 5)
        self.assertFalse((self.backups_dir / names[0]).exists())
        self.assertFalse((self.backups_dir / names[1]).exists())
        self.assertFalse((self.backups_dir / names[2]).exists())
        self.assertTrue((self.backups_dir / names[-1]).exists())

    def test_create_and_inspect_single_scheme_backup(self):
        # 1. Seed some test data
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES(?, ?, 1)", ("Alice Smith", "Self"))
            pid = c.execute("SELECT id FROM persons WHERE name='Alice Smith'").fetchone()[0]
            c.execute(
                "INSERT INTO documents(primary_person_id, date, title, doc_type, rel_path, mime_type) VALUES(?, '2026-08-01', 'CBC Lab', 'lab', 'alice/cbc.pdf', 'application/pdf')",
                (pid,),
            )
            c.commit()

        # Add a physical medical file
        med_file = self.medical_dir / "alice" / "cbc.pdf"
        med_file.parent.mkdir(parents=True, exist_ok=True)
        med_file.write_bytes(b"%PDF-1.4 Mock Lab Document Content")

        # 2. Create backup
        backup_res = create_backup(label="test_backup")
        self.assertTrue(backup_res["ok"])
        backup_file = Path(backup_res["path"])
        self.assertTrue(backup_file.exists())

        # Verify zip structure
        with zipfile.ZipFile(backup_file, "r") as zf:
            namelist = zf.namelist()
            self.assertIn("manifest.json", namelist)
            self.assertIn("health.db", namelist)
            self.assertIn("medical_files/alice/cbc.pdf", namelist)

            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["summary"]["persons_count"], 1)
            self.assertEqual(manifest["summary"]["documents_count"], 1)
            self.assertEqual(manifest["summary"]["medical_files_count"], 1)
            self.assertEqual(manifest["medical_files"]["files"][0]["path"], "alice/cbc.pdf")

        # 3. Inspect backup
        inspection = inspect_backup(backup_file)
        self.assertTrue(inspection["ok"])
        self.assertTrue(inspection["has_manifest"])
        self.assertEqual(inspection["integrity_check"], "ok")
        self.assertTrue(inspection["checksums_valid"])
        self.assertEqual(inspection["backup_summary"]["persons_count"], 1)
        self.assertEqual(inspection["backup_summary"]["medical_files_count"], 1)

        # 4. Verify integrity
        integrity = verify_backup_integrity(backup_file)
        self.assertTrue(integrity["ok"])
        self.assertTrue(integrity["valid"])
        self.assertEqual(integrity["files_failed"], 0)

    def test_restore_backup_with_safety_snapshot(self):
        # 1. State A: Alice
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES(?, ?, 1)", ("Alice", "Self"))
            c.commit()

        backup_a = create_backup(label="state_a")
        backup_a_path = Path(backup_a["path"])

        # 2. State B: Add Bob and a new medical file
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES(?, ?, 1)", ("Bob", "Brother"))
            c.commit()

        med_b = self.medical_dir / "bob" / "notes.txt"
        med_b.parent.mkdir(parents=True, exist_ok=True)
        med_b.write_bytes(b"Bob medical notes")

        summary_b = get_live_vault_summary()
        self.assertEqual(summary_b["counts"]["persons"], 2)

        # 3. Restore State A
        restore_res = restore_backup(backup_a_path, create_snapshot=True)
        self.assertTrue(restore_res["ok"])
        self.assertIsNotNone(restore_res["safety_snapshot"])

        # Live vault should now only have Alice
        summary_after = get_live_vault_summary()
        self.assertEqual(summary_after["counts"]["persons"], 1)
        with closing(sqlite3.connect(self.db_path)) as c:
            names = [r[0] for r in c.execute("SELECT name FROM persons").fetchall()]
            self.assertEqual(names, ["Alice"])

        # Check that automatic safety snapshot exists
        safety_snapshot_path = self.backups_dir / restore_res["safety_snapshot"]
        self.assertTrue(safety_snapshot_path.exists())

        # Inspecting safety snapshot should show 2 persons (State B)
        snap_inspect = inspect_backup(safety_snapshot_path)
        self.assertEqual(snap_inspect["backup_summary"]["persons_count"], 2)

    def test_detect_corrupted_backup(self):
        backup_res = create_backup(label="good_backup")
        backup_path = Path(backup_res["path"])

        corrupted_path = self.backups_dir / "corrupted_backup.zip"
        with zipfile.ZipFile(backup_path, "r") as src_zf:
            with zipfile.ZipFile(corrupted_path, "w") as dst_zf:
                for item in src_zf.infolist():
                    data = src_zf.read(item.filename)
                    if item.filename == "manifest.json":
                        dst_zf.writestr(item, data)
                    elif item.filename == "health.db":
                        dst_zf.writestr(item, b"INVALID SQLITE HEADER CORRUPTED" + data[32:])
                    else:
                        dst_zf.writestr(item, data)

        inspection = inspect_backup(corrupted_path)
        self.assertNotEqual(inspection["integrity_check"], "ok")
        self.assertFalse(inspection["checksums_valid"])

        verify_res = verify_backup_integrity(corrupted_path)
        self.assertFalse(verify_res["valid"])

    def test_rejects_unsafe_archive_member_paths(self):
        archive_path = self.backups_dir / "unsafe_members.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(self.db_path, "health.db")
            zf.writestr("../outside.txt", b"must not be extracted")

        with self.assertRaisesRegex(ValueError, "Unsafe backup archive member path"):
            inspect_backup(archive_path)
        with self.assertRaisesRegex(ValueError, "Unsafe backup archive member path"):
            restore_backup(archive_path, create_snapshot=False)

    def test_list_and_delete_backups(self):
        b1 = create_backup(label="b1")
        b2 = create_backup(label="b2")

        backups = list_backups()
        names = [b["name"] for b in backups]
        self.assertIn(b1["name"], names)
        self.assertIn(b2["name"], names)

        deleted = delete_backup(b1["name"])
        self.assertTrue(deleted)
        self.assertFalse((self.backups_dir / b1["name"]).exists())


if __name__ == "__main__":
    unittest.main()
