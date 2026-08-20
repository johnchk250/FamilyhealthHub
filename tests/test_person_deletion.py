from __future__ import annotations

import gc
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from app import create_server
import core.db
import init_db
import services.backup
import storage


class PersonDeletionTests(unittest.TestCase):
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

        self.server = create_server(0)
        self.port = self.server.server_address[1]
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        try:
            self.server.shutdown()
            self.server.server_close()
        finally:
            for p in reversed(self.patches):
                p.stop()
            gc.collect()
            self.td.cleanup()

    def _post(self, path: str, payload: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            self.base + path,
            data=data,
            headers={
                "X-FHH-Token": self.server.api_token,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            body = json.loads(err.read().decode("utf-8"))
            err.close()
            return err.code, body

    def test_add_and_delete_person_cleanly(self):
        # 1. Add person
        status, res = self._post("/api/person", {
            "name": "Jane Doe",
            "relation": "Mother",
            "sex": "Female",
            "date_of_birth": "1965-05-12",
            "overview": "Healthy overview",
        })
        self.assertEqual(status, 200)
        self.assertTrue(res.get("ok"))
        pid = res["id"]

        # 2. Add sample related records
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            # Document
            conn.execute(
                "INSERT INTO documents(id, primary_person_id, title, doc_type, rel_path) VALUES(100, ?, 'Lab Report', 'Lab Report', 'doc100.pdf')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO document_people(document_id, person_id, role) VALUES(100, ?, 'patient')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO extraction_proposals(id, document_id, person_id, original_person_id, fact_type, payload_json) VALUES(200, 100, ?, ?, 'condition', '{}')",
                (pid, pid),
            )
            # Clinical entities
            conn.execute(
                "INSERT INTO conditions(id, person_id, name) VALUES(300, ?, 'Hypertension')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO record_states(entity_type, entity_id, state) VALUES('condition', 300, 'active')",
            )
            conn.execute(
                "INSERT INTO medications(id, person_id, name) VALUES(400, ?, 'Amlodipine')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO tests(id, person_id, name) VALUES(500, ?, 'Lipid Panel')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO visits(id, person_id, visit_date) VALUES(600, ?, '2025-01-01')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO timeline(id, person_id, event_date, event_type, title) VALUES(700, ?, '2025-01-01', 'visit', 'Annual Checkup')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO episodes(id, person_id, title) VALUES(800, ?, 'Cardio Episode')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO actions(id, person_id, title) VALUES(900, ?, 'Follow-up appointment')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO action_events(action_id, event_type, occurred_at) VALUES(900, 'created', '2025-01-01T00:00:00')",
            )
            conn.execute(
                "INSERT INTO action_sources(action_id, document_id) VALUES(900, 100)",
            )
            conn.execute(
                "INSERT INTO clinical_corrections(person_id, concept, corrected_assertion) VALUES(?, 'BP', '120/80')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO record_revisions(entity_type, entity_id, person_id, before_json, after_json) VALUES('condition', 300, ?, '{}', '{}')",
                (pid,),
            )
            conn.execute(
                "INSERT INTO record_relations(person_id, source_entity_type, source_entity_id, relation_type, target_entity_type, target_entity_id) VALUES(?, 'medication', 400, 'treats', 'condition', 300)",
                (pid,),
            )
            conn.commit()
        finally:
            conn.close()

        # 3. Delete the person
        status, res = self._post(f"/api/person/{pid}/delete")
        self.assertEqual(status, 200)
        self.assertTrue(res.get("ok"))
        self.assertTrue(res.get("deleted"))
        self.assertEqual(res.get("id"), pid)
        self.assertEqual(res.get("name"), "Jane Doe")

        # 4. Verify DB integrity and cascaded cleanups
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            # Person is gone
            p_row = conn.execute("SELECT * FROM persons WHERE id=?", (pid,)).fetchone()
            self.assertIsNone(p_row)

            # Document is preserved with primary_person_id set to NULL
            doc = conn.execute("SELECT * FROM documents WHERE id=100").fetchone()
            self.assertIsNotNone(doc)
            self.assertIsNone(doc[1])  # primary_person_id

            # Document proposal is preserved with person_id and original_person_id set to NULL
            prop = conn.execute("SELECT * FROM extraction_proposals WHERE id=200").fetchone()
            self.assertIsNotNone(prop)
            self.assertIsNone(prop[2])  # person_id
            self.assertIsNone(prop[19])  # original_person_id

            # Revision is preserved with person_id set to NULL
            rev = conn.execute("SELECT * FROM record_revisions WHERE entity_id=300").fetchone()
            self.assertIsNotNone(rev)
            self.assertIsNone(rev[3])  # person_id

            # Canonical records are deleted
            self.assertIsNone(conn.execute("SELECT * FROM conditions WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM medications WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM tests WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM visits WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM timeline WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM episodes WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM actions WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM action_events WHERE action_id=900").fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM action_sources WHERE action_id=900").fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM record_states WHERE entity_type='condition' AND entity_id=300").fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM clinical_corrections WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM document_people WHERE person_id=?", (pid,)).fetchone())
            self.assertIsNone(conn.execute("SELECT * FROM record_relations WHERE person_id=?", (pid,)).fetchone())

            # Check no foreign key constraints violated
            fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual(len(fk_violations), 0, f"Foreign key violations found: {fk_violations}")
        finally:
            conn.close()

    def test_delete_non_existent_person_returns_404(self):
        status, res = self._post("/api/person/99999/delete")
        self.assertEqual(status, 404)

    def test_add_and_delete_relationship(self):
        # 1. Add two people
        _, p1 = self._post("/api/person", {"name": "Alice", "relation": "Daughter"})
        _, p2 = self._post("/api/person", {"name": "Bob", "relation": "Father"})

        # 2. Add relationship
        status, rel_res = self._post("/api/relationship", {
            "person_a_id": p2["id"],
            "person_b_id": p1["id"],
            "relationship_type": "biological father",
            "biological": "1",
        })
        self.assertEqual(status, 200)
        self.assertTrue(rel_res.get("ok"))
        rid = rel_res["id"]

        # 3. Delete relationship
        status, del_res = self._post(f"/api/relationship/{rid}/delete")
        self.assertEqual(status, 200)
        self.assertTrue(del_res.get("ok"))
        self.assertEqual(del_res.get("id"), rid)

        # 4. Check deleted from DB
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertIsNone(conn.execute("SELECT * FROM family_relationships WHERE id=?", (rid,)).fetchone())
        finally:
            conn.close()

    def test_delete_non_existent_relationship_returns_404(self):
        status, res = self._post("/api/relationship/99999/delete")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
