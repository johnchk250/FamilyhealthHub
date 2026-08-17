from __future__ import annotations

import json
import sqlite3
import unittest

import init_db
from services.correction_resolver import build_correction_target_context


class CorrectionResolverTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.executescript(init_db.BASE_SCHEMA)
        self.c.execute("INSERT INTO persons(id,name,relation) VALUES(1,'Momotaz','Mother')")
        self.c.execute("INSERT INTO ai_sessions(id,title,person_ids_json) VALUES(1,'Doctor brief','[1]')")
        self.c.execute(
            "INSERT INTO ai_messages(id,session_id,role,content,source_refs_json) VALUES(10,1,'assistant',?,?)",
            ('Primary diagnoses: history of reported hypertension; recent BP 100/70.', json.dumps([])),
        )
        self.c.commit()

    def tearDown(self):
        self.c.close()

    def test_prior_claim_correction_is_actionable_without_existing_row(self):
        ctx = build_correction_target_context(
            self.c, [1],
            '"history of reported hypertension" is wrong. There is no confirmed history of hypertension.',
            session_id=1,
        )
        self.assertTrue(ctx.actionable_without_record_id)
        self.assertTrue(ctx.has_explicit_negation)
        self.assertEqual(ctx.candidate_count, 0)
        self.assertIn('AI-MSG-10', ctx.refs)
        self.assertIn('NO MATCHING CANONICAL ROW FOUND', ctx.text)
        self.assertIn('hypertension', ctx.terms)

    def test_matching_canonical_record_is_ranked_before_broad_context(self):
        self.c.execute("INSERT INTO conditions(id,person_id,name,status,notes) VALUES(22,1,'Hypertension','active','reported historically')")
        self.c.commit()
        ctx = build_correction_target_context(
            self.c, [1],
            'Correct the hypertension record. It was never a confirmed diagnosis.',
            session_id=1,
        )
        self.assertGreater(ctx.candidate_count, 0)
        self.assertEqual(ctx.top_candidate_ref, 'COND-22')
        self.assertEqual(ctx.top_candidate_type, 'condition')
        self.assertIn('[COND-22]', ctx.text)


if __name__ == '__main__':
    unittest.main()
