from __future__ import annotations

import json
import sqlite3
import unittest

import init_db
from services.ai_change_plans import (
    ChangePlanValidationError,
    apply_change_plan,
    create_change_plan,
    get_change_plan,
)
from services.relative_dates import resolve_relative_date
from services.clinical_state import schedule_action


class AIChangePlanTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript(init_db.BASE_SCHEMA)
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Alice','Self'),(2,'Bob','Father')")
        self.c.execute("INSERT INTO conditions(id,person_id,name,status) VALUES(10,1,'Hypertension','active')")
        self.c.execute("INSERT INTO conditions(id,person_id,name,status,notes) VALUES(11,1,'Hypertension','active',NULL)")
        self.c.execute("INSERT INTO tests(id,person_id,name,status,test_date,result_value) VALUES(20,1,'CBC','completed','2026-05-01','4.2')")
        self.c.execute("INSERT INTO actions(id,person_id,title,status) VALUES(30,1,'Repeat CBC','open')")
        self.c.commit()

    def tearDown(self):
        self.c.close()

    @staticmethod
    def update_model(entity_type, entity_id, changes, *, refs=None, risk="medium"):
        return {
            "response_type": "change_plan",
            "summary": "A proposed correction",
            "clarification": None,
            "risk_level": risk,
            "warnings": [],
            "operations": [{
                "operation": "update",
                "entity_type": entity_type,
                "entity_id": entity_id,
                "target_entity_id": None,
                "changes": changes,
                "reason": "User requested a correction",
                "source_refs": refs or [],
                "risk_level": risk,
            }],
        }

    def test_unknown_fields_and_invalid_dates_are_rejected(self):
        unknown = self.update_model("condition", 10, {"sql": "DELETE FROM conditions"})
        with self.assertRaises(ChangePlanValidationError):
            create_change_plan(self.c, session_id=None, request="fix", person_ids=[1], model_plan=unknown, available_refs=[])

        invalid_date = self.update_model("test", 20, {"test_date": "May 1, 2026"})
        with self.assertRaises(ChangePlanValidationError):
            create_change_plan(self.c, session_id=None, request="fix", person_ids=[1], model_plan=invalid_date, available_refs=[])

    def test_common_model_field_alias_is_normalized_to_canonical_column(self):
        model = self.update_model("test", 20, {"test_name": "Complete Blood Count"})
        plan = create_change_plan(self.c, session_id=None, request="rename test", person_ids=[1], model_plan=model, available_refs=[])
        self.assertEqual(plan["operations"][0]["changes"], {"name": "Complete Blood Count"})
        apply_change_plan(self.c, plan["id"])
        self.assertEqual(self.c.execute("SELECT name FROM tests WHERE id=20").fetchone()[0], "Complete Blood Count")

    def test_reassignment_requires_target_person_in_scope(self):
        model = self.update_model("test", 20, {"person_id": 2}, risk="high")
        with self.assertRaises(ChangePlanValidationError):
            create_change_plan(self.c, session_id=None, request="move", person_ids=[1], model_plan=model, available_refs=[])

    def test_update_is_review_only_until_acceptance_and_is_audited(self):
        model = self.update_model("test", 20, {"person_id": 2}, risk="high")
        plan = create_change_plan(self.c, session_id=None, request="Move the CBC to Bob", person_ids=[1, 2], model_plan=model, available_refs=[])
        self.assertEqual(plan["status"], "proposed")
        self.assertEqual(self.c.execute("SELECT person_id FROM tests WHERE id=20").fetchone()[0], 1)
        self.assertTrue(plan["warnings"])

        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        self.assertEqual(self.c.execute("SELECT person_id FROM tests WHERE id=20").fetchone()[0], 2)
        revision = self.c.execute("SELECT * FROM record_revisions WHERE entity_type='test' AND entity_id=20").fetchone()
        self.assertEqual(revision["actor"], "ai_change_plan")
        self.assertIn("AI change plan", revision["change_reason"])

    def test_create_materializes_document_only_test_after_acceptance(self):
        self.c.execute(
            "INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path) VALUES(40,1,'2026-05-08','Prescription','Prescription / Visit','prescription-40.pdf')"
        )
        self.c.execute(
            """INSERT INTO document_text_sources(id,document_id,kind,origin,content,verification)
               VALUES(41,40,'native_text','local_parser','Sputum for GeneXpert advised at UHC Tanore','documented')"""
        )
        self.c.commit()
        model = {
            "response_type": "change_plan",
            "summary": "Record that the ordered GeneXpert was skipped.",
            "risk_level": "high",
            "warnings": [],
            "operations": [{
                "operation": "create",
                "entity_type": "test",
                "entity_id": None,
                "target_entity_id": None,
                "changes": {
                    "person_id": 1,
                    "name": "Sputum GeneXpert",
                    "status": "cancelled",
                    "result_text": "Not done; doctor deprioritized the test after negative AFB microscopy.",
                    "cancelled_date": "2026-06-01",
                },
                "reason": "Record the user-confirmed outcome of the documented order",
                "source_refs": ["DOC-40/TEXT-41"],
                "risk_level": "high",
            }],
        }
        plan = create_change_plan(
            self.c, session_id=None, request="Mark GeneXpert as not done", person_ids=[1],
            model_plan=model, available_refs=["DOC-40/TEXT-41"],
        )
        self.assertEqual(plan["status"], "proposed")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tests WHERE name='Sputum GeneXpert'").fetchone()[0], 0)
        self.assertEqual(plan["operations"][0]["entity_id"], 0)

        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        created = self.c.execute("SELECT * FROM tests WHERE name='Sputum GeneXpert'").fetchone()
        self.assertIsNotNone(created)
        self.assertEqual(created["status"], "cancelled")
        self.assertEqual(created["result_text"], "Not done; doctor deprioritized the test after negative AFB microscopy.")
        self.assertEqual(created["source_document_id"], 40)
        self.assertEqual(created["order_source_document_id"], 40)
        self.assertEqual(created["source_text_source_id"], 41)
        self.assertEqual(created["verification"], "user_asserted")
        revision = self.c.execute(
            "SELECT * FROM record_revisions WHERE entity_type='test' AND entity_id=?", (created["id"],)
        ).fetchone()
        self.assertEqual(revision["actor"], "ai_change_plan")
        proposal = self.c.execute(
            "SELECT * FROM extraction_proposals WHERE canonical_entity_type='test' AND canonical_entity_id=?",
            (created["id"],),
        ).fetchone()
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal["status"], "accepted")
        applied_plan = get_change_plan(self.c, plan["id"])
        self.assertEqual(applied_plan["operations"][0]["entity_id"], created["id"])

    def test_create_becomes_stale_if_same_source_record_appears_before_acceptance(self):
        self.c.execute(
            "INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path) VALUES(40,1,'2026-05-08','Prescription','Prescription / Visit','prescription-40.pdf')"
        )
        self.c.execute(
            "INSERT INTO document_text_sources(id,document_id,kind,origin,content) VALUES(41,40,'native_text','local_parser','GeneXpert order')"
        )
        self.c.commit()
        model = {
            "response_type": "change_plan", "summary": "Create the skipped test", "risk_level": "high", "warnings": [],
            "operations": [{
                "operation": "create", "entity_type": "test", "entity_id": None,
                "changes": {"person_id": 1, "name": "Sputum GeneXpert", "status": "cancelled"},
                "reason": "Document the skipped order", "source_refs": ["DOC-40/TEXT-41"], "risk_level": "high",
            }],
        }
        plan = create_change_plan(self.c, session_id=None, request="create test", person_ids=[1], model_plan=model, available_refs=["DOC-40/TEXT-41"])
        self.c.execute(
            """INSERT INTO tests(person_id,name,status,source_document_id,order_source_document_id,verification)
               VALUES(1,'Sputum GeneXpert','cancelled',40,40,'user_asserted')"""
        )
        self.c.commit()

        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "stale")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tests WHERE name='Sputum GeneXpert'").fetchone()[0], 1)
        self.assertEqual(get_change_plan(self.c, plan["id"])["status"], "stale")

    def test_stale_plan_changes_nothing_and_is_marked_stale(self):
        model = self.update_model("test", 20, {"result_value": "4.4"})
        plan = create_change_plan(self.c, session_id=None, request="correct result", person_ids=[1], model_plan=model, available_refs=[])
        self.c.execute("UPDATE tests SET result_value='4.3' WHERE id=20")
        self.c.commit()

        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "stale")
        self.assertEqual(self.c.execute("SELECT result_value FROM tests WHERE id=20").fetchone()[0], "4.3")
        self.assertEqual(get_change_plan(self.c, plan["id"])["status"], "stale")

    def test_merge_preserves_target_and_redirects_proposal_link(self):
        self.c.execute("INSERT INTO documents(id,title,doc_type,rel_path) VALUES(1,'Source','Other','test-source.pdf')")
        self.c.execute(
            """INSERT INTO extraction_proposals
               (id,document_id,person_id,fact_type,payload_json,canonical_entity_type,canonical_entity_id)
               VALUES(1,1,1,'condition',?,?,?)""",
            (json.dumps({"name": "Hypertension"}), "condition", 10),
        )
        self.c.commit()
        model = {
            "response_type": "change_plan",
            "summary": "Merge duplicate condition",
            "risk_level": "medium",
            "warnings": [],
            "operations": [{
                "operation": "merge",
                "entity_type": "condition",
                "entity_id": 10,
                "target_entity_id": 11,
                "changes": {},
                "reason": "Same condition entered twice",
                "source_refs": [],
                "risk_level": "medium",
            }],
        }
        plan = create_change_plan(self.c, session_id=None, request="merge duplicate", person_ids=[1], model_plan=model, available_refs=[])
        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        self.assertIsNotNone(self.c.execute("SELECT 1 FROM conditions WHERE id=10").fetchone())
        self.assertIsNotNone(self.c.execute("SELECT 1 FROM conditions WHERE id=11").fetchone())
        self.assertEqual(self.c.execute("SELECT canonical_entity_id FROM extraction_proposals WHERE id=1").fetchone()[0], 11)
        rel = self.c.execute(
            """SELECT 1 FROM record_relations WHERE source_entity_type='condition' AND source_entity_id=10
                 AND relation_type='represented_by' AND target_entity_type='condition' AND target_entity_id=11"""
        ).fetchone()
        self.assertIsNotNone(rel)

    def test_partial_acceptance_leaves_unselected_operation_untouched(self):
        model = {
            "response_type": "change_plan",
            "summary": "Two corrections",
            "risk_level": "medium",
            "warnings": [],
            "operations": [
                {"operation": "update", "entity_type": "test", "entity_id": 20, "changes": {"result_value": "4.4"}, "reason": "Correct value", "source_refs": [], "risk_level": "medium"},
                {"operation": "update", "entity_type": "action", "entity_id": 30, "changes": {"title": "Repeat CBC in May"}, "reason": "Clarify task", "source_refs": [], "risk_level": "low"},
            ],
        }
        plan = create_change_plan(self.c, session_id=None, request="fix two records", person_ids=[1], model_plan=model, available_refs=[])
        first_id = plan["operations"][0]["id"]
        result = apply_change_plan(self.c, plan["id"], operation_ids=[first_id])
        self.assertEqual(result["status"], "partially_applied")
        self.assertEqual(self.c.execute("SELECT result_value FROM tests WHERE id=20").fetchone()[0], "4.4")
        self.assertEqual(self.c.execute("SELECT title FROM actions WHERE id=30").fetchone()[0], "Repeat CBC")
        statuses = [row[0] for row in self.c.execute("SELECT status FROM ai_change_operations WHERE plan_id=? ORDER BY id", (plan["id"],)).fetchall()]
        self.assertEqual(statuses, ["applied", "skipped"])

    def test_assert_correction_persists_user_override_without_rewriting_source(self):
        self.c.execute("INSERT INTO ai_sessions(id,title,person_ids_json) VALUES(90,'History review','[1]')")
        self.c.execute(
            "INSERT INTO ai_messages(id,session_id,role,content,source_refs_json) VALUES(91,90,'assistant',?,?)",
            ('History of reported hypertension', json.dumps([])),
        )
        self.c.commit()
        model = {
            "response_type": "change_plan",
            "summary": "Correct the hypertension interpretation",
            "clarification": None,
            "risk_level": "high",
            "warnings": ["User-confirmed correction"],
            "operations": [{
                "operation": "assert_correction",
                "entity_type": "correction",
                "entity_id": None,
                "target_entity_type": None,
                "target_entity_id": None,
                "changes": {
                    "person_id": 1,
                    "concept": "hypertension history",
                    "original_claim": "history of reported hypertension",
                    "corrected_assertion": "No confirmed history of hypertension; historically blood pressure has been lower.",
                    "polarity": "denied",
                    "related_entity_type": None,
                    "related_entity_id": None,
                },
                "reason": "User corrected a prior AI interpretation",
                "source_refs": ["AI-MSG-91"],
                "risk_level": "high",
            }],
        }
        plan = create_change_plan(
            self.c, session_id=90, request="correct hypertension history", person_ids=[1],
            model_plan=model, available_refs=["AI-MSG-91"],
        )
        self.assertEqual(plan["status"], "proposed")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM clinical_corrections").fetchone()[0], 0)
        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        corr = self.c.execute("SELECT * FROM clinical_corrections").fetchone()
        self.assertEqual(corr["person_id"], 1)
        self.assertEqual(corr["polarity"], "denied")
        self.assertEqual(corr["source_message_id"], 91)
        self.assertEqual(corr["verification"], "user_asserted")
        self.assertIn("No confirmed history", corr["corrected_assertion"])
        # Existing canonical records remain untouched unless the plan explicitly changes them.
        self.assertEqual(self.c.execute("SELECT status FROM conditions WHERE id=10").fetchone()[0], "active")

    def test_new_correction_supersedes_same_concept_without_deleting_history(self):
        def correction(assertion):
            return {
                "response_type": "change_plan", "summary": "Correction", "clarification": None,
                "risk_level": "high", "warnings": [], "operations": [{
                    "operation": "assert_correction", "entity_type": "correction", "entity_id": None,
                    "changes": {
                        "person_id": 1, "concept": "hypertension", "original_claim": None,
                        "corrected_assertion": assertion, "polarity": "corrected",
                        "related_entity_type": None, "related_entity_id": None,
                    },
                    "reason": "User correction", "source_refs": [], "risk_level": "high",
                }],
            }
        first = create_change_plan(self.c, session_id=None, request="first", person_ids=[1], model_plan=correction("No history"), available_refs=[])
        apply_change_plan(self.c, first["id"])
        second = create_change_plan(self.c, session_id=None, request="refine", person_ids=[1], model_plan=correction("No confirmed hypertension diagnosis"), available_refs=[])
        apply_change_plan(self.c, second["id"])
        rows = self.c.execute("SELECT status,corrected_assertion FROM clinical_corrections ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in rows], ["superseded", "active"])
        self.assertEqual(rows[-1][1], "No confirmed hypertension diagnosis")

    def test_schedule_reopens_terminal_action_and_resolves_relative_timing(self):
        self.c.execute(
            "INSERT INTO actions(id,person_id,title,status) VALUES(31,1,'Previous cardiology follow-up','done')"
        )
        self.c.commit()
        model = {
            "response_type": "change_plan", "summary": "Schedule the next follow-up",
            "risk_level": "medium", "warnings": [], "operations": [{
                "operation": "reschedule", "entity_type": "action", "entity_id": 31,
                "changes": {"due_date": "after two months"},
                "reason": "A new follow-up is planned after two months.",
                "source_refs": [], "risk_level": "medium",
            }],
        }
        plan = create_change_plan(
            self.c, session_id=None, request="reschedule the follow-up after two months",
            person_ids=[1], model_plan=model, available_refs=[],
        )
        self.assertEqual(plan["operations"][0]["operation"], "schedule")
        self.assertEqual(plan["operations"][0]["changes"]["status"], "scheduled")
        self.assertEqual(plan["operations"][0]["changes"]["due_date"], resolve_relative_date("after two months"))

        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        action = self.c.execute("SELECT status,due_date FROM actions WHERE id=31").fetchone()
        self.assertEqual(tuple(action), ("scheduled", resolve_relative_date("after two months")))
        events = [row[0] for row in self.c.execute("SELECT event_type FROM action_events WHERE action_id=31").fetchall()]
        self.assertIn("reopen", events)
        self.assertIn("status_changed", events)

    def test_schedule_clears_all_prior_completion_metadata(self):
        self.c.execute(
            """INSERT INTO actions(id,person_id,title,status,due_date,completion_evidence,outcome_reason,
                      resolved_at,completed_at,satisfied_by_type,satisfied_by_id,match_confidence,attention_state)
               VALUES(33,1,'Previous follow-up','done','2026-06-01','old evidence','old outcome',
                      '2026-06-01T12:00:00','2026-06-01T12:00:00','visit',22,0.98,'background')"""
        )
        updated = schedule_action(
            self.c, 33, {'due_date':'2026-08-01'}, actor='test', reason='Schedule a new follow-up cycle'
        )
        self.assertEqual(updated['status'], 'scheduled')
        self.assertEqual(updated['due_date'], '2026-08-01')
        for field in ('completion_evidence','outcome_reason','resolved_at','completed_at','satisfied_by_type','satisfied_by_id','match_confidence'):
            self.assertIsNone(updated[field], field)
        self.assertEqual(updated['attention_state'], 'active')

    def test_explicit_schedule_is_added_to_one_coherent_plan_when_model_omits_it(self):
        model = self.update_model("condition", 10, {"notes": "Updated from the user's correction"})
        plan = create_change_plan(
            self.c,
            session_id=None,
            request="Update the record and also create a scheduled follow-up after 2 months.",
            person_ids=[1], model_plan=model, available_refs=[],
        )
        self.assertEqual([op["operation"] for op in plan["operations"]], ["update", "schedule"])
        scheduled = plan["operations"][1]
        self.assertEqual(scheduled["entity_type"], "action")
        self.assertEqual(scheduled["changes"]["status"], "scheduled")
        self.assertEqual(scheduled["changes"]["due_date"], resolve_relative_date("after 2 months"))

        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        action = self.c.execute(
            "SELECT status,due_date,action_type FROM actions WHERE title='Next follow-up'"
        ).fetchone()
        self.assertEqual(tuple(action), ("scheduled", resolve_relative_date("after 2 months"), "followup"))

    def test_lifecycle_validation_is_reported_as_a_change_plan_error(self):
        self.c.execute("INSERT INTO actions(id,person_id,title,status) VALUES(32,1,'Completed review','done')")
        self.c.commit()
        model = self.update_model("action", 32, {"status": "cancelled"})
        model["operations"][0]["operation"] = "resolve"
        with self.assertRaises(ChangePlanValidationError) as ctx:
            create_change_plan(self.c, session_id=None, request="cancel the completed review", person_ids=[1], model_plan=model, available_refs=[])
        self.assertIn("Operation 1", str(ctx.exception))

    def test_update_status_correction_is_explicitly_gated_and_audited(self):
        model = self.update_model("test", 20, {"status": "ordered"}, risk="high")
        plan = create_change_plan(
            self.c, session_id=None, request="Correct the CBC: it was not completed; it is still only ordered.",
            person_ids=[1], model_plan=model, available_refs=[],
        )
        self.assertEqual(plan["status"], "proposed")
        self.assertEqual(plan["risk_level"], "high")
        self.assertTrue(any("status is being corrected" in warning for warning in plan["warnings"]))

        result = apply_change_plan(self.c, plan["id"])
        self.assertEqual(result["status"], "applied")
        current = self.c.execute("SELECT status,completed_date,cancelled_date FROM tests WHERE id=20").fetchone()
        self.assertEqual(tuple(current), ("ordered", None, None))
        revision = self.c.execute(
            "SELECT before_json,after_json FROM record_revisions WHERE entity_type='test' AND entity_id=20 ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.assertIn('"status": "completed"', revision[0])
        self.assertIn('"status": "ordered"', revision[1])

    def test_existing_canonical_reference_can_bind_an_update_without_numeric_id(self):
        model = self.update_model("test", None, {"result_value": "4.4"}, refs=["TEST-20"])
        model["operations"][0]["entity_ref"] = "TEST-20"
        model["operations"][0].pop("entity_id", None)
        plan = create_change_plan(
            self.c, session_id=None, request="Correct the CBC result", person_ids=[1],
            model_plan=model, available_refs=["TEST-20"],
        )
        self.assertEqual(plan["operations"][0]["entity_id"], 20)
        self.assertEqual(apply_change_plan(self.c, plan["id"])["status"], "applied")
        self.assertEqual(self.c.execute("SELECT result_value FROM tests WHERE id=20").fetchone()[0], "4.4")

    def test_single_entity_source_reference_can_bind_an_omitted_target(self):
        model = self.update_model("test", None, {"result_value": "4.5"}, refs=["TEST-20"])
        model["operations"][0].pop("entity_id", None)
        plan = create_change_plan(
            self.c, session_id=None, request="Correct the CBC result", person_ids=[1],
            model_plan=model, available_refs=["TEST-20"],
        )
        self.assertEqual(plan["operations"][0]["entity_id"], 20)

    def test_voided_record_requires_restore_before_update(self):
        self.c.execute(
            "INSERT INTO record_states(entity_type,entity_id,state,reason,actor) VALUES('test',20,'voided','bad row','user')"
        )
        self.c.commit()
        model = self.update_model("test", 20, {"result_value": "4.6"})
        with self.assertRaises(ChangePlanValidationError) as ctx:
            create_change_plan(self.c, session_id=None, request="fix the voided CBC", person_ids=[1], model_plan=model, available_refs=[])
        self.assertIn("restore", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
