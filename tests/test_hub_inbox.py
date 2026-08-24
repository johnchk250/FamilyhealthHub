from __future__ import annotations

import gc
import hashlib
import json
import sqlite3
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from app import create_server
import app as app_module
import core.db
import hub_inbox
import init_db
import storage


def _multipart(fields: dict, files: dict, boundary: str = "testboundary123") -> bytes:
    lines = []
    for name, value in fields.items():
        lines.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
    for name, (filename, content) in files.items():
        lines.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: application/pdf\r\n\r\n".encode() + content + b"\r\n"
        )
    lines.append(f"--{boundary}--\r\n".encode())
    return b"".join(lines)


class TestHubInbox(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.td.name)
        self.data_home = self.root / "data"
        self.db_path = self.data_home / "health.db"
        self.mega = self.root / "mega"

        self.patches = [
            patch.object(storage, "DATA_HOME", self.data_home),
            patch.object(storage, "DB_PATH", self.db_path),
            patch.object(storage, "BACKUPS", self.data_home / "backups"),
            patch.object(storage, "MEDICAL", self.data_home / "medical_files"),
            patch.object(storage, "EXPORTS", self.data_home / "exports"),
            patch.object(storage, "AI_LOGS", self.data_home / "ai_logs"),
            patch.object(storage, "TEMP", self.data_home / "temp"),
            patch.object(core.db, "DB_PATH", self.db_path),
            patch.object(init_db, "DB_PATH", self.db_path),
            patch.object(init_db, "BACKUPS", self.data_home / "backups"),
            patch.object(app_module, "DATA_HOME", self.data_home),
            patch.object(app_module, "MEDICAL", self.data_home / "medical_files"),
        ]
        for p in self.patches:
            p.start()

        storage.ensure_dirs()
        init_db.initialize()

        self.server = create_server(0)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        import threading
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        with closing_conn() as c:
            c.execute(
                "INSERT INTO persons(name,relation,is_patient) VALUES(?,?,1)",
                ("Rajia Sultana", "self"),
            )

        self.mega.mkdir(parents=True, exist_ok=True)
        self.doc = self.mega / "Rajia Sultana" / "2026-08-01 - Rajia Sultana - Test Prescription.pdf"
        self.doc.parent.mkdir(parents=True, exist_ok=True)
        self.content = b"%PDF-1.4 test prescription content"
        self.doc.write_bytes(self.content)
        self.rel = "Rajia Sultana\\2026-08-01 - Rajia Sultana - Test Prescription.pdf"
        hub_inbox.save_manifest({
            "format_version": 1,
            "generated": "2026-08-23T12:00:00",
            "items": [{
                "rel": self.rel,
                "person": "Rajia Sultana",
                "path": str(self.doc),
                "sha256": hashlib.sha256(self.content).hexdigest(),
                "size_mb": round(len(self.content) / (1024 * 1024), 2),
            }],
            "ignored": [],
        })

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for p in self.patches:
            p.stop()
        gc.collect()
        self.td.cleanup()

    def _get(self, path, token=True):
        req = urllib.request.Request(self.base + path)
        if token:
            req.add_header("X-FHH-Token", self.server.api_token)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def _post(self, path, body, token=True):
        data = json.dumps(body).encode()
        req = urllib.request.Request(
            self.base + path, data=data, method="POST",
            headers={"Content-Type": "application/json"},
        )
        if token:
            req.add_header("X-FHH-Token", self.server.api_token)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def _person_id(self):
        with closing_conn() as c:
            return c.execute("SELECT id FROM persons WHERE name=?", ("Rajia Sultana",)).fetchone()[0]

    def test_list_requires_auth(self):
        status, _ = self._get("/api/hub/inbox", token=False)
        self.assertEqual(status, 401)

    def test_list_matches_person_and_flags_missing(self):
        status, d = self._get("/api/hub/inbox")
        self.assertEqual(status, 200)
        self.assertEqual(len(d["items"]), 1)
        self.assertEqual(d["items"][0]["person"], "Rajia Sultana")
        self.assertEqual(d["items"][0]["person_id"], self._person_id())
        self.assertTrue(d["items"][0]["exists"])
        self.assertEqual(d["ignored"], [])

    def test_ignore_hides_from_items_and_restore_returns(self):
        status, d = self._post("/api/hub/inbox/ignore", {"rel": self.rel})
        self.assertEqual(status, 200)
        self.assertIn(self.rel, d["ignored"])
        _, listed = self._get("/api/hub/inbox")
        self.assertEqual(listed["items"], [])
        self.assertEqual(listed["ignored"], [self.rel])
        status, d = self._post("/api/hub/inbox/restore", {"rel": self.rel})
        self.assertEqual(status, 200)
        _, listed = self._get("/api/hub/inbox")
        self.assertEqual(len(listed["items"]), 1)

    def test_import_creates_document_and_clears_item(self):
        pid = self._person_id()
        status, d = self._post("/api/hub/import", {
            "path": str(self.doc), "person_id": pid,
            "date": "2026-08-01", "doc_type": "Prescription / Visit",
        })
        self.assertEqual(status, 200)
        self.assertTrue(d["ok"])
        self.assertFalse(d["duplicate_of"])
        stored = self.data_home / "medical_files" / d["path"]
        self.assertTrue(stored.exists())
        self.assertEqual(stored.read_bytes(), self.content)
        manifest = hub_inbox.load_manifest()
        self.assertEqual(manifest["items"], [])
        with closing_conn() as c:
            row = c.execute(
                "SELECT title,primary_person_id,sha256,notes FROM documents WHERE id=?",
                (d["document_id"],),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[1], pid)
        self.assertEqual(row[2], hashlib.sha256(self.content).hexdigest())
        self.assertIn("Hub", row[3])

    def test_import_rejects_path_outside_manifest(self):
        stranger = self.root / "unrelated.pdf"
        stranger.write_bytes(b"nope")
        status, d = self._post("/api/hub/import", {
            "path": str(stranger), "person_id": self._person_id(),
        })
        self.assertEqual(status, 400)
        self.assertIn("manifest", d.get("error", ""))

    def test_import_missing_staged_file(self):
        hub_inbox.save_manifest({
            "format_version": 1,
            "generated": None,
            "items": [{
                "rel": "Gone\\x.pdf", "person": "Rajia Sultana",
                "path": str(self.root / "gone.pdf"), "sha256": "x", "size_mb": 0,
            }],
            "ignored": [],
        })
        status, d = self._post("/api/hub/import", {
            "path": str(self.root / "gone.pdf"), "person_id": self._person_id(),
        })
        self.assertEqual(status, 400)

    def test_hub_file_serves_staged_document(self):
        import urllib.parse
        url = self.base + "/api/hub/file?path=" + urllib.parse.quote(str(self.doc))
        req = urllib.request.Request(url)
        req.add_header("X-FHH-Token", self.server.api_token)
        with urllib.request.urlopen(req) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers["Content-Type"], "application/pdf")
            self.assertEqual(r.read(), self.content)

    def test_hub_file_accepts_query_token(self):
        import urllib.parse
        url = self.base + "/api/hub/file?path=" + urllib.parse.quote(str(self.doc)) + "&token=" + urllib.parse.quote(self.server.api_token)
        with urllib.request.urlopen(url) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.read(), self.content)

    def test_hub_file_without_any_token_is_unauthorized(self):
        import urllib.parse
        url = self.base + "/api/hub/file?path=" + urllib.parse.quote(str(self.doc))
        try:
            urllib.request.urlopen(url)
            self.fail("expected 401")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)

    def test_capability_endpoint_returns_token_when_authorized(self):
        req = urllib.request.Request(self.base + "/api/auth/capability")
        req.add_header("X-FHH-Token", self.server.api_token)
        with urllib.request.urlopen(req) as r:
            d = json.loads(r.read())
        self.assertTrue(d["ok"])
        self.assertEqual(d["token"], self.server.api_token)

    def test_capability_endpoint_requires_auth(self):
        try:
            urllib.request.urlopen(self.base + "/api/auth/capability")
            self.fail("expected 401")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)

    def test_preview_start_and_fetch_roundtrip(self):
        import urllib.parse
        body = _multipart({}, {"file": ("notes.pdf", b"%PDF-preview-bytes")})
        req = urllib.request.Request(
            self.base + "/api/preview/start", data=body, method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=testboundary123"},
        )
        req.add_header("X-FHH-Token", self.server.api_token)
        with urllib.request.urlopen(req) as r:
            d = json.loads(r.read())
        self.assertTrue(d["ok"])
        self.assertRegex(d["id"], r"^[0-9a-f]{12}$")
        fetch = self.base + d["url"] + "?token=" + urllib.parse.quote(self.server.api_token)
        with urllib.request.urlopen(fetch) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers["Content-Type"], "application/pdf")
            self.assertEqual(r.read(), b"%PDF-preview-bytes")

    def test_preview_requires_token_and_rejects_bad_id(self):
        import urllib.parse
        body = _multipart({}, {"file": ("notes.pdf", b"x")})
        req = urllib.request.Request(
            self.base + "/api/preview/start", data=body, method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=testboundary123"},
        )
        req.add_header("X-FHH-Token", self.server.api_token)
        with urllib.request.urlopen(req) as r:
            d = json.loads(r.read())
        try:
            urllib.request.urlopen(self.base + d["url"])
            self.fail("expected 401")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)
        fetch = self.base + "/api/preview/zzzzzzzzzzzz?token=" + urllib.parse.quote(self.server.api_token)
        try:
            urllib.request.urlopen(fetch)
            self.fail("expected 404")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 404)

    def test_hub_file_rejects_path_outside_manifest(self):
        import urllib.parse
        stranger = self.root / "unrelated.pdf"
        stranger.write_bytes(b"nope")
        url = self.base + "/api/hub/file?path=" + urllib.parse.quote(str(stranger))
        req = urllib.request.Request(url)
        req.add_header("X-FHH-Token", self.server.api_token)
        try:
            urllib.request.urlopen(req)
            self.fail("expected 400")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 400)

    def test_upload_with_hub_path_removes_manifest_item(self):
        pid = self._person_id()
        body = _multipart(
            {"person_id": str(pid), "date": "2026-08-01",
             "title": "Via form", "hub_path": str(self.doc)},
            {"file": ("test.pdf", self.content)},
        )
        req = urllib.request.Request(
            self.base + "/api/upload", data=body, method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=testboundary123"},
        )
        req.add_header("X-FHH-Token", self.server.api_token)
        with urllib.request.urlopen(req) as r:
            d = json.loads(r.read())
        self.assertTrue(d["ok"])
        self.assertTrue(d["removed_from_hub_inbox"])
        self.assertEqual(hub_inbox.load_manifest()["items"], [])

    def test_upload_still_works_after_refactor(self):
        pid = self._person_id()
        body = _multipart(
            {"person_id": str(pid), "date": "2026-08-02", "title": "Refactor smoke",
             "companion_text": "literal text"},
            {"file": ("smoke.pdf", b"%PDF-1.4 smoke")},
        )
        req = urllib.request.Request(
            self.base + "/api/upload", data=body, method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary=testboundary123"},
        )
        req.add_header("X-FHH-Token", self.server.api_token)
        with urllib.request.urlopen(req) as r:
            d = json.loads(r.read())
        self.assertTrue(d["ok"])
        with closing_conn() as c:
            n = c.execute(
                "SELECT COUNT(*) FROM document_text_sources WHERE document_id=?",
                (d["document_id"],),
            ).fetchone()[0]
        self.assertEqual(n, 1)


def closing_conn():
    conn = sqlite3.connect(storage.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


from contextlib import contextmanager
closing_conn = contextmanager(closing_conn)


if __name__ == "__main__":
    unittest.main(verbosity=2)
