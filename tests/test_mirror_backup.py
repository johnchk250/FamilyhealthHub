from __future__ import annotations

import gc
from contextlib import closing
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import core.db
import init_db
import services.backup
import services.mirror
import storage


class TestMirrorBackup(unittest.TestCase):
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

        self.mirror_dir = self.root / "cloud_mirror"
        self.mirror_dir.mkdir(parents=True, exist_ok=True)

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
            patch.object(services.mirror, "DATA_HOME", self.data_home),
            patch.object(services.mirror, "DB_PATH", self.db_path),
            patch.object(services.mirror, "BACKUPS", self.backups_dir),
            patch.object(services.mirror, "MEDICAL", self.medical_dir),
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

    def test_configure_and_get_mirror(self):
        cfg = services.mirror.set_mirror_config(path=str(self.mirror_dir), auto_sync=True)
        self.assertEqual(cfg["path"], str(self.mirror_dir))
        self.assertTrue(cfg["auto_sync"])
        self.assertFalse(cfg["include_medical_files"])

        st = services.mirror.get_mirror_status()
        self.assertTrue(st["configured"])
        self.assertTrue(st["exists"])
        self.assertTrue(st["writable"])
        self.assertTrue(st["auto_sync"])
        self.assertFalse(st["include_medical_files"])

    def test_db_only_mirror_skips_medical_files_by_default(self):
        services.mirror.set_mirror_config(path=str(self.mirror_dir), auto_sync=True)

        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES(?, ?, 1)", ("Diana Prince", "Self"))
            c.commit()

        p1_dir = self.medical_dir / "1"
        p1_dir.mkdir(parents=True, exist_ok=True)
        (p1_dir / "report1.pdf").write_bytes(b"%PDF-1.4 report 1 data")

        res = services.mirror.sync_mirror()
        self.assertTrue(res["ok"])
        self.assertEqual(res["files_synced"], 0)
        self.assertEqual(res["files_skipped"], 0)
        self.assertTrue((self.mirror_dir / "health.db").exists())
        self.assertFalse((self.mirror_dir / "medical_files").exists())
        manifest = json.loads((self.mirror_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["backup_type"], "db_only_mirror")
        self.assertFalse(manifest["include_medical_files"])

    def test_incremental_sync_and_file_skipping(self):
        services.mirror.set_mirror_config(
            path=str(self.mirror_dir), auto_sync=True, include_medical_files=True
        )

        # 1. Add sample patient and 2 sample medical files
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES(?, ?, 1)", ("Bruce Wayne", "Self"))
            c.commit()

        p1_dir = self.medical_dir / "1"
        p1_dir.mkdir(parents=True, exist_ok=True)
        (p1_dir / "report1.pdf").write_bytes(b"%PDF-1.4 report 1 data")
        (p1_dir / "report2.pdf").write_bytes(b"%PDF-1.4 report 2 data")

        # 2. First Sync
        res1 = services.mirror.sync_mirror()
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["files_synced"], 2)
        self.assertEqual(res1["files_skipped"], 0)
        self.assertTrue((self.mirror_dir / "health.db").exists())
        self.assertTrue((self.mirror_dir / "manifest.json").exists())
        self.assertTrue((self.mirror_dir / "medical_files" / "1" / "report1.pdf").exists())

        # 3. Add 1 new file and re-sync
        (p1_dir / "report3.pdf").write_bytes(b"%PDF-1.4 report 3 data")
        res2 = services.mirror.sync_mirror()
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["files_synced"], 1)  # Only report3 copied!
        self.assertEqual(res2["files_skipped"], 2)  # report1 and report2 skipped!

    def test_2_version_compressed_database_rotation(self):
        """force=True bypasses the age gate so we can verify the 2-slot compressed cap in tests."""
        services.mirror.set_mirror_config(path=str(self.mirror_dir), auto_sync=True)

        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES(?, ?, 1)", ("Clark Kent", "Self"))
            c.commit()

        # Perform 5 forced sync cycles (force=True skips the age gate)
        for i in range(5):
            with closing(sqlite3.connect(self.db_path)) as c:
                c.execute("INSERT INTO conditions(person_id, name, status) VALUES(1, ?, 'active')", (f"Condition {i}",))
                c.commit()
            time.sleep(0.01)
            services.mirror.sync_mirror(force=True)

        revs = services.mirror.list_db_revisions(self.mirror_dir)
        # Should keep strictly MAX_DB_REVISIONS (2) compressed .db.gz files
        self.assertEqual(len(revs), 2)
        for rev in revs:
            self.assertTrue(rev["filename"].endswith(".db.gz"))
            self.assertTrue(rev["compressed"])
            self.assertEqual(rev["counts"]["persons"], 1)

    def test_rapid_autosync_does_not_burn_revision_slots(self):
        """Rapid syncs without force should NOT create more than 1 revision slot."""
        services.mirror.set_mirror_config(path=str(self.mirror_dir), auto_sync=True)

        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES('Alice', 'Self', 1)")
            c.commit()

        # First sync — mirror health.db doesn't exist yet, so nothing to rotate
        r1 = services.mirror.sync_mirror(force=False)
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["revision_created"])  # No prior health.db to archive yet

        # Second sync — health.db now exists; age gate has no prior revision → creates slot 1
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO conditions(person_id, name, status) VALUES(1, 'Cold', 'active')")
            c.commit()
        r2 = services.mirror.sync_mirror(force=False)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["revision_created"])  # First revision slot consumed

        # 4 more rapid syncs — all within < 30 min, age gate should block further slot consumption
        for i in range(4):
            with closing(sqlite3.connect(self.db_path)) as c:
                c.execute("INSERT INTO conditions(person_id, name, status) VALUES(1, ?, 'active')", (f"Rapid {i}",))
                c.commit()
            time.sleep(0.01)
            r = services.mirror.sync_mirror(force=False)
            self.assertTrue(r["ok"])
            self.assertFalse(r["revision_created"],
                msg=f"Sync #{i+3} should NOT consume a revision slot (age gate active)")

        # Still only 1 revision slot despite 6 total syncs
        revs = services.mirror.list_db_revisions(self.mirror_dir)
        self.assertEqual(len(revs), 1, "Only 1 revision slot should exist after rapid syncs")

    def test_anti_wipe_negative_delta_guard(self):
        services.mirror.set_mirror_config(path=str(self.mirror_dir), auto_sync=True)

        # 1. Populate with 3 patients and sync
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES('User 1', 'Self', 1)")
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES('User 2', 'Spouse', 0)")
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES('User 3', 'Child', 0)")
            c.commit()

        res1 = services.mirror.sync_mirror()
        self.assertTrue(res1["ok"])

        # 2. Accidental wipe in live database (0 patients)
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("DELETE FROM persons")
            c.commit()

        # 3. Attempt sync without force -> must be blocked
        res2 = services.mirror.sync_mirror(force=False)
        self.assertFalse(res2["ok"])
        self.assertTrue(res2.get("regression_warning"))

        # Verify mirror health.db was NOT wiped
        mc = sqlite3.connect(str(self.mirror_dir / "health.db"))
        try:
            count = mc.execute("SELECT COUNT(*) FROM persons").fetchone()[0]
            self.assertEqual(count, 3)
        finally:
            mc.close()

        # 4. Attempt sync with force=True -> allowed
        res3 = services.mirror.sync_mirror(force=True)
        self.assertTrue(res3["ok"])

    def test_pre_sync_integrity_gate(self):
        services.mirror.set_mirror_config(path=str(self.mirror_dir), auto_sync=True)

        # 1. Sync healthy state
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES('Healthy User', 'Self', 1)")
            c.commit()
        services.mirror.sync_mirror()

        # 2. Corrupt live database file
        with open(self.db_path, "r+b") as f:
            f.seek(0)
            f.write(b"CORRUPTED_SQLITE_HEADER_RANDOM_GARBAGE")

        # 3. Attempt sync -> should fail integrity check without touching mirror
        with self.assertRaises(Exception):
            services.mirror.sync_mirror()

    def test_restore_from_latest_mirror(self):
        services.mirror.set_mirror_config(
            path=str(self.mirror_dir), auto_sync=True, include_medical_files=True
        )

        # 1. Populate and sync
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES('Arthur Dent', 'Self', 1)")
            c.commit()
        (self.medical_dir / "1").mkdir(parents=True, exist_ok=True)
        (self.medical_dir / "1" / "scan.jpg").write_bytes(b"JPG_SCAN_BYTES")
        services.mirror.sync_mirror()

        # 2. Alter live state
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("UPDATE persons SET name = 'Altered Name' WHERE id = 1")
            c.commit()
        (self.medical_dir / "1" / "scan.jpg").unlink()

        # 3. Restore from mirror
        restore_res = services.mirror.restore_from_mirror(create_snapshot=True)
        self.assertTrue(restore_res["ok"])
        self.assertIsNotNone(restore_res["safety_snapshot"])

        # Check restored live DB and file
        with closing(sqlite3.connect(self.db_path)) as c:
            name = c.execute("SELECT name FROM persons WHERE id = 1").fetchone()[0]
            self.assertEqual(name, "Arthur Dent")
        self.assertTrue((self.medical_dir / "1" / "scan.jpg").exists())

    def test_restore_from_historical_db_revision(self):
        services.mirror.set_mirror_config(path=str(self.mirror_dir), auto_sync=True)

        # Revision 1: Patient "Version 1"
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES('Version 1 Patient', 'Self', 1)")
            c.commit()
        services.mirror.sync_mirror()
        time.sleep(0.02)

        # Revision 2: Patient "Version 2"
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("UPDATE persons SET name = 'Version 2 Patient' WHERE id = 1")
            c.commit()
        services.mirror.sync_mirror()

        revs = services.mirror.list_db_revisions(self.mirror_dir)
        self.assertGreaterEqual(len(revs), 1)
        oldest_rev = revs[-1]["filename"]
        self.assertTrue(oldest_rev.endswith(".db.gz"))

        # Inspect compressed revision directly
        insp = services.mirror.inspect_mirror(revision_file=oldest_rev)
        self.assertTrue(insp["ok"])
        self.assertEqual(insp["integrity_check"], "ok")
        self.assertEqual(insp["backup_summary"]["persons_count"], 1)

        # Restore specifically the historical compressed revision
        rest = services.mirror.restore_from_mirror(revision_file=oldest_rev, create_snapshot=True)
        self.assertTrue(rest["ok"])

        # Live state should now match Version 1
        with closing(sqlite3.connect(self.db_path)) as c:
            name = c.execute("SELECT name FROM persons WHERE id = 1").fetchone()[0]
            self.assertEqual(name, "Version 1 Patient")


if __name__ == "__main__":
    unittest.main()
