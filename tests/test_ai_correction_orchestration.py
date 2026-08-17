from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import init_db


class AICorrectionOrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.db_path = Path(self.td.name) / 'health.db'
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        c.executescript(init_db.BASE_SCHEMA)
        c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Momotaz Begum','Mother')")
        c.execute("INSERT INTO ai_sessions(id,title,person_ids_json) VALUES(1,'Doctor visit history','[1]')")
        c.execute(
            "INSERT INTO ai_messages(id,session_id,role,content,source_refs_json,metadata_json) VALUES(10,1,'assistant',?,?,?)",
            (
                'Metabolic / Cardiovascular: mild hyperlipidemia; history of reported hypertension (BP currently 100/70 mmHg).',
                json.dumps([]), json.dumps({'output_format': 'answer'}),
            ),
        )
        c.commit()
        c.close()

    def tearDown(self):
        self.td.cleanup()

    def _db(self):
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        return c

    def test_groq_gets_a_smaller_budget_without_changing_other_providers(self):
        groq = {'base_url': 'https://api.groq.com/openai/v1', 'settings': {}}
        gemini = {'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai', 'settings': {}}

        self.assertEqual(app._ai_context_budget(groq, 'change_plan'), (16000, 2000))
        self.assertEqual(app._conversation_history_char_budget(groq), 4000)
        self.assertEqual(app._change_plan_max_tokens(groq, 2000, 2600), 2000)

        self.assertEqual(app._ai_context_budget(gemini, 'change_plan'), (70000, 8192))
        self.assertEqual(app._conversation_history_char_budget(gemini), 16000)
        self.assertEqual(app._change_plan_max_tokens(gemini, 8192, 2600), 8192)

    def test_clear_negative_correction_does_not_require_nonexistent_record_id(self):
        clarification = {
            'content': json.dumps({
                'response_type': 'clarification',
                'summary': 'Need a target',
                'clarification': 'Which hypertension record should be updated?',
                'risk_level': 'medium', 'warnings': [], 'operations': [],
            })
        }
        ai = {
            'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai',
            'model': 'gemini-3.6-flash', 'api_key': 'test', 'settings': {},
        }
        question = (
            '"history of reported hypertension" needs to be corrected. The doctor investigated it but there was no '
            'confirmed history, and the patient historically has lower BP. No hypertension history.'
        )
        with patch.object(app, 'db', self._db), \
             patch.object(app, 'ensure_ai', return_value=ai), \
             patch.object(app, 'openai_chat_result', side_effect=[clarification, clarification]):
            result = app.propose_ai_change_plan([1], question, session_id=1)

        self.assertEqual(result['response_type'], 'change_plan')
        plan = result['change_plan']
        self.assertEqual(plan['status'], 'proposed')
        self.assertEqual(plan['operations'][0]['operation'], 'assert_correction')
        self.assertEqual(plan['operations'][0]['entity_type'], 'correction')
        self.assertIn('hypertension', plan['operations'][0]['changes']['concept'])

        with self._db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM clinical_corrections').fetchone()[0], 0)
            applied = app.apply_change_plan(c, plan['id'])
            self.assertEqual(applied['status'], 'applied')
            corr = c.execute('SELECT * FROM clinical_corrections WHERE status=\'active\'').fetchone()
            self.assertIsNotNone(corr)
            self.assertEqual(corr['polarity'], 'denied')
            self.assertIn('No hypertension history', corr['corrected_assertion'])
        c.close()


if __name__ == '__main__':
    unittest.main()
