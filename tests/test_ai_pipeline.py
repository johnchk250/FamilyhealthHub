from __future__ import annotations

import json
import sqlite3
import unittest
from unittest.mock import patch

import app
import document_pipeline
import init_db
from document_pipeline import (
    find_exact_source_span,
    validate_extracted_fact,
    validate_extraction_response,
    verify_source_quote,
)


class EvidenceSpanTests(unittest.TestCase):
    def test_quote_requires_one_exact_contiguous_occurrence(self):
        source = "Header\nResult: HbA1c 6.5 %\nAdvice: repeat HbA1c later"
        span = find_exact_source_span(
            "HbA1c 6.5 %",
            source,
            [{"page": 4, "start": 0, "end": len(source)}],
        )
        self.assertEqual(span["quote"], "HbA1c 6.5 %")
        self.assertEqual(span["start"], source.index("HbA1c 6.5 %"))
        self.assertEqual(span["end"], source.index("HbA1c 6.5 %") + len("HbA1c 6.5 %"))
        self.assertEqual(span["page"], 4)
        self.assertTrue(verify_source_quote("HbA1c 6.5 %", source))
        self.assertFalse(verify_source_quote("HbA1c 6.5%", source))
        self.assertFalse(verify_source_quote("6.5 HbA1c", source))

    def test_repeated_exact_quote_is_ambiguous_and_fails_closed(self):
        source = "CBC normal\nFollow-up: CBC normal"
        self.assertIsNone(find_exact_source_span("CBC normal", source))
        self.assertFalse(verify_source_quote("CBC normal", source))


class ModelSchemaValidationTests(unittest.TestCase):
    def test_valid_fact_is_accepted(self):
        valid, reason = validate_extracted_fact({
            "type": "test",
            "name": "HbA1c",
            "date": "2026-08-16",
            "status": "completed",
            "confidence": 0.85,
            "source_quote": "HbA1c 6.5 %",
        })
        self.assertTrue(valid, reason)

    def test_malformed_facts_are_rejected_without_blocking_valid_facts(self):
        response, errors = validate_extraction_response({
            "summary": "A short summary",
            "facts": [
                {"type": "unknown", "name": "x"},
                {"type": "test", "name": "HbA1c", "date": "16/08/2026"},
                {"type": "condition", "name": "Hypertension", "status": "made_up"},
                {"type": "test", "name": "CBC", "confidence": 2},
                {"type": "test", "name": "TSH", "unexpected": "field"},
                {"type": "test", "name": "Vitamin D", "status": "completed"},
            ],
        })
        self.assertEqual([fact["name"] for fact in response["facts"]], ["Vitamin D"])
        self.assertEqual(len(errors), 5)

    def test_field_lengths_and_required_fields_are_enforced(self):
        valid, reason = validate_extracted_fact({"type": "visit", "date": "2026-02-30"})
        self.assertFalse(valid)
        self.assertIn("valid YYYY-MM-DD", reason)
        valid, reason = validate_extracted_fact({"type": "condition", "name": "x" * 301})
        self.assertFalse(valid)
        self.assertIn("character limit", reason)


class ResearchRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript(init_db.BASE_SCHEMA)
        self.connection.executemany(
            "INSERT INTO persons(id,name,relation) VALUES(?,?,?)",
            [(1, "Alice", "Self"), (2, "Bob", "Child")],
        )
        self.connection.execute(
            """INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path)
               VALUES(1,1,'2026-08-01','Shared report','Diagnostic / Report','shared.pdf')"""
        )
        self.connection.executemany(
            "INSERT INTO document_people(document_id,person_id,role) VALUES(?,?,?)",
            [(1, 1, "patient"), (1, 2, "secondary")],
        )
        self.connection.execute(
            """INSERT INTO document_text_sources(document_id,kind,origin,content,verification,is_preferred,page_map_json)
               VALUES(1,'native_text','local_parser','Unique secondary finding','documented',1,'[]')"""
        )
        self.connection.execute(
            """INSERT INTO conditions(person_id,name,status,verification)
               VALUES(2,'AI-only condition','active','system_verified_from_document')"""
        )
        self.connection.commit()

    def tearDown(self):
        self.connection.close()

    def test_secondary_document_link_is_retrieved_and_citation_is_annotated(self):
        with patch.object(app, "db", return_value=self.connection):
            context, refs, details = app.build_research_context([2], "secondary finding")
        ref = "DOC-1/TEXT-1"
        self.assertIn(ref, refs)
        self.assertIn("Bob (secondary)", context)
        self.assertIn("Bob (secondary) · original/native text", details[ref])
        self.assertIn("evidence_tier=original/native text", context)
        self.assertIn("evidence_tier=AI-derived records", context)
        self.assertLess(context.index("SOURCE DOCUMENT PASSAGES"), context.index("COND RECORDS"))


class ConversationHistoryTests(unittest.TestCase):
    def test_history_window_keeps_up_to_twenty_messages(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.executescript(init_db.BASE_SCHEMA)
        connection.execute("INSERT INTO ai_sessions(id,title,person_ids_json) VALUES(1,'History','[1]')")
        connection.executemany(
            "INSERT INTO ai_messages(session_id,role,content) VALUES(1,?,?)",
            [("user" if i % 2 == 0 else "assistant", f"message {i}") for i in range(24)],
        )
        connection.commit()
        try:
            with patch.object(app, "db", return_value=connection):
                recent, _, _ = app.bounded_session_history(1, max_messages=20, max_chars=10000)
            self.assertEqual(len(recent), 20)
            self.assertEqual(recent[0]["content"], "message 4")
            self.assertEqual(recent[-1]["content"], "message 23")
        finally:
            connection.close()


class ExtractionPersistenceTests(unittest.TestCase):
    def test_exact_span_is_persisted_and_non_exact_quote_stays_reviewable(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript(init_db.BASE_SCHEMA)
        connection.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Alice','Self')")
        connection.execute(
            """INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path,processing_status)
               VALUES(1,1,'2026-08-01','Report','Diagnostic / Report','report.pdf','text_ready')"""
        )
        source = "Patient Alice has Hypertension. This report records clinical history."
        connection.execute(
            """INSERT INTO document_people(document_id,person_id,role) VALUES(1,1,'primary')"""
        )
        connection.execute(
            """INSERT INTO document_text_sources(document_id,kind,origin,content,verification,is_preferred,page_map_json)
               VALUES(1,'native_text','local_parser',?,'documented',1,?)""",
            (source, '[{"page": 2, "start": 0, "end": 69}]'),
        )
        connection.commit()
        model_output = {
            "summary": "A condition is explicitly documented.",
            "facts": [{
                "type": "condition",
                "patient_name": "Alice",
                "name": "Hypertension",
                "date": "2026-08-01",
                "status": "active",
                "source_quote": "Hypertension",
                "confidence": 0.98,
            }, {
                "type": "condition",
                "patient_name": "Alice",
                "name": "Diabetes",
                "status": "active",
                "source_quote": "patient Alice",
                "confidence": 0.80,
            }],
        }
        try:
            with patch.object(document_pipeline, "db", return_value=connection), \
                 patch.object(document_pipeline, "openai_chat_result", return_value={
                     "content": json.dumps(model_output),
                     "finish_reason": "stop",
                 }):
                result = document_pipeline.structured_extract(1, "http://127.0.0.1:11500/v1", "test-model")
            proposal = connection.execute(
                "SELECT source_text_source_id,source_quote,source_page,source_start,source_end,reliability_state,status FROM extraction_proposals WHERE payload_json LIKE '%Hypertension%'"
            ).fetchone()
            self.assertEqual(proposal["source_text_source_id"], 1)
            self.assertEqual(proposal["source_quote"], "Hypertension")
            self.assertEqual(proposal["source_page"], 2)
            self.assertEqual(proposal["source_start"], source.index("Hypertension"))
            self.assertEqual(proposal["source_end"], source.index("Hypertension") + len("Hypertension"))
            self.assertEqual(proposal["reliability_state"], "green")
            self.assertEqual(proposal["status"], "accepted")
            self.assertEqual(result["auto_accepted"], 1)
            unresolved = connection.execute(
                "SELECT source_quote,reliability_state,status FROM extraction_proposals WHERE payload_json LIKE '%Diabetes%'"
            ).fetchone()
            self.assertEqual(unresolved["source_quote"], "")
            self.assertEqual(unresolved["reliability_state"], "amber")
            self.assertEqual(unresolved["status"], "proposed")
        finally:
            connection.close()


class SemanticExtractionWorkflowTests(unittest.TestCase):
    def test_semantic_metadata_is_not_exposed_as_editable_proposal_payload(self):
        fact = {
            'type': 'medication_change', 'name': 'Metformin', 'date': '2026-03-01',
            'value': '850 mg', 'status': 'active', 'source_quote': 'Metformin 850 mg', 'confidence': 0.9,
        }
        proposal = document_pipeline._fact_to_proposal(fact)
        self.assertIsNotNone(proposal)
        fact_type, item, _quote, _confidence = proposal
        self.assertEqual(fact_type, 'medication')
        self.assertEqual(item['start_date'], '2026-03-01')
        self.assertNotIn('_semantic_event', item)
        self.assertNotIn('change_date', item)

    def test_investigation_order_can_be_green_without_a_result_value(self):
        item = {'name': 'GeneXpert', 'status': 'ordered', 'test_date': '2026-05-08', 'result_text': None}
        state, score, reason = document_pipeline.evaluate_fact_reliability(
            'test', item, 'GeneXpert advised', 'GeneXpert advised', True, semantic_type='investigation_order'
        )
        self.assertEqual(state, 'green', reason)
        self.assertGreaterEqual(score, 0.9)


if __name__ == "__main__":
    unittest.main()
