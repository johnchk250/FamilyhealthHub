import unittest
import sqlite3
from lifecycle import tombstone_superseded_corrections
from services.clinical_state import validate_mutation_target, resolve_entity_ambiguity

class TestAICorrectionHardening(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript('''
            CREATE TABLE conditions (id INTEGER PRIMARY KEY, person_id INTEGER, name TEXT, status TEXT, updated_at TEXT);
            CREATE TABLE medications (id INTEGER PRIMARY KEY, person_id INTEGER, course_id INTEGER, name TEXT, status TEXT, updated_at TEXT);
            CREATE TABLE clinical_corrections (id INTEGER PRIMARY KEY, person_id INTEGER, entity_type TEXT, subject TEXT, is_active INTEGER, status TEXT, updated_at TEXT);
        ''')

    def tearDown(self):
        self.conn.close()

    def test_prevent_cross_person_mutation(self):
        self.conn.execute("INSERT INTO conditions (id, person_id, name, status) VALUES (1, 101, 'Asthma', 'active')")
        valid, _ = validate_mutation_target(self.conn, 101, "condition", 1)
        self.assertTrue(valid)

        valid, msg = validate_mutation_target(self.conn, 999, "condition", 1)
        self.assertFalse(valid)
        self.assertIn("belongs to person 101", msg)

    def test_clinical_correction_tombstoning(self):
        self.conn.execute('''
            INSERT INTO clinical_corrections (id, person_id, entity_type, subject, is_active, status)
            VALUES (1, 101, 'condition', 'Hypertension', 1, 'active')
        ''')
        tombstone_superseded_corrections(self.conn, 101, "condition", "Hypertension Stage 1")
        row = self.conn.execute("SELECT is_active, status FROM clinical_corrections WHERE id = 1").fetchone()
        self.assertEqual(row["is_active"], 0)
        self.assertEqual(row["status"], "superseded")

    def test_ambiguity_detection(self):
        candidates = [
            {"id": 1, "name": "Metoprolol Tartrate 25mg", "match_score": 0.92},
            {"id": 2, "name": "Metoprolol Succinate 50mg", "match_score": 0.90}
        ]
        res = resolve_entity_ambiguity(candidates, "Stop taking Metoprolol")
        self.assertTrue(res["needs_clarification"])
        self.assertEqual(len(res["candidates"]), 2)

if __name__ == "__main__":
    unittest.main()
