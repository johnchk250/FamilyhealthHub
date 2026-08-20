from __future__ import annotations

import io
import inspect
import json
import re
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import contextmanager, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import init_db
import services.backup
import services.mirror
from core.http_errors import BadRequest, LengthRequired, PayloadTooLarge
from core.security import contained_path
from core.version import APP_VERSION, SCHEMA_VERSION, STATIC_CACHE_BUSTER
from services import extraction_jobs
from services.search import search


class SecurityPrimitiveTests(unittest.TestCase):
    def test_sibling_prefix_is_not_contained(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault"
            root.mkdir()
            self.assertEqual(contained_path(root, root / "ok.pdf"), (root / "ok.pdf").resolve())
            with self.assertRaises(ValueError):
                contained_path(root, Path(td) / "vault-escape" / "bad.pdf")

    def test_bounded_reader_rejects_bad_lengths_and_short_reads(self):
        def fake(length, body=b""):
            return SimpleNamespace(headers={} if length is None else {"Content-Length": length}, rfile=io.BytesIO(body))
        with self.assertRaises(LengthRequired):
            app.H.read_limited(fake(None), 10, required=True)
        with self.assertRaises(BadRequest):
            app.H.read_limited(fake("nope"), 10, required=True)
        with self.assertRaises(BadRequest):
            app.H.read_limited(fake("-1"), 10, required=True)
        with self.assertRaises(PayloadTooLarge):
            app.H.read_limited(fake("11"), 10, required=True)
        with self.assertRaises(BadRequest):
            app.H.read_limited(fake("5", b"abc"), 10, required=True)
        self.assertEqual(app.H.read_limited(fake("3", b"abc"), 10, required=True), b"abc")

    def test_archive_resource_quotas(self):
        def archive_with(info):
            return SimpleNamespace(infolist=lambda: [info])
        info = zipfile.ZipInfo("health.db")
        info.file_size = 100
        info.compress_size = 0
        with self.assertRaisesRegex(ValueError, "compression ratio"):
            services.backup._validate_archive_members(archive_with(info))
        info.compress_size = 50
        with patch.object(services.backup, "MAX_ARCHIVE_MEMBER_BYTES", 50):
            with self.assertRaisesRegex(ValueError, "too large"):
                services.backup._validate_archive_members(archive_with(info))
        with patch.object(services.backup, "MAX_ARCHIVE_MEMBERS", 0):
            with self.assertRaisesRegex(ValueError, "too many"):
                services.backup._validate_archive_members(archive_with(info))

    def test_version_and_frontend_security_contract(self):
        index = (Path(__file__).parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        script = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        core_script = (Path(__file__).parents[1] / "static" / "core.js").read_text(encoding="utf-8")
        self.assertEqual(APP_VERSION, "2.3.2")
        self.assertEqual(SCHEMA_VERSION, 7)
        self.assertIn(STATIC_CACHE_BUSTER, index)
        executable = re.compile(r"\s(?:onclick|onchange|onsubmit|oninput|onkeydown|ondrop|ondragover|ondragleave)\s*=")
        self.assertIsNone(executable.search(index))
        self.assertIsNone(executable.search(script + core_script))
        self.assertIn("script-src 'self'", index)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", index)
        self.assertIn("safeMarkdownHref", core_script)
        self.assertIn("/^(https?:|mailto:)/i", core_script)
        action_block = core_script.split("const ACTION_HANDLERS=Object.freeze({", 1)[1].split("});", 1)[0]
        registered = set(re.findall(r"(?:^|,)\s*([A-Za-z_$][\w$]*):", action_block))
        referenced = set(re.findall(r'data-action="([A-Za-z_$][\w$]*)"', index + script + core_script))
        referenced.update(re.findall(r"actionAttrs\('([A-Za-z_$][\w$]*)'", script))
        self.assertFalse(referenced - registered, f"Unregistered delegated actions: {sorted(referenced - registered)}")
        for tag in re.findall(r"<[^>]+>", script + core_script):
            self.assertLessEqual(tag.count('data-action="'), 1, tag)
        for function in (services.backup.create_backup, services.backup.restore_backup,
                         services.mirror.sync_mirror, services.mirror.restore_from_mirror):
            self.assertEqual(inspect.signature(function).parameters["app_version"].default, APP_VERSION)


class CapabilityHTTPTests(unittest.TestCase):
    def setUp(self):
        self.server = app.create_server(0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_bootstrap_cookie_and_protected_route(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(self.base + "/api/unknown")
        self.assertEqual(caught.exception.code, 401)
        caught.exception.close()

        request = urllib.request.Request(
            self.base + "/api/auth/bootstrap", data=b"",
            headers={"X-FHH-Token": self.server.api_token}, method="POST",
        )
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 204)
            cookie = response.headers["Set-Cookie"]
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertIn("frame-ancestors 'self'", response.headers["Content-Security-Policy"])
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

        request = urllib.request.Request(self.base + "/api/unknown", headers={"Cookie": cookie.split(";", 1)[0]})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request)
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()

    def test_hostile_origin_is_rejected_before_routing(self):
        request = urllib.request.Request(
            self.base + "/api/unknown", data=b"{}", method="POST",
            headers={"X-FHH-Token": self.server.api_token, "Origin": "https://evil.example",
                     "Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request)
        self.assertEqual(caught.exception.code, 401)
        caught.exception.close()

        request = urllib.request.Request(
            self.base + "/api/unknown", data=b"{}", method="POST",
            headers={"X-FHH-Token": self.server.api_token, "Host": "evil.example",
                     "Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request)
        self.assertEqual(caught.exception.code, 401)
        caught.exception.close()

    def test_error_mapping_redacts_unexpected_details(self):
        def request_status():
            request = urllib.request.Request(
                self.base + "/api/system/status", headers={"X-FHH-Token": self.server.api_token})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            body = json.loads(caught.exception.read().decode("utf-8"))
            code = caught.exception.code
            caught.exception.close()
            return code, body

        with patch.object(app.H, "system_status", side_effect=ValueError("Expected validation")):
            code, body = request_status()
        self.assertEqual((code, body["error"]), (400, "Expected validation"))

        with patch.object(app.H, "system_status", side_effect=sqlite3.IntegrityError("private row")):
            code, body = request_status()
        self.assertEqual((code, body["error"]), (409, "Conflict"))

        with patch.object(app.H, "system_status", side_effect=RuntimeError("private internal detail")), \
             patch.object(app.traceback, "print_exc"), redirect_stderr(io.StringIO()):
                code, body = request_status()
        self.assertEqual(code, 500)
        self.assertEqual(body["error"], "Internal server error")
        self.assertNotIn("private", json.dumps(body))
        self.assertRegex(body["reference"], r"^[0-9a-f]{16}$")

    def test_failed_mutation_does_not_trigger_auto_sync(self):
        request = urllib.request.Request(
            self.base + "/api/person", data=b"{}", method="POST",
            headers={"X-FHH-Token": self.server.api_token, "Content-Type": "application/json"},
        )
        with patch.object(app, "trigger_auto_sync") as sync:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            self.assertEqual(caught.exception.code, 400)
            caught.exception.close()
        sync.assert_not_called()


class PersistenceAndSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "health.db"
        self.backups = self.root / "backups"
        with patch.object(init_db, "DB_PATH", self.db_path), patch.object(init_db, "BACKUPS", self.backups), \
             patch.object(init_db, "ensure_dirs", lambda: self.backups.mkdir(parents=True, exist_ok=True)), \
             patch.object(init_db, "migrate_legacy_storage", lambda: []):
            init_db.initialize()

    def tearDown(self):
        self.temp.cleanup()

    def test_jobs_survive_memory_loss_and_reconcile(self):
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("INSERT INTO persons(id,name,relation) VALUES(1,'A','Self')")
            connection.execute("INSERT INTO documents(id,primary_person_id,title,doc_type,rel_path) VALUES(2,1,'Doc','Other','doc.pdf')")
            connection.execute("INSERT INTO ai_runs(id,run_type,model,status) VALUES(3,'structured_extraction','model','running')")
            connection.commit()
        finally:
            connection.close()
        extraction_jobs.save({"job_id": 3, "run_id": 3, "document_id": 2, "status": "running",
                              "phase": "extracting", "message": "Working", "completed": 2, "total": 4,
                              "result": {"items": 2}}, path=self.db_path)
        loaded = extraction_jobs.get(3, path=self.db_path)
        self.assertEqual(loaded["completed"], 2)
        self.assertEqual(loaded["result"], {"items": 2})
        self.assertEqual(extraction_jobs.reconcile_interrupted(path=self.db_path), 1)
        self.assertEqual(extraction_jobs.get(3, path=self.db_path)["status"], "interrupted")
        self.assertEqual(extraction_jobs.reconcile_interrupted(path=self.db_path), 0)

    def test_document_people_editor_preserves_primary_and_validates_links(self):
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Alice','Self'),(2,'Bob','Father')")
            connection.execute("INSERT INTO documents(id,primary_person_id,title,doc_type,rel_path) VALUES(10,1,'Shared','Other','shared.pdf')")
            connection.execute("INSERT INTO document_people(document_id,person_id,role) VALUES(10,1,'patient')")
            connection.commit()
        finally:
            connection.close()

        @contextmanager
        def temporary_db():
            resource = sqlite3.connect(self.db_path)
            resource.row_factory = sqlite3.Row
            try:
                yield resource
            finally:
                resource.close()

        captured = []
        handler = object.__new__(app.H)
        handler.send_json = lambda data, status=200: captured.append((status, data))
        handler.notfound = lambda: captured.append((404, {"error": "Not found"}))
        with patch.object(app, "db_context", temporary_db):
            app.H.set_document_people(handler, 10, {"person_ids": [2]})
            with self.assertRaisesRegex(ValueError, "do not exist"):
                app.H.set_document_people(handler, 10, {"person_ids": [999]})
        connection = sqlite3.connect(self.db_path)
        try:
            links = connection.execute(
                "SELECT person_id,role FROM document_people WHERE document_id=10 ORDER BY person_id"
            ).fetchall()
        finally:
            connection.close()
        self.assertEqual(links, [(1, "patient"), (2, "mentioned")])
        self.assertEqual(captured[0][1]["person_ids"], [1, 2])

    def test_typed_search_filters_people_dates_and_fts_safely(self):
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Alice','Self'),(2,'Bob','Father')")
            connection.execute("INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path) VALUES(10,1,'2026-01-02','Lipid report','Diagnostic / Report','a.pdf')")
            connection.execute("INSERT INTO conditions(id,person_id,name,onset_date) VALUES(11,1,'Hyperlipidemia','2026-01-02'),(12,2,'Hyperlipidemia','2020-01-01')")
            connection.execute("INSERT INTO document_text_sources(id,document_id,kind,origin,content) VALUES(13,10,'native','pdf','LDL cholesterol elevated')")
            connection.commit()
        finally:
            connection.close()
        found = search("Hyperlipidemia", person_id=1, date_from="2025-01-01", path=self.db_path)
        self.assertEqual([(item["type"], item["person_id"]) for item in found], [("condition", 1)])
        fts = search('LDL ***', person_id=1, path=self.db_path)
        self.assertTrue(any(item["type"] == "document_text" for item in fts))


class ProviderRedactionTests(unittest.TestCase):
    def test_public_settings_and_provider_list_hide_secrets(self):
        public = app.public_ai_settings({"text_api_key": "secret", "vision_api_key": "secret2", "_api_key_value": "secret3", "enabled": 1})
        self.assertFalse(any("api_key" in key for key in public))
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.executescript("""CREATE TABLE ai_api_keys(id INTEGER PRIMARY KEY,name TEXT,api_key TEXT);
            CREATE TABLE ai_providers(id INTEGER PRIMARY KEY,name TEXT,is_active INTEGER,text_api_key TEXT,
            vision_api_key TEXT,api_key_id INTEGER); INSERT INTO ai_providers VALUES(1,'Provider',1,'secret','vision',NULL);""")

        @contextmanager
        def fake_context():
            yield connection

        captured = []
        handler = object.__new__(app.H)
        handler.send_json = lambda data, status=200: captured.append(data)
        try:
            with patch.object(app, "db_context", fake_context):
                app.H.list_ai_providers(handler)
        finally:
            connection.close()
        self.assertNotIn("text_api_key", captured[0][0])
        self.assertNotIn("vision_api_key", captured[0][0])


if __name__ == "__main__":
    unittest.main()
