from __future__ import annotations

import sqlite3
import unittest

import init_db
from services.clinical_state import (
    create_entity,
    reclassify_entity,
    resolve_entity,
    backfill_legacy_investigation_actions,
)
from services.ai_change_plans import create_change_plan, apply_change_plan, ChangePlanValidationError
from services.record_state import current_record_clause


class ClinicalStateV5Tests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript(init_db.BASE_SCHEMA)
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Alice','Self'),(2,'Bob','Father')")
        self.c.execute(
            "INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path) VALUES(10,1,'2026-05-08','Prescription','Prescription / Visit','rx.pdf')"
        )
        self.c.execute(
            "INSERT INTO document_text_sources(id,document_id,kind,origin,content,verification) VALUES(11,10,'native_text','local_parser','Repeat TSH','documented')"
        )
        self.c.commit()

    def tearDown(self):
        self.c.close()

    def test_document_test_action_is_promoted_to_test_without_task_clutter(self):
        result = create_entity(
            self.c,
            "action",
            {"person_id": 1, "title": "Repeat TSH", "action_type": "test", "order_date": "2026-05-08"},
            provenance={"source_document_id": 10, "source_text_source_id": 11, "verification": "documented"},
            actor="system_auto_verify",
            reason="Document extraction",
        )
        self.assertEqual(result["entity_type"], "test")
        self.assertTrue(result.get("promoted_from_action"))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 0)
        test = self.c.execute("SELECT * FROM tests WHERE id=?", (result["entity_id"],)).fetchone()
        self.assertEqual(test["name"], "TSH")
        self.assertEqual(test["status"], "ordered")
        self.assertEqual(test["ordered_date"], "2026-05-08")

    def test_reclassify_preserves_source_and_relates_correct_representation(self):
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,order_date,status,priority,action_type,provenance,source_document_id,verification)
               VALUES(30,1,'Repeat TSH','2026-05-08','open','normal','test','document_extracted',10,'documented')"""
        )
        self.c.commit()
        result = reclassify_entity(
            self.c, "action", 30, "test",
            target_values={"person_id": 1, "name": "TSH", "status": "ordered", "ordered_date": "2026-05-08"},
            actor="ai_change_plan", reason="Correct legacy investigation representation",
        )
        source = self.c.execute("SELECT * FROM actions WHERE id=30").fetchone()
        target = self.c.execute("SELECT * FROM tests WHERE id=?", (result["target_entity_id"],)).fetchone()
        rel = self.c.execute(
            """SELECT * FROM record_relations WHERE source_entity_type='action' AND source_entity_id=30
               AND relation_type='represented_by' AND target_entity_type='test' AND target_entity_id=?""",
            (target["id"],),
        ).fetchone()
        self.assertIsNotNone(source, "Legacy row must remain auditable")
        self.assertEqual(source["status"], "superseded")
        self.assertEqual(source["attention_state"], "background")
        self.assertEqual(source["linked_test_id"], target["id"])
        self.assertEqual(target["name"], "TSH")
        self.assertIsNotNone(rel)
        revisions = self.c.execute("SELECT COUNT(*) FROM record_revisions WHERE entity_type='action' AND entity_id=30").fetchone()[0]
        self.assertGreaterEqual(revisions, 2)

    def test_resolve_action_owns_lifecycle_side_effects_and_audit(self):
        self.c.execute("INSERT INTO actions(id,person_id,title,status,provenance) VALUES(31,1,'Return after scan','open','user_entered')")
        self.c.commit()
        resolve_entity(
            self.c, "action", 31, status="declined",
            outcome_reason="Doctor said follow-up was no longer required.",
            actor="ai_change_plan", reason="User confirmed no longer required",
            occurred_at="2026-06-10T12:00:00",
        )
        action = self.c.execute("SELECT * FROM actions WHERE id=31").fetchone()
        self.assertEqual(action["status"], "declined")
        self.assertEqual(action["outcome_reason"], "Doctor said follow-up was no longer required.")
        self.assertEqual(action["attention_state"], "background")
        self.assertEqual(action["resolved_at"], "2026-06-10T12:00:00")
        event = self.c.execute("SELECT * FROM action_events WHERE action_id=31 ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(event["event_type"], "declined")

    def test_ai_reclassify_inherits_person_in_multi_person_session(self):
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,status,priority,action_type,provenance)
               VALUES(32,1,'Repeat CBC','open','normal','test','document_extracted')"""
        )
        self.c.commit()
        model = {
            "response_type": "change_plan", "summary": "Correct representation", "risk_level": "high", "warnings": [],
            "operations": [{
                "operation": "reclassify", "entity_type": "action", "entity_id": 32,
                "target_entity_type": "test", "target_entity_id": None,
                "changes": {"name": "CBC", "status": "ordered"},
                "reason": "This is an investigation order, not a task", "source_refs": [], "risk_level": "high",
            }],
        }
        plan = create_change_plan(self.c, session_id=None, request="fix it", person_ids=[1, 2], model_plan=model, available_refs=[])
        op = plan["operations"][0]
        self.assertEqual(op["changes"]["person_id"], 1)
        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        test = self.c.execute("SELECT * FROM tests WHERE person_id=1 AND name='CBC'").fetchone()
        self.assertIsNotNone(test)
        self.assertIsNotNone(self.c.execute("SELECT 1 FROM actions WHERE id=32").fetchone())


    def test_legacy_declined_action_updates_existing_order_instead_of_creating_duplicate_test(self):
        self.c.execute(
            """INSERT INTO tests(id,person_id,name,status,ordered_date,source_document_id,order_source_document_id,verification)
               VALUES(50,1,'Sputum GeneXpert','ordered','2026-05-08',10,10,'documented')"""
        )
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,order_date,status,priority,action_type,provenance,source_document_id,verification,outcome_reason)
               VALUES(51,1,'Sputum GeneXpert','2026-05-08','declined','normal','test','document_extracted',10,'documented',
                      'Doctor deprioritized GeneXpert after negative AFB microscopy.')"""
        )
        self.c.commit()
        stats = backfill_legacy_investigation_actions(self.c)
        self.assertEqual(stats['linked_existing'], 1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tests WHERE person_id=1 AND name='Sputum GeneXpert'").fetchone()[0], 1)
        test = self.c.execute("SELECT * FROM tests WHERE id=50").fetchone()
        action = self.c.execute("SELECT * FROM actions WHERE id=51").fetchone()
        self.assertEqual(test['status'], 'cancelled')
        self.assertIsNone(test['cancelled_date'])
        self.assertIn('deprioritized', test['result_text'].lower())
        self.assertEqual(action['linked_test_id'], 50)
        self.assertEqual(action['attention_state'], 'background')



    def test_cancelled_test_reconciles_existing_order_and_closes_only_test_intent(self):
        self.c.execute(
            """INSERT INTO tests(id,person_id,name,status,ordered_date,source_document_id,order_source_document_id,verification)
               VALUES(70,1,'GeneXpert','ordered','2026-05-08',10,10,'documented')"""
        )
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,status,action_type,provenance,source_document_id)
               VALUES(71,1,'Do GeneXpert','open','test','document_extracted',10)"""
        )
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,status,action_type,provenance,source_document_id)
               VALUES(72,1,'Review with doctor after GeneXpert','open','followup','document_extracted',10)"""
        )
        self.c.commit()
        # Normalize action intent keys as migration/ingestion would.
        from services.intents import refresh_action_metadata
        refresh_action_metadata(self.c, 71)
        refresh_action_metadata(self.c, 72)
        result = create_entity(
            self.c, 'test',
            {
                'person_id': 1, 'name': 'GeneXpert', 'status': 'cancelled',
                'result_text': 'Doctor deprioritized after negative AFB microscopy.',
            },
            provenance={'source_document_id': 10, 'source_text_source_id': 11, 'verification': 'user_asserted'},
            actor='ai_change_plan', reason='User confirmed investigation was not pursued',
        )
        self.assertEqual(result['entity_id'], 70)
        self.assertTrue(result['linked_existing'])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tests WHERE name='GeneXpert'").fetchone()[0], 1)
        test = self.c.execute("SELECT * FROM tests WHERE id=70").fetchone()
        direct = self.c.execute("SELECT * FROM actions WHERE id=71").fetchone()
        followup = self.c.execute("SELECT * FROM actions WHERE id=72").fetchone()
        self.assertEqual(test['status'], 'cancelled')
        self.assertEqual(direct['status'], 'cancelled')
        self.assertEqual(direct['attention_state'], 'background')
        self.assertEqual(direct['satisfied_by_type'], 'test')
        self.assertEqual(direct['satisfied_by_id'], 70)
        self.assertEqual(followup['status'], 'open', 'A cancelled test must not silently close a genuine clinical follow-up')

    def test_ai_relationship_operation_survives_persistence_and_apply(self):
        self.c.execute("INSERT INTO tests(id,person_id,name,status) VALUES(60,1,'GeneXpert','cancelled')")
        self.c.execute("INSERT INTO tests(id,person_id,name,status,result_text) VALUES(61,1,'AFB microscopy','completed','Negative')")
        self.c.commit()
        model = {
            "response_type": "change_plan", "summary": "Link alternative investigation", "risk_level": "medium", "warnings": [],
            "operations": [{
                "operation": "link", "entity_type": "test", "entity_id": 61,
                "target_entity_type": "test", "target_entity_id": 60, "relation_type": "alternative_to",
                "changes": {}, "reason": "AFB microscopy was performed instead of GeneXpert",
                "source_refs": [], "risk_level": "medium",
            }],
        }
        plan = create_change_plan(self.c, session_id=None, request="link these", person_ids=[1], model_plan=model, available_refs=[])
        self.assertEqual(plan['operations'][0]['relation_type'], 'alternative_to')
        result = apply_change_plan(self.c, plan['id'])
        self.assertEqual(result['status'], 'applied')
        relation = self.c.execute(
            """SELECT * FROM record_relations WHERE source_entity_type='test' AND source_entity_id=61
                 AND relation_type='alternative_to' AND target_entity_type='test' AND target_entity_id=60"""
        ).fetchone()
        self.assertIsNotNone(relation)

    def test_ai_update_is_not_staled_by_unrelated_derived_field_change(self):
        self.c.execute("INSERT INTO tests(id,person_id,name,status,result_value,verification) VALUES(40,1,'HbA1c','completed','6.5','documented')")
        self.c.commit()
        model = {
            "response_type": "change_plan", "summary": "Correct result", "risk_level": "medium", "warnings": [],
            "operations": [{
                "operation": "update", "entity_type": "test", "entity_id": 40,
                "changes": {"result_value": "6.4"}, "reason": "User corrected the value",
                "source_refs": [], "risk_level": "medium",
            }],
        }
        plan = create_change_plan(self.c, session_id=None, request="fix value", person_ids=[1], model_plan=model, available_refs=[])
        # This field was not part of the proposed change.  Background/provenance
        # updates should not force a needless approval retry.
        self.c.execute("UPDATE tests SET verification='user_asserted' WHERE id=40")
        self.c.commit()
        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        self.assertEqual(self.c.execute("SELECT result_value FROM tests WHERE id=40").fetchone()[0], "6.4")

    def test_later_condition_resolution_updates_same_longitudinal_condition(self):
        first = create_entity(
            self.c, 'condition',
            {'person_id': 1, 'name': 'Pneumonia', 'status': 'active', 'onset_date': '2026-05-08'},
            provenance={'source_document_id': 10, 'source_text_source_id': 11, 'verification': 'documented'},
            actor='system_auto_verify', reason='Initial diagnosis assertion',
        )
        second = create_entity(
            self.c, 'condition',
            {'person_id': 1, 'name': 'Pneumonia', 'status': 'resolved', '_semantic_event': 'diagnosis_resolution'},
            provenance={'source_document_id': 10, 'source_text_source_id': 11, 'verification': 'documented'},
            actor='system_auto_verify', reason='Later diagnosis resolution',
        )
        self.assertEqual(first['entity_id'], second['entity_id'])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM conditions WHERE person_id=1 AND name='Pneumonia'").fetchone()[0], 1)
        row = self.c.execute("SELECT * FROM conditions WHERE id=?", (first['entity_id'],)).fetchone()
        self.assertEqual(row['status'], 'resolved')
        self.assertEqual(row['onset_date'], '2026-05-08', 'Resolution must not replace the original onset date')
        evidence = self.c.execute("SELECT COUNT(*) FROM record_evidence WHERE entity_type='condition' AND entity_id=?", (first['entity_id'],)).fetchone()[0]
        self.assertGreaterEqual(evidence, 1)

    def test_medication_change_and_stop_update_same_course_without_resetting_start(self):
        started = create_entity(
            self.c, 'medication',
            {'person_id': 1, 'name': 'Metformin', 'strength': '500 mg', 'schedule': 'once daily', 'status': 'active', 'start_date': '2026-01-10', '_semantic_event': 'medication_start'},
            provenance={'source_document_id': 10, 'source_text_source_id': 11, 'verification': 'documented'},
            actor='system_auto_verify', reason='Medication started',
        )
        changed = create_entity(
            self.c, 'medication',
            {'person_id': 1, 'name': 'Metformin', 'strength': '850 mg', 'schedule': 'once daily', 'status': 'active', 'start_date': '2026-03-01', '_semantic_event': 'medication_change'},
            provenance={'source_document_id': 10, 'source_text_source_id': 11, 'verification': 'documented'},
            actor='system_auto_verify', reason='Dose changed',
        )
        self.assertEqual(started['entity_id'], changed['entity_id'])
        row = self.c.execute("SELECT * FROM medications WHERE id=?", (started['entity_id'],)).fetchone()
        self.assertEqual(row['strength'], '850 mg')
        self.assertEqual(row['start_date'], '2026-01-10', 'A regimen change must not reset the medication-course start')
        stopped = create_entity(
            self.c, 'medication',
            {'person_id': 1, 'name': 'Metformin', 'status': 'discontinued', 'end_date': '2026-06-01', '_semantic_event': 'medication_stop'},
            provenance={'source_document_id': 10, 'source_text_source_id': 11, 'verification': 'documented'},
            actor='system_auto_verify', reason='Medication stopped',
        )
        self.assertEqual(started['entity_id'], stopped['entity_id'])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM medications WHERE person_id=1 AND name='Metformin'").fetchone()[0], 1)
        row = self.c.execute("SELECT * FROM medications WHERE id=?", (started['entity_id'],)).fetchone()
        self.assertEqual(row['status'], 'discontinued')
        self.assertEqual(row['end_date'], '2026-06-01')
        self.assertEqual(row['start_date'], '2026-01-10')

    def test_ai_can_update_and_link_same_record_in_one_coherent_plan(self):
        self.c.execute("INSERT INTO tests(id,person_id,name,status,result_text) VALUES(80,1,'AFB microscopy','completed','Pending clarification')")
        self.c.execute("INSERT INTO tests(id,person_id,name,status,result_text) VALUES(81,1,'GeneXpert','cancelled','Not pursued')")
        self.c.commit()
        model = {
            'response_type': 'change_plan', 'summary': 'Correct and relate alternative investigation', 'risk_level': 'medium', 'warnings': [],
            'operations': [
                {
                    'operation': 'update', 'entity_type': 'test', 'entity_id': 80,
                    'changes': {'result_text': 'Negative'}, 'reason': 'User confirmed the AFB microscopy result',
                    'source_refs': [], 'risk_level': 'medium',
                },
                {
                    'operation': 'link', 'entity_type': 'test', 'entity_id': 80,
                    'target_entity_type': 'test', 'target_entity_id': 81, 'relation_type': 'alternative_to',
                    'changes': {}, 'reason': 'AFB microscopy was performed instead of GeneXpert',
                    'source_refs': [], 'risk_level': 'medium',
                },
            ],
        }
        plan = create_change_plan(self.c, session_id=None, request='correct and link it', person_ids=[1], model_plan=model, available_refs=[])
        result = apply_change_plan(self.c, plan['id'])
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(self.c.execute("SELECT result_text FROM tests WHERE id=80").fetchone()[0], 'Negative')
        self.assertIsNotNone(self.c.execute(
            "SELECT 1 FROM record_relations WHERE source_entity_type='test' AND source_entity_id=80 AND relation_type='alternative_to' AND target_entity_type='test' AND target_entity_id=81"
        ).fetchone())


    def test_ai_void_and_restore_preserve_row_and_current_projection(self):
        self.c.execute("INSERT INTO conditions(id,person_id,name,status,verification) VALUES(90,1,'Erroneous diagnosis','active','user_asserted')")
        self.c.commit()
        void_model = {
            'response_type': 'change_plan', 'summary': 'Remove erroneous diagnosis from current record',
            'risk_level': 'high', 'warnings': [],
            'operations': [{
                'operation': 'void', 'entity_type': 'condition', 'entity_id': 90,
                'changes': {}, 'reason': 'User confirmed this diagnosis was entered in error',
                'source_refs': [], 'risk_level': 'high',
            }],
        }
        plan = create_change_plan(self.c, session_id=None, request='remove that diagnosis', person_ids=[1], model_plan=void_model, available_refs=[])
        applied = apply_change_plan(self.c, plan['id'])
        self.assertEqual(applied['status'], 'applied')
        self.assertIsNotNone(self.c.execute("SELECT 1 FROM conditions WHERE id=90").fetchone(), 'Void must never delete the historical row')
        self.assertIsNotNone(self.c.execute("SELECT 1 FROM record_states WHERE entity_type='condition' AND entity_id=90 AND state='voided'").fetchone())
        current = self.c.execute(f"SELECT id FROM conditions WHERE id=90 AND {current_record_clause('condition','conditions')}").fetchone()
        self.assertIsNone(current)
        self.assertGreaterEqual(self.c.execute("SELECT COUNT(*) FROM record_revisions WHERE entity_type='condition' AND entity_id=90").fetchone()[0], 1)

        restore_model = {
            'response_type': 'change_plan', 'summary': 'Restore diagnosis', 'risk_level': 'medium', 'warnings': [],
            'operations': [{
                'operation': 'restore', 'entity_type': 'condition', 'entity_id': 90,
                'changes': {}, 'reason': 'User confirmed the historical row is valid after all',
                'source_refs': [], 'risk_level': 'medium',
            }],
        }
        restore_plan = create_change_plan(self.c, session_id=None, request='restore it', person_ids=[1], model_plan=restore_model, available_refs=[])
        restored = apply_change_plan(self.c, restore_plan['id'])
        self.assertEqual(restored['status'], 'applied')
        self.assertIsNone(self.c.execute("SELECT 1 FROM record_states WHERE entity_type='condition' AND entity_id=90").fetchone())
        self.assertIsNotNone(self.c.execute(f"SELECT id FROM conditions WHERE id=90 AND {current_record_clause('condition','conditions')}").fetchone())

    def test_one_ai_plan_can_reclassify_create_and_link_new_outputs(self):
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,order_date,status,priority,action_type,provenance,source_document_id,verification,outcome_reason)
               VALUES(91,1,'Sputum GeneXpert','2026-05-08','declined','normal','test','document_extracted',10,'documented',
                      'Doctor deprioritized it after negative AFB microscopy.')"""
        )
        self.c.commit()
        model = {
            'response_type': 'change_plan', 'summary': 'Correct the TB investigation course', 'risk_level': 'high', 'warnings': [],
            'operations': [
                {
                    'operation': 'reclassify', 'operation_key': 'genexpert',
                    'entity_type': 'action', 'entity_id': 91, 'target_entity_type': 'test', 'target_entity_id': None,
                    'changes': {'name': 'Sputum GeneXpert', 'status': 'cancelled', 'ordered_date': '2026-05-08',
                                'result_text': 'Doctor deprioritized it after negative AFB microscopy.'},
                    'reason': 'The legacy action is actually an investigation order that was not pursued',
                    'source_refs': [], 'risk_level': 'high',
                },
                {
                    'operation': 'create', 'operation_key': 'afb', 'entity_type': 'test', 'entity_id': None,
                    'changes': {'person_id': 1, 'name': 'AFB microscopy', 'status': 'completed', 'result_text': 'Negative'},
                    'reason': 'User confirmed AFB microscopy was performed instead and was negative',
                    'source_refs': [], 'risk_level': 'high',
                },
                {
                    'operation': 'link', 'entity_type': 'test', 'entity_id': None, 'entity_operation_key': 'afb',
                    'target_entity_type': 'test', 'target_entity_id': None, 'target_operation_key': 'genexpert',
                    'relation_type': 'alternative_to', 'changes': {},
                    'reason': 'AFB microscopy was the alternative investigation actually performed',
                    'source_refs': [], 'risk_level': 'medium',
                },
            ],
        }
        plan = create_change_plan(self.c, session_id=None, request='fix the GeneXpert and AFB history', person_ids=[1], model_plan=model, available_refs=[])
        self.assertEqual(plan['operations'][0]['operation_key'], 'genexpert')
        self.assertEqual(plan['operations'][2]['target_operation_key'], 'genexpert')
        result = apply_change_plan(self.c, plan['id'])
        self.assertEqual(result['status'], 'applied')
        genexpert = self.c.execute("SELECT * FROM tests WHERE person_id=1 AND name='Sputum GeneXpert' ORDER BY id DESC LIMIT 1").fetchone()
        afb = self.c.execute("SELECT * FROM tests WHERE person_id=1 AND name='AFB microscopy' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(genexpert['status'], 'cancelled')
        self.assertEqual(afb['status'], 'completed')
        self.assertEqual(afb['result_text'], 'Negative')
        self.assertIsNotNone(self.c.execute(
            """SELECT 1 FROM record_relations WHERE source_entity_type='test' AND source_entity_id=?
                 AND relation_type='alternative_to' AND target_entity_type='test' AND target_entity_id=?""",
            (afb['id'], genexpert['id']),
        ).fetchone())
        self.assertIsNotNone(self.c.execute("SELECT 1 FROM actions WHERE id=91").fetchone())

    def test_partial_approval_cannot_skip_local_reference_dependency(self):
        model = {
            'response_type': 'change_plan', 'summary': 'Create and link', 'risk_level': 'medium', 'warnings': [],
            'operations': [
                {'operation': 'create', 'operation_key': 'first', 'entity_type': 'test', 'entity_id': None,
                 'changes': {'person_id': 1, 'name': 'Test A', 'status': 'completed'}, 'reason': 'Create A', 'source_refs': [], 'risk_level': 'medium'},
                {'operation': 'link', 'entity_type': 'test', 'entity_id': None, 'entity_operation_key': 'first',
                 'target_entity_type': 'test', 'target_entity_id': 999, 'relation_type': 'related_to', 'changes': {},
                 'reason': 'Link A', 'source_refs': [], 'risk_level': 'medium'},
            ],
        }
        # Supply a valid existing target so plan creation succeeds.
        self.c.execute("INSERT INTO tests(id,person_id,name,status) VALUES(999,1,'Existing target','completed')")
        self.c.commit()
        plan = create_change_plan(self.c, session_id=None, request='create and link', person_ids=[1], model_plan=model, available_refs=[])
        relation_id = plan['operations'][1]['id']
        with self.assertRaises(ChangePlanValidationError):
            apply_change_plan(self.c, plan['id'], operation_ids=[relation_id])


if __name__ == "__main__":
    unittest.main()
