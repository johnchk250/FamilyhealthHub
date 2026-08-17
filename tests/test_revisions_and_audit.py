from __future__ import annotations

import json
import unittest

from services.actions import record_action_event
from services.medications import update_medication_status
from services.tests import transition_test
from tests.support import memory_db


class RevisionsAndAuditTests(unittest.TestCase):
    def setUp(self):
        self.c = memory_db()
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Person One','Self')")
        self.c.execute("INSERT INTO documents(id,title) VALUES(10,'Source')")

    def tearDown(self):
        self.c.close()

    def test_medication_status_change_writes_before_after_revision(self):
        cur = self.c.execute("INSERT INTO medications(person_id,name,status,source_document_id) VALUES(1,'Medicine A','active',10)")
        update_medication_status(self.c, cur.lastrowid, 'on_hold')
        rev = self.c.execute("SELECT * FROM record_revisions WHERE entity_type='medication' AND entity_id=?", (cur.lastrowid,)).fetchone()
        before = json.loads(rev['before_json'])
        after = json.loads(rev['after_json'])
        self.assertEqual(before['status'], 'active')
        self.assertEqual(after['status'], 'on_hold')

    def test_test_transition_writes_revision_and_lifecycle_date(self):
        cur = self.c.execute("INSERT INTO tests(person_id,name,status,ordered_date,source_document_id) VALUES(1,'TSH','ordered','2026-08-01',10)")
        transition_test(self.c, cur.lastrowid, 'scheduled', event_date='2026-08-03')
        row = self.c.execute('SELECT * FROM tests WHERE id=?', (cur.lastrowid,)).fetchone()
        self.assertEqual(row['status'], 'scheduled')
        self.assertEqual(row['scheduled_date'], '2026-08-03')
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM record_revisions WHERE entity_type='test' AND entity_id=?", (cur.lastrowid,)).fetchone()[0], 1)

    def test_action_event_records_from_to_and_due_dates(self):
        cur = self.c.execute("INSERT INTO actions(person_id,title,due_date,status) VALUES(1,'Follow up','2026-08-10','open')")
        old = dict(self.c.execute('SELECT * FROM actions WHERE id=?', (cur.lastrowid,)).fetchone())
        record_action_event(self.c, cur.lastrowid, 'deferred', old, 'deferred', reason='Clinic rescheduled', new_due_date='2026-08-20')
        ev = self.c.execute('SELECT * FROM action_events WHERE action_id=?', (cur.lastrowid,)).fetchone()
        self.assertEqual(ev['from_status'], 'open')
        self.assertEqual(ev['to_status'], 'deferred')
        self.assertEqual(ev['previous_due_date'], '2026-08-10')
        self.assertEqual(ev['new_due_date'], '2026-08-20')


if __name__ == '__main__':
    unittest.main()
