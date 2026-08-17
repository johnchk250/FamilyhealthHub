from __future__ import annotations

import sqlite3
import unittest

import init_db
from app import is_change_request
from services.medications import bulk_update_medication_course


class MedicationCourseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript(init_db.BASE_SCHEMA)
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Alice','Self'),(2,'Bob','Father')")
        self.c.executemany(
            """INSERT INTO medications(id,person_id,name,strength,schedule,duration,status,start_date,notes,verification)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            [
                (1, 1, 'Metformin', '10 mg', '1 daily', '10 days', 'active', '2026-08-01', None, 'documented'),
                (2, 1, 'Drug B', '20 mg', '2 daily', '10 days', 'active', '2026-08-01', 'Take after food.', 'documented'),
                (3, 1, 'Drug C', '5 mg', 'night', '1 month', 'discontinued', '2026-07-01', None, 'documented'),
                (4, 2, 'Drug D', '5 mg', 'daily', '7 days', 'active', '2026-08-01', None, 'documented'),
            ],
        )
        self.c.commit()

    def tearDown(self):
        self.c.close()

    def test_complete_multiple_medications_one_course_without_reason(self):
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,order_date,status,priority,action_type,intent_kind,provenance,attention_state)
               VALUES(20,1,'Finish Metformin','2026-08-01','open','normal','medication','medication','user_entered','active')"""
        )
        result = bulk_update_medication_course(
            self.c, [1, 2], 'completed', event_date='2026-08-11', actor='user_bulk_course'
        )
        self.assertEqual(result['count'], 2)
        rows = self.c.execute("SELECT id,status,end_date,notes FROM medications WHERE id IN (1,2) ORDER BY id").fetchall()
        self.assertEqual([r['status'] for r in rows], ['completed', 'completed'])
        self.assertEqual([r['end_date'] for r in rows], ['2026-08-11', '2026-08-11'])
        self.assertIsNone(rows[0]['notes'])
        self.assertEqual(rows[1]['notes'], 'Take after food.')
        revisions = self.c.execute(
            "SELECT COUNT(*) FROM record_revisions WHERE entity_type='medication' AND entity_id IN (1,2)"
        ).fetchone()[0]
        self.assertEqual(revisions, 2)
        action = self.c.execute("SELECT status,satisfied_by_type,satisfied_by_id FROM actions WHERE id=20").fetchone()
        self.assertEqual(action['status'], 'done')
        self.assertEqual(action['satisfied_by_type'], 'medication')
        self.assertEqual(action['satisfied_by_id'], 1)

    def test_one_shared_early_stop_reason_is_appended_without_destroying_notes(self):
        result = bulk_update_medication_course(
            self.c, [1, 2], 'discontinued', event_date='2026-08-05',
            reason='Doctor stopped both because of intolerance.', actor='user_bulk_course'
        )
        self.assertEqual(result['count'], 2)
        rows = self.c.execute("SELECT id,status,end_date,notes FROM medications WHERE id IN (1,2) ORDER BY id").fetchall()
        self.assertTrue(all(r['status'] == 'discontinued' for r in rows))
        self.assertTrue(all(r['end_date'] == '2026-08-05' for r in rows))
        self.assertIn('Doctor stopped both because of intolerance.', rows[0]['notes'])
        self.assertIn('Take after food.', rows[1]['notes'])
        self.assertIn('Doctor stopped both because of intolerance.', rows[1]['notes'])

    def test_validation_happens_before_any_partial_update(self):
        with self.assertRaises(ValueError):
            bulk_update_medication_course(self.c, [1, 3], 'completed', event_date='2026-08-11')
        row = self.c.execute("SELECT status,end_date FROM medications WHERE id=1").fetchone()
        self.assertEqual(row['status'], 'active')
        self.assertIsNone(row['end_date'])

    def test_bulk_course_must_be_one_person(self):
        with self.assertRaises(ValueError):
            bulk_update_medication_course(self.c, [1, 4], 'completed', event_date='2026-08-11')

    def test_natural_medication_completion_statement_routes_to_change_planner(self):
        self.assertTrue(is_change_request('The 10 day medication course is finished now.'))
        self.assertTrue(is_change_request('These tablets are all completed; update the record.'))
        self.assertFalse(is_change_request('Which medications were completed last year?'))


if __name__ == '__main__':
    unittest.main()
