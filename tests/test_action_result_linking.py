from __future__ import annotations

import unittest

from services.tests import candidate_tests_for_action, link_action_to_test, save_test_fact
from tests.support import memory_db


class ActionResultLinkingTests(unittest.TestCase):
    def setUp(self):
        self.c = memory_db()
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Person One','Self')")
        self.c.execute("INSERT INTO documents(id,title) VALUES(10,'Prescription'),(11,'Lab 1'),(12,'Lab 2')")

    def tearDown(self):
        self.c.close()

    def _action(self, title, person_id=1):
        cur = self.c.execute(
            "INSERT INTO actions(person_id,title,order_date,due_date,status,action_type) VALUES(?,?,?,?,?,?)",
            (person_id, title, '2026-05-01', '2026-09-01', 'open', 'followup'))
        return cur.lastrowid

    def test_manual_link_and_unlink(self):
        aid = self._action('Follow up TSH')
        _, _ = save_test_fact(self.c, person_id=1, item={'name': 'TSH', 'status': 'completed', 'test_date': '2026-08-04', 'result_value': '2.1', 'unit': 'mIU/L'}, source_document_id=11, source_text_source_id=None, verification='documented')
        test_id = self.c.execute('SELECT id FROM tests ORDER BY id LIMIT 1').fetchone()['id']

        link_action_to_test(self.c, aid, test_id, actor='user')
        self.assertEqual(self.c.execute('SELECT linked_test_id FROM actions WHERE id=?', (aid,)).fetchone()[0], test_id)
        events = self.c.execute("SELECT event_type FROM action_events WHERE action_id=?", (aid,)).fetchall()
        self.assertEqual([e[0] for e in events], ['linked_to_result'])

        link_action_to_test(self.c, aid, None, actor='user')
        self.assertIsNone(self.c.execute('SELECT linked_test_id FROM actions WHERE id=?', (aid,)).fetchone()[0])
        events = self.c.execute("SELECT event_type FROM action_events WHERE action_id=? ORDER BY id", (aid,)).fetchall()
        self.assertEqual([e[0] for e in events], ['linked_to_result', 'unlinked_result'])

    def test_auto_link_and_relink_to_newer(self):
        aid = self._action('Follow up TVS')
        first, _ = save_test_fact(self.c, person_id=1, item={'name': 'TVS', 'status': 'completed', 'test_date': '2026-06-01'}, source_document_id=11, source_text_source_id=None, verification='documented')
        self.assertEqual(self.c.execute('SELECT linked_test_id FROM actions WHERE id=?', (aid,)).fetchone()[0], first)

        second, _ = save_test_fact(self.c, person_id=1, item={'name': 'TVS', 'status': 'completed', 'test_date': '2026-08-10'}, source_document_id=12, source_text_source_id=None, verification='documented')
        self.assertEqual(self.c.execute('SELECT linked_test_id FROM actions WHERE id=?', (aid,)).fetchone()[0], second)
        events = [e[0] for e in self.c.execute("SELECT event_type FROM action_events WHERE action_id=? ORDER BY id", (aid,)).fetchall()]
        self.assertEqual(events, ['linked_to_result', 'relinked_result'])

    def test_older_result_never_downgrades_link(self):
        aid = self._action('Follow up TVS')
        newer, _ = save_test_fact(self.c, person_id=1, item={'name': 'TVS', 'status': 'completed', 'test_date': '2026-08-10'}, source_document_id=11, source_text_source_id=None, verification='documented')
        older, _ = save_test_fact(self.c, person_id=1, item={'name': 'TVS', 'status': 'completed', 'test_date': '2026-06-01'}, source_document_id=12, source_text_source_id=None, verification='documented')
        self.assertEqual(self.c.execute('SELECT linked_test_id FROM actions WHERE id=?', (aid,)).fetchone()[0], newer)

    def test_candidate_tests_rank_name_matches_first(self):
        aid = self._action('Repeat TVS after dinogest')
        save_test_fact(self.c, person_id=1, item={'name': 'TVS and Folliculometry', 'status': 'completed', 'test_date': '2026-07-23'}, source_document_id=11, source_text_source_id=None, verification='documented')
        save_test_fact(self.c, person_id=1, item={'name': 'CBC', 'status': 'completed', 'test_date': '2026-08-01'}, source_document_id=12, source_text_source_id=None, verification='documented')
        action = dict(self.c.execute('SELECT * FROM actions WHERE id=?', (aid,)).fetchone())
        tests = candidate_tests_for_action(self.c, action)
        self.assertTrue(len(tests) >= 2)
        self.assertEqual(tests[0]['name'], 'TVS and Folliculometry')
        self.assertEqual(tests[-1]['name'], 'CBC')


if __name__ == '__main__':
    unittest.main()
