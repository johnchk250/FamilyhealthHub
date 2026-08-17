from __future__ import annotations

import unittest

from services.intents import (
    backfill_action_intents,
    infer_action_intent,
    reconcile_actions_with_document,
    reconcile_actions_with_medication,
    reconcile_actions_with_visit,
    repair_invalid_auto_satisfactions,
    save_document_action,
    test_match_score as match_score,
)
from services.clinical_state import create_entity
from services.tests import save_test_fact
from services.tests import link_open_actions_to_test
from tests.support import memory_db


class IntentWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.c = memory_db()
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Person One','Self')")
        self.c.execute("INSERT INTO documents(id,primary_person_id,date,title,doc_type,doctor,facility) VALUES(10,1,'2026-05-01','Prescription','Prescription / Visit','Dr Rahman','Clinic A')")

    def tearDown(self):
        self.c.close()

    def test_test_alias_and_compound_matching_is_strong(self):
        self.assertGreaterEqual(match_score('Repeat transvaginal ultrasound', 'TVS and Folliculometry', left_is_action=True), 0.97)
        self.assertLess(match_score('thyroid profile', 'TSH'), 0.97)

    def test_repeat_test_auto_completes_but_review_after_test_does_not(self):
        repeat = self.c.execute(
            "INSERT INTO actions(person_id,title,order_date,status,action_type,provenance) VALUES(1,'Repeat TSH','2026-05-01','open','test','document_extracted')"
        ).lastrowid
        review = self.c.execute(
            "INSERT INTO actions(person_id,title,order_date,status,action_type,provenance) VALUES(1,'Review with doctor after TSH','2026-05-01','open','followup','document_extracted')"
        ).lastrowid
        backfill_action_intents(self.c)
        tid, _ = save_test_fact(
            self.c, person_id=1,
            item={'name':'Thyroid stimulating hormone','status':'completed','test_date':'2026-06-01','result_value':'2.1'},
            source_document_id=None, source_text_source_id=None, verification='documented'
        )
        repeat_row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(repeat,)).fetchone())
        review_row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(review,)).fetchone())
        self.assertEqual(repeat_row['status'], 'done')
        self.assertEqual(repeat_row['linked_test_id'], tid)
        self.assertEqual(repeat_row['satisfied_by_type'], 'test')
        self.assertEqual(review_row['status'], 'open')
        self.assertEqual(review_row['linked_test_id'], tid)

    def test_scheduled_document_task_remains_current_attention(self):
        aid = self.c.execute(
            "INSERT INTO actions(person_id,title,order_date,status,action_type,source_document_id,verification,provenance) VALUES(1,'Bring old records','2026-05-01','scheduled','task',10,'documented','document_extracted')"
        ).lastrowid
        backfill_action_intents(self.c)
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(row['attention_state'], 'active')

    def test_document_recommendation_without_concrete_target_moves_to_background(self):
        aid = self.c.execute(
            "INSERT INTO actions(person_id,title,order_date,status,action_type,source_document_id,verification,provenance) VALUES(1,'Continue general lifestyle advice','2026-05-01','open','task',10,'documented','document_extracted')"
        ).lastrowid
        stats = backfill_action_intents(self.c)
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(row['attention_state'], 'background')
        self.assertEqual(row['status'], 'open')
        self.assertGreaterEqual(stats['backgrounded'], 1)

    def test_repeated_same_document_intent_merges_and_preserves_sources(self):
        first = save_document_action(
            self.c, person_id=1,
            item={'title':'Return to cardiology','action_type':'followup','order_date':'2026-05-01'},
            source_document_id=10, source_text_source_id=None, verification='documented'
        )
        self.c.execute("INSERT INTO documents(id,primary_person_id,date,title,doc_type,doctor,facility) VALUES(11,1,'2026-05-20','Follow-up note','Prescription / Visit','Dr Rahman','Clinic A')")
        second = save_document_action(
            self.c, person_id=1,
            item={'title':'Return to cardiology','action_type':'followup','order_date':'2026-05-20'},
            source_document_id=11, source_text_source_id=None, verification='documented'
        )
        self.assertTrue(first['created'])
        self.assertTrue(second['merged'])
        self.assertEqual(first['action_id'], second['action_id'])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM actions').fetchone()[0], 1)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM action_sources WHERE action_id=?',(first['action_id'],)).fetchone()[0], 2)

    def test_test_action_is_suppressed_when_same_document_has_ordered_test(self):
        self.c.execute("INSERT INTO tests(person_id,name,status,ordered_date,source_document_id,order_source_document_id) VALUES(1,'TVS','ordered','2026-05-01',10,10)")
        saved = save_document_action(
            self.c, person_id=1,
            item={'title':'Repeat TVS','action_type':'test','order_date':'2026-05-01'},
            source_document_id=10, source_text_source_id=None, verification='documented'
        )
        self.assertIsNotNone(saved['represented_by_test_id'])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM actions').fetchone()[0], 0)


    def test_medication_action_is_suppressed_when_same_document_already_has_medication_fact(self):
        self.c.execute(
            "INSERT INTO medications(person_id,name,status,start_date,source_document_id,verification) VALUES(1,'Metformin','active','2026-05-01',10,'documented')"
        )
        saved = save_document_action(
            self.c, person_id=1,
            item={'title':'Start Metformin','action_type':'medication','order_date':'2026-05-01'},
            source_document_id=10, source_text_source_id=None, verification='documented'
        )
        self.assertIsNotNone(saved['represented_by_medication_id'])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM actions').fetchone()[0], 0)

    def test_later_medication_stop_satisfies_matching_pending_intent(self):
        aid = save_document_action(
            self.c, person_id=1,
            item={'title':'Stop Metformin','action_type':'medication','order_date':'2026-05-01'},
            source_document_id=10, source_text_source_id=None, verification='documented'
        )['action_id']
        created = create_entity(
            self.c, 'medication',
            {'person_id':1,'name':'Metformin','status':'discontinued','end_date':'2026-06-01','_semantic_event':'medication_stop'},
            actor='test', reason='later medication stop evidence'
        )
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(row['status'], 'done')
        self.assertEqual(row['satisfied_by_type'], 'medication')
        self.assertEqual(row['satisfied_by_id'], created['entity_id'])

    def test_later_medication_change_satisfies_matching_pending_intent(self):
        med = create_entity(
            self.c, 'medication',
            {'person_id':1,'name':'Metformin','strength':'500 mg','status':'active','start_date':'2026-01-01','_semantic_event':'medication_start'},
            actor='test', reason='initial medication course'
        )
        aid = save_document_action(
            self.c, person_id=1,
            item={'title':'Change Metformin dose','action_type':'medication','order_date':'2026-05-01'},
            source_document_id=10, source_text_source_id=None, verification='documented'
        )['action_id']
        changed = create_entity(
            self.c, 'medication',
            {'person_id':1,'name':'Metformin','strength':'850 mg','status':'active','start_date':'2026-06-01','_semantic_event':'medication_change'},
            actor='test', reason='later dose change evidence'
        )
        self.assertEqual(changed['entity_id'], med['entity_id'])
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(row['status'], 'done')
        self.assertEqual(row['satisfied_by_type'], 'medication')
        self.assertEqual(row['satisfied_by_id'], med['entity_id'])
        self.assertEqual(self.c.execute('SELECT strength FROM medications WHERE id=?',(med['entity_id'],)).fetchone()[0], '850 mg')

    def test_matching_later_visit_can_satisfy_specific_followup(self):
        aid = save_document_action(
            self.c, person_id=1,
            item={'title':'Follow up with Dr Rahman','action_type':'followup','order_date':'2026-05-01'},
            source_document_id=10, source_text_source_id=None, verification='documented'
        )['action_id']
        self.c.execute("INSERT INTO visits(id,person_id,visit_date,doctor,facility) VALUES(20,1,'2026-06-02','Dr Rahman','Clinic A')")
        changed = reconcile_actions_with_visit(self.c, 20)
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(changed, 1)
        self.assertEqual(row['status'], 'done')
        self.assertEqual(row['satisfied_by_type'], 'visit')

    def test_scheduled_followup_rejects_initiating_and_pre_due_visits(self):
        aid = self.c.execute(
            """INSERT INTO actions(person_id,title,order_date,due_date,status,action_type,source_document_id,provenance)
               VALUES(1,'Follow up with Dr Rahman','2026-06-07','2026-08-07','scheduled','followup',10,'document_extracted')"""
        ).lastrowid
        from services.intents import refresh_action_metadata
        refresh_action_metadata(self.c, aid)
        self.c.execute("INSERT INTO visits(id,person_id,visit_date,doctor,facility) VALUES(21,1,'2026-06-07','Dr Rahman','Clinic A')")
        self.c.execute("INSERT INTO visits(id,person_id,visit_date,doctor,facility) VALUES(22,1,'2026-07-15','Dr Rahman','Clinic A')")
        self.assertEqual(reconcile_actions_with_visit(self.c, 21), 0)
        self.assertEqual(reconcile_actions_with_visit(self.c, 22), 0)
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(row['status'], 'scheduled')
        self.assertIsNone(row['satisfied_by_id'])

    def test_scheduled_document_cannot_close_before_due_date(self):
        aid = self.c.execute(
            """INSERT INTO actions(person_id,title,order_date,due_date,status,action_type,source_document_id,provenance)
               VALUES(1,'Upload MRI report','2026-05-01','2026-08-01','scheduled','document',10,'document_extracted')"""
        ).lastrowid
        from services.intents import refresh_action_metadata
        refresh_action_metadata(self.c, aid)
        self.c.execute("INSERT INTO documents(id,primary_person_id,date,title,doc_type) VALUES(12,1,'2026-07-15','MRI brain report','Diagnostic / Report')")
        self.assertEqual(reconcile_actions_with_document(self.c, 12), 0)
        self.assertEqual(self.c.execute('SELECT status FROM actions WHERE id=?',(aid,)).fetchone()[0], 'scheduled')

    def test_scheduled_test_cannot_close_from_pre_due_result(self):
        aid = self.c.execute(
            """INSERT INTO actions(person_id,title,order_date,due_date,status,action_type,provenance)
               VALUES(1,'Repeat TSH','2026-05-01','2026-08-01','scheduled','test','document_extracted')"""
        ).lastrowid
        self.c.execute("INSERT INTO tests(id,person_id,name,status,test_date,completed_date) VALUES(30,1,'TSH','completed','2026-07-15','2026-07-15')")
        from services.intents import refresh_action_metadata
        refresh_action_metadata(self.c, aid)
        link_open_actions_to_test(self.c, 30)
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(row['status'], 'scheduled')

    def test_scheduled_medication_cannot_close_from_pre_due_evidence(self):
        aid = self.c.execute(
            """INSERT INTO actions(person_id,title,order_date,due_date,status,action_type,provenance)
               VALUES(1,'Stop Metformin','2026-05-01','2026-08-01','scheduled','medication','document_extracted')"""
        ).lastrowid
        from services.intents import refresh_action_metadata
        refresh_action_metadata(self.c, aid)
        create_entity(
            self.c, 'medication',
            {'person_id':1,'name':'Metformin','status':'discontinued','end_date':'2026-07-15','_semantic_event':'medication_stop'},
            actor='test', reason='pre-due medication evidence'
        )
        self.assertEqual(self.c.execute('SELECT status FROM actions WHERE id=?',(aid,)).fetchone()[0], 'scheduled')

    def test_historical_invalid_auto_completion_is_reopened_once(self):
        aid = self.c.execute(
            """INSERT INTO actions(person_id,title,order_date,due_date,status,action_type,provenance,
                      completion_evidence,outcome_reason,resolved_at,completed_at,satisfied_by_type,satisfied_by_id,attention_state)
               VALUES(1,'Follow up with Dr Rahman','2026-06-07','2026-08-07','done','followup','document_extracted',
                      'Automatically satisfied by visit #21.','Satisfied automatically from later canonical evidence.',
                      '2026-06-07T12:00:00','2026-06-07T12:00:00','visit',21,'background')"""
        ).lastrowid
        self.c.execute(
            """INSERT INTO action_events(action_id,event_type,from_status,to_status,occurred_at,evidence,details_json)
               VALUES(?,?,?,?,?,?,?)""",
            (aid,'auto_satisfied','scheduled','done','2026-06-07T12:00:00','Automatically satisfied by visit #21.',
             '{"evidence_type":"visit","evidence_id":21,"match_confidence":0.98}')
        )
        stats = repair_invalid_auto_satisfactions(self.c)
        self.assertEqual(stats['repaired'], 1)
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(row['status'], 'scheduled')
        self.assertEqual(row['attention_state'], 'active')
        for field in ('completion_evidence','outcome_reason','resolved_at','completed_at','satisfied_by_type','satisfied_by_id','match_confidence'):
            self.assertIsNone(row[field], field)
        self.assertEqual(self.c.execute("SELECT event_type FROM action_events WHERE action_id=? ORDER BY id DESC LIMIT 1", (aid,)).fetchone()[0], 'auto_satisfaction_reversed')
        self.assertEqual(repair_invalid_auto_satisfactions(self.c)['repaired'], 0)

    def test_uploaded_matching_document_satisfies_document_intent(self):
        aid = save_document_action(
            self.c, person_id=1,
            item={'title':'Upload MRI report','action_type':'document','order_date':'2026-05-01'},
            source_document_id=10, source_text_source_id=None, verification='documented'
        )['action_id']
        self.c.execute("INSERT INTO documents(id,primary_person_id,date,title,doc_type) VALUES(12,1,'2026-06-10','MRI brain report','Diagnostic / Report')")
        changed = reconcile_actions_with_document(self.c, 12)
        row = dict(self.c.execute('SELECT * FROM actions WHERE id=?',(aid,)).fetchone())
        self.assertEqual(changed, 1)
        self.assertEqual(row['status'], 'done')
        self.assertEqual(row['satisfied_by_type'], 'document')


if __name__ == '__main__':
    unittest.main()
