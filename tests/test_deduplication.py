from __future__ import annotations

import unittest

from services.records import find_exact_condition, find_exact_medication
from services.tests import save_test_fact
from tests.support import memory_db


class DeduplicationTests(unittest.TestCase):
    def setUp(self):
        self.c = memory_db()
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Person One','Self'),(2,'Person Two','Partner')")
        self.c.execute("INSERT INTO documents(id,title) VALUES(10,'Prescription'),(11,'Lab result')")

    def tearDown(self):
        self.c.close()

    def test_result_links_to_same_patients_open_order(self):
        order_id, linked = save_test_fact(
            self.c, person_id=1,
            item={'name': 'HbA1c', 'status': 'ordered', 'test_date': '2026-08-01'},
            source_document_id=10, source_text_source_id=None, verification='documented')
        self.assertFalse(linked)

        result_id, linked = save_test_fact(
            self.c, person_id=1,
            item={'name': 'HbA1c', 'status': 'completed', 'test_date': '2026-08-05', 'result_value': '6.8', 'unit': '%'},
            source_document_id=11, source_text_source_id=None, verification='documented')
        self.assertTrue(linked)
        self.assertEqual(result_id, order_id)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM tests WHERE person_id=1').fetchone()[0], 1)
        row = self.c.execute('SELECT * FROM tests WHERE id=?', (order_id,)).fetchone()
        self.assertEqual(row['status'], 'completed')
        self.assertEqual(row['order_source_document_id'], 10)
        self.assertEqual(row['result_source_document_id'], 11)

    def test_same_test_for_different_person_is_never_linked(self):
        save_test_fact(self.c, person_id=1, item={'name': 'CBC', 'status': 'ordered'}, source_document_id=10, source_text_source_id=None, verification='documented')
        other_id, linked = save_test_fact(self.c, person_id=2, item={'name': 'CBC', 'status': 'completed', 'result_text': 'Normal'}, source_document_id=11, source_text_source_id=None, verification='documented')
        self.assertFalse(linked)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM tests').fetchone()[0], 2)
        self.assertEqual(self.c.execute('SELECT person_id FROM tests WHERE id=?', (other_id,)).fetchone()[0], 2)

    def test_exact_condition_duplicate_can_link_without_new_row(self):
        self.c.execute("INSERT INTO conditions(person_id,name,status,onset_date) VALUES(1,'Hypertension','chronic','2020-01-01')")
        found = find_exact_condition(self.c, 1, {'name': ' hypertension ', 'status': 'chronic', 'onset_date': '2020-01-01'})
        self.assertIsNotNone(found)
        self.assertEqual(found['id'], 1)
        self.assertIsNone(find_exact_condition(self.c, 2, {'name': 'Hypertension', 'status': 'chronic', 'onset_date': '2020-01-01'}))

    def test_medication_dose_change_is_not_deduplicated(self):
        self.c.execute("INSERT INTO medications(person_id,name,strength,schedule,status,start_date) VALUES(1,'Metformin','500 mg','BID','active','2026-01-01')")
        same = find_exact_medication(self.c, 1, {'name': 'Metformin', 'strength': '500 mg', 'schedule': 'BID', 'status': 'active', 'start_date': '2026-01-01'})
        changed = find_exact_medication(self.c, 1, {'name': 'Metformin', 'strength': '1000 mg', 'schedule': 'BID', 'status': 'active', 'start_date': '2026-01-01'})
        self.assertIsNotNone(same)
        self.assertIsNone(changed)

    def test_legacy_status_aliases_deduplicate_without_rewriting_legacy_row(self):
        self.c.execute("INSERT INTO conditions(person_id,name,status,onset_date) VALUES(1,'Old condition','historical','2020-01-01')")
        cond = find_exact_condition(self.c, 1, {'name':'Old condition','status':'resolved','onset_date':'2020-01-01'})
        self.assertIsNotNone(cond)
        self.assertEqual(cond['status'], 'historical')

        self.c.execute("INSERT INTO medications(person_id,name,strength,schedule,status,start_date) VALUES(1,'Legacy Med','5 mg','daily','stopped','2021-01-01')")
        med = find_exact_medication(self.c, 1, {'name':'Legacy Med','strength':'5 mg','schedule':'daily','status':'discontinued','start_date':'2021-01-01'})
        self.assertIsNotNone(med)
        self.assertEqual(med['status'], 'stopped')


if __name__ == '__main__':
    unittest.main()
