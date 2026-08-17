from __future__ import annotations

import unittest

from services.tests import save_test_fact
from tests.support import memory_db


class RealWorkflowValidationTests(unittest.TestCase):
    """Deterministic stand-ins for the real-care dogfooding flows in the enhancement plan."""

    def test_prescription_order_then_lab_result_closes_same_investigation(self):
        c = memory_db()
        try:
            c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Patient','Self')")
            c.execute("INSERT INTO documents(id,title) VALUES(1,'Doctor prescription'),(2,'Lab report')")
            test_id, linked = save_test_fact(c, person_id=1,
                item={'name':'TSH','status':'ordered','test_date':'2026-08-01'},
                source_document_id=1, source_text_source_id=None, verification='documented')
            self.assertFalse(linked)
            result_id, linked = save_test_fact(c, person_id=1,
                item={'name':'TSH','status':'completed','test_date':'2026-08-04','result_value':'2.1','unit':'mIU/L'},
                source_document_id=2, source_text_source_id=None, verification='documented')
            self.assertTrue(linked)
            self.assertEqual(result_id, test_id)
            row = c.execute('SELECT * FROM tests WHERE id=?', (test_id,)).fetchone()
            self.assertEqual(row['status'], 'completed')
            self.assertEqual(row['order_source_document_id'], 1)
            self.assertEqual(row['result_source_document_id'], 2)
        finally:
            c.close()


if __name__ == '__main__':
    unittest.main()
