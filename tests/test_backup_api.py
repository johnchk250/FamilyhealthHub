from __future__ import annotations

import gc
from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
import urllib.request
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import create_server
import core.db
import init_db
import services.backup
import storage


class TestBackupAPI(unittest.TestCase):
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

        # Start test HTTP server on random port
        self.server = create_server(0)
        self.port = self.server.server_address[1]
        import threading
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for p in self.patches:
            p.stop()
        gc.collect()
        self.td.cleanup()

    def _get(self, path: str) -> dict | list | bytes:
        url = f"http://127.0.0.1:{self.port}{path}"
        req = urllib.request.Request(url, headers={"X-FHH-Token": self.server.api_token})
        with urllib.request.urlopen(req) as resp:
            content_type = resp.headers.get("Content-Type", "")
            data = resp.read()
            if "application/json" in content_type:
                return json.loads(data.decode("utf-8"))
            return data

    def _post(self, path: str, payload: dict) -> dict:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={
            "Content-Type": "application/json", "X-FHH-Token": self.server.api_token,
        })
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_backup_api_lifecycle(self):
        # 1. Add sample patient
        with closing(sqlite3.connect(self.db_path)) as c:
            c.execute("INSERT INTO persons(name, relation, is_patient) VALUES(?, ?, 1)", ("Sarah Connor", "Self"))
            c.commit()

        # 2. Check vault summary endpoint
        vault = self._get("/api/vault/summary")
        self.assertEqual(vault["counts"]["persons"], 1)

        # 3. Create backup via POST /api/backup
        create_res = self._post("/api/backup", {})
        self.assertTrue(create_res["ok"])
        filename = create_res["name"]
        self.assertTrue(filename.startswith("FamilyHealthHub_backup_"))

        # 4. List backups via GET /api/backups
        backups = self._get("/api/backups")
        names = [b["name"] for b in backups]
        self.assertIn(filename, names)

        # 5. Inspect backup via POST /api/backup/inspect
        inspect_res = self._post("/api/backup/inspect", {"filename": filename})
        self.assertTrue(inspect_res["ok"])
        self.assertEqual(inspect_res["integrity_check"], "ok")
        self.assertEqual(inspect_res["backup_summary"]["persons_count"], 1)

        # 6. Verify backup via POST /api/backup/verify
        verify_res = self._post("/api/backup/verify", {"filename": filename})
        self.assertTrue(verify_res["ok"])
        self.assertTrue(verify_res["valid"])

        # 7. Download backup via GET /api/backup/download?file=...
        dl_data = self._get(f"/api/backup/download?file={filename}")
        self.assertIsInstance(dl_data, bytes)
        self.assertTrue(dl_data.startswith(b"PK"))

        # 8. Restore backup via POST /api/backup/restore
        restore_res = self._post("/api/backup/restore", {"filename": filename})
        self.assertTrue(restore_res["ok"])
        self.assertIsNotNone(restore_res["safety_snapshot"])

        # 9. Delete backup via POST /api/backup/delete
        del_res = self._post("/api/backup/delete", {"filename": filename})
        self.assertTrue(del_res["ok"])
        self.assertFalse((self.backups_dir / filename).exists())


if __name__ == "__main__":
    unittest.main()
