from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import _build_upload_destination


class UploadSecurityTests(unittest.TestCase):
    def test_upload_destination_uses_validated_date_and_stays_inside_vault(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "medical_files"
            date, destination = _build_upload_destination(root, "Alice Smith", "2026-08-16", "CBC", "report.pdf")

            self.assertEqual(date, "2026-08-16")
            self.assertEqual(destination, root.resolve() / "Alice_Smith" / "2026" / "2026-08-16 - CBC.pdf")
            destination.relative_to(root.resolve())

    def test_upload_destination_rejects_path_traversal_date(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "medical_files"
            with self.assertRaisesRegex(ValueError, "Document date must use YYYY-MM-DD"):
                _build_upload_destination(root, "Alice Smith", "2024\\..\\..\\outside", "Report", "report.pdf")


if __name__ == "__main__":
    unittest.main()
