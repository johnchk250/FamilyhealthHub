from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import init_db


LEGACY_V2 = r'''
PRAGMA foreign_keys=OFF;
CREATE TABLE persons (id INTEGER PRIMARY KEY,name TEXT NOT NULL UNIQUE,relation TEXT NOT NULL,is_patient INTEGER NOT NULL DEFAULT 1,sex TEXT,approx_age TEXT,overview TEXT,notes TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE documents (id INTEGER PRIMARY KEY,primary_person_id INTEGER,date TEXT,title TEXT NOT NULL,doc_type TEXT NOT NULL,rel_path TEXT NOT NULL UNIQUE,doctor TEXT,facility TEXT,notes TEXT,verification TEXT NOT NULL DEFAULT 'documented',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE conditions (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL,name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'active',onset_date TEXT,notes TEXT,source_document_id INTEGER,verification TEXT NOT NULL DEFAULT 'summary_derived');
CREATE TABLE visits (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL,episode_id INTEGER,visit_date TEXT NOT NULL,doctor TEXT,specialty TEXT,facility TEXT,reason TEXT,findings TEXT,plan TEXT,source_document_id INTEGER,verification TEXT NOT NULL DEFAULT 'summary_derived');
CREATE TABLE medications (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL,name TEXT NOT NULL,strength TEXT,schedule TEXT,duration TEXT,status TEXT NOT NULL DEFAULT 'needs_confirmation',start_date TEXT,end_date TEXT,reason TEXT,prescriber TEXT,source_document_id INTEGER,notes TEXT,verification TEXT NOT NULL DEFAULT 'needs_verification');
CREATE TABLE tests (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL,name TEXT NOT NULL,test_date TEXT,result_value TEXT,unit TEXT,result_text TEXT,status TEXT NOT NULL DEFAULT 'completed',source_document_id INTEGER,verification TEXT NOT NULL DEFAULT 'summary_derived');
CREATE TABLE timeline (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL,event_date TEXT NOT NULL,event_type TEXT NOT NULL,title TEXT NOT NULL,summary TEXT,source_document_id INTEGER,episode_id INTEGER,verification TEXT NOT NULL DEFAULT 'summary_derived',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE app_meta (key TEXT PRIMARY KEY,value TEXT);
INSERT INTO app_meta(key,value) VALUES('schema_version','2');
INSERT INTO persons(id,name,relation) VALUES(1,'Legacy Person','Self');
INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path) VALUES(10,1,'2026-07-01','Legacy lab','Diagnostic / Report','legacy.pdf');
INSERT INTO tests(id,person_id,name,test_date,result_value,unit,status,source_document_id) VALUES(20,1,'HbA1c','2026-07-01','6.5','%','completed',10);
'''


class DatabaseMigrationTests(unittest.TestCase):
    def _run_init(self, db_path: Path, backup_dir: Path):
        def fake_dirs():
            db_path.parent.mkdir(parents=True, exist_ok=True)
            backup_dir.mkdir(parents=True, exist_ok=True)
        with patch.object(init_db, 'DB_PATH', db_path), \
             patch.object(init_db, 'BACKUPS', backup_dir), \
             patch.object(init_db, 'ensure_dirs', fake_dirs), \
             patch.object(init_db, 'migrate_legacy_storage', lambda: []):
            return init_db.initialize()

    def test_blank_database_initializes_at_schema_v7(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / 'health.db'
            self._run_init(db_path, root / 'backups')
            c = sqlite3.connect(db_path)
            try:
                version = c.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]
                info = list(c.execute('PRAGMA table_info(tests)'))
                cols = {r[1] for r in info}
                status_default = next(r[4] for r in info if r[1] == 'status')
            finally:
                c.close()
            self.assertEqual(version, '7')
            self.assertEqual(status_default, "'ordered'")
            self.assertTrue({'ordered_date','scheduled_date','sample_collected_date','completed_date','cancelled_date','order_source_document_id','result_source_document_id'} <= cols)
            c = sqlite3.connect(db_path)
            try:
                action_cols = {r[1] for r in c.execute('PRAGMA table_info(actions)')}
                source_table = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='action_sources'").fetchone()
                relation_table = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='record_relations'").fetchone()
                evidence_table = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='record_evidence'").fetchone()
                state_table = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='record_states'").fetchone()
                correction_table = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clinical_corrections'").fetchone()
                proposal_cols = {r[1] for r in c.execute('PRAGMA table_info(extraction_proposals)')}
                change_op_cols = {r[1] for r in c.execute('PRAGMA table_info(ai_change_operations)')}
            finally:
                c.close()
            self.assertTrue({'intent_kind','intent_key','attention_state','attention_reason','last_reaffirmed_at','satisfied_by_type','satisfied_by_id','match_confidence','auto_managed'} <= action_cols)
            self.assertIsNotNone(source_table)
            self.assertIsNotNone(relation_table)
            self.assertIsNotNone(evidence_table)
            self.assertIsNotNone(state_table)
            self.assertIsNotNone(correction_table)
            self.assertTrue({'source_start', 'source_end', 'semantic_type'} <= proposal_cols)
            self.assertTrue({'target_entity_type', 'relation_type', 'operation_key', 'entity_operation_key', 'target_operation_key'} <= change_op_cols)
            c = sqlite3.connect(db_path)
            try:
                provider = c.execute(
                    "SELECT backend,text_model,text_base_url,is_active FROM ai_providers WHERE backend='opencode_zen'"
                ).fetchone()
                openrouter = c.execute(
                    "SELECT backend,text_model,text_base_url,is_active FROM ai_providers WHERE backend='openrouter'"
                ).fetchone()
                antigravity = c.execute(
                    "SELECT backend,text_model,text_base_url,is_active FROM ai_providers WHERE backend='antigravity_cli'"
                ).fetchone()
            finally:
                c.close()
            self.assertEqual(provider, ('opencode_zen', 'big-pickle', 'https://opencode.ai/zen/v1', 0))
            self.assertEqual(openrouter, ('openrouter', 'openrouter/free', 'https://openrouter.ai/api/v1', 0))
            self.assertEqual(antigravity, ('antigravity_cli', 'antigravity-default', 'antigravity://cli', 0))

    def test_v2_migration_preserves_rows_and_creates_preupgrade_backup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / 'health.db'
            c = sqlite3.connect(db_path)
            try:
                c.executescript(LEGACY_V2)
            finally:
                c.close()
            notes = self._run_init(db_path, root / 'backups')
            c = sqlite3.connect(db_path)
            try:
                c.row_factory = sqlite3.Row
                row = c.execute('SELECT * FROM tests WHERE id=20').fetchone()
                version = c.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]
                row_dict = dict(row)
            finally:
                c.close()
            self.assertEqual(version, '7')
            self.assertEqual(row_dict['name'], 'HbA1c')
            self.assertEqual(row_dict['result_value'], '6.5')
            self.assertEqual(row_dict['status'], 'completed')
            self.assertEqual(row_dict['completed_date'], '2026-07-01')
            self.assertEqual(row_dict['result_source_document_id'], 10)
            c = sqlite3.connect(db_path)
            try:
                opencode = c.execute(
                    "SELECT backend,text_model FROM ai_providers WHERE backend='opencode_zen'"
                ).fetchone()
                openrouter = c.execute(
                    "SELECT backend,text_model FROM ai_providers WHERE backend='openrouter'"
                ).fetchone()
                antigravity = c.execute(
                    "SELECT backend,text_model FROM ai_providers WHERE backend='antigravity_cli'"
                ).fetchone()
            finally:
                c.close()
            self.assertEqual(opencode, ('opencode_zen', 'big-pickle'))
            self.assertEqual(openrouter, ('openrouter', 'openrouter/free'))
            self.assertEqual(antigravity, ('antigravity_cli', 'antigravity-default'))
            backups = list((root / 'backups').glob('pre_schema_v7_*_health.db'))
            self.assertEqual(len(backups), 1)
            self.assertTrue(any('pre-upgrade database backup' in note for note in notes))

            # Re-running initialization is idempotent: no second migration backup and no row rewrite.
            second_notes = self._run_init(db_path, root / 'backups')
            c = sqlite3.connect(db_path)
            try:
                row2 = c.execute("SELECT name,result_value,status,completed_date,result_source_document_id FROM tests WHERE id=20").fetchone()
            finally:
                c.close()
            self.assertEqual(row2, ('HbA1c', '6.5', 'completed', '2026-07-01', 10))
            self.assertEqual(len(list((root / 'backups').glob('pre_schema_v7_*_health.db'))), 1)
            self.assertFalse(any('pre-upgrade database backup' in note for note in second_notes))

    def test_v3_action_rows_are_preserved_and_reconciled_non_destructively(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / 'health.db'
            c = sqlite3.connect(db_path)
            try:
                c.executescript(LEGACY_V2)
                c.executescript(r"""
                UPDATE app_meta SET value='3' WHERE key='schema_version';
                INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path,doctor,facility)
                  VALUES(11,1,'2026-06-01','Follow-up prescription','Prescription / Visit','rx.pdf','Dr Example','Clinic');
                CREATE TABLE actions (
                  id INTEGER PRIMARY KEY, person_id INTEGER, episode_id INTEGER, title TEXT NOT NULL,
                  due_date TEXT, order_date TEXT, status TEXT NOT NULL DEFAULT 'open', priority TEXT NOT NULL DEFAULT 'normal',
                  action_type TEXT NOT NULL DEFAULT 'task', reason TEXT, due_time TEXT, recurrence TEXT,
                  provenance TEXT NOT NULL DEFAULT 'user_entered', responsible_person TEXT, notes TEXT, source_document_id INTEGER,
                  verification TEXT NOT NULL DEFAULT 'user_asserted', completion_evidence TEXT, escalation_note TEXT, outcome_reason TEXT,
                  resolved_at TEXT, superseded_by_action_id INTEGER, linked_test_id INTEGER,
                  created_at TEXT DEFAULT CURRENT_TIMESTAMP, completed_at TEXT
                );
                INSERT INTO actions(id,person_id,title,order_date,status,priority,action_type,source_document_id,verification,provenance)
                  VALUES(30,1,'Repeat HbA1c','2026-06-01','open','normal','test',11,'documented','document_extracted');
                INSERT INTO actions(id,person_id,title,order_date,status,priority,action_type,source_document_id,verification,provenance)
                  VALUES(31,1,'Continue general lifestyle advice','2026-06-01','open','normal','task',11,'documented','document_extracted');
                """)
            finally:
                c.close()

            notes = self._run_init(db_path, root / 'backups')
            c = sqlite3.connect(db_path)
            c.row_factory = sqlite3.Row
            try:
                repeat = dict(c.execute('SELECT * FROM actions WHERE id=30').fetchone())
                advice = dict(c.execute('SELECT * FROM actions WHERE id=31').fetchone())
                source_count = c.execute('SELECT COUNT(*) FROM action_sources WHERE action_id IN (30,31)').fetchone()[0]
                event_count = c.execute("SELECT COUNT(*) FROM action_events WHERE action_id=30 AND event_type='auto_satisfied'").fetchone()[0]
                version = c.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]
            finally:
                c.close()

            self.assertEqual(version, '7')
            self.assertEqual(repeat['status'], 'done')
            self.assertEqual(repeat['linked_test_id'], 20)
            self.assertEqual(repeat['satisfied_by_type'], 'test')
            self.assertEqual(repeat['satisfied_by_id'], 20)
            self.assertEqual(advice['status'], 'open')
            self.assertEqual(advice['attention_state'], 'background')
            self.assertEqual(source_count, 2)
            self.assertGreaterEqual(event_count, 1)
            self.assertEqual(len(list((root / 'backups').glob('pre_schema_v7_*_health.db'))), 1)
            self.assertTrue(any('Reconciled' in note for note in notes))

    def test_v4_declined_investigation_action_materializes_cancelled_test_without_losing_history(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / 'health.db'
            c = sqlite3.connect(db_path)
            try:
                c.executescript(LEGACY_V2)
                c.executescript(r"""
                UPDATE app_meta SET value='4' WHERE key='schema_version';
                INSERT INTO documents(id,primary_person_id,date,title,doc_type,rel_path,doctor,facility)
                  VALUES(11,1,'2026-05-08','Respiratory prescription','Prescription / Visit','resp-rx.pdf','Dr Example','UHC');
                CREATE TABLE actions (
                  id INTEGER PRIMARY KEY, person_id INTEGER, episode_id INTEGER, title TEXT NOT NULL,
                  due_date TEXT, order_date TEXT, status TEXT NOT NULL DEFAULT 'open', priority TEXT NOT NULL DEFAULT 'normal',
                  action_type TEXT NOT NULL DEFAULT 'task', reason TEXT, due_time TEXT, recurrence TEXT,
                  provenance TEXT NOT NULL DEFAULT 'user_entered', responsible_person TEXT, notes TEXT, source_document_id INTEGER,
                  verification TEXT NOT NULL DEFAULT 'user_asserted', completion_evidence TEXT, escalation_note TEXT, outcome_reason TEXT,
                  resolved_at TEXT, superseded_by_action_id INTEGER, linked_test_id INTEGER,
                  intent_kind TEXT,intent_key TEXT,intent_confidence REAL,attention_state TEXT NOT NULL DEFAULT 'active',
                  attention_reason TEXT,last_reaffirmed_at TEXT,satisfied_by_type TEXT,satisfied_by_id INTEGER,match_confidence REAL,
                  auto_managed INTEGER NOT NULL DEFAULT 0,created_at TEXT DEFAULT CURRENT_TIMESTAMP, completed_at TEXT
                );
                INSERT INTO actions(id,person_id,title,status,priority,action_type,provenance,source_document_id,verification,outcome_reason)
                  VALUES(34,1,'Sputum GeneXpert','declined','normal','test','document_extracted',11,'documented',
                         'Doctor deprioritized GeneXpert after negative AFB microscopy.');
                """)
            finally:
                c.close()

            notes = self._run_init(db_path, root / 'backups')
            c = sqlite3.connect(db_path)
            c.row_factory = sqlite3.Row
            try:
                action = dict(c.execute('SELECT * FROM actions WHERE id=34').fetchone())
                test = dict(c.execute("SELECT * FROM tests WHERE person_id=1 AND lower(name) LIKE '%genexpert%' ORDER BY id DESC LIMIT 1").fetchone())
                relation = c.execute(
                    """SELECT * FROM record_relations WHERE source_entity_type='action' AND source_entity_id=34
                         AND relation_type='represented_by' AND target_entity_type='test' AND target_entity_id=?""",
                    (test['id'],),
                ).fetchone()
                version = c.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]
            finally:
                c.close()

            self.assertEqual(version, '7')
            self.assertEqual(action['status'], 'declined', 'Existing terminal history must not be rewritten')
            self.assertEqual(action['attention_state'], 'background')
            self.assertEqual(action['linked_test_id'], test['id'])
            self.assertEqual(test['status'], 'cancelled')
            self.assertEqual(test['ordered_date'], '2026-05-08')
            self.assertIsNone(test['cancelled_date'], 'Migration must not invent the date of a historical cancellation')
            self.assertIn('deprioritized', test['result_text'].lower())
            self.assertIsNotNone(relation)
            self.assertEqual(len(list((root / 'backups').glob('pre_schema_v7_*_health.db'))), 1)
            self.assertTrue(any('Materialized' in note for note in notes))


    def test_v5_database_upgrades_additively_to_v7_with_correction_store(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / 'health.db'
            c = sqlite3.connect(db_path)
            try:
                c.executescript(LEGACY_V2)
                c.execute("UPDATE app_meta SET value='5' WHERE key='schema_version'")
                c.execute("INSERT INTO conditions(id,person_id,name,status,notes) VALUES(50,1,'Asthma','chronic','preserved')")
                c.commit()
            finally:
                c.close()
            self._run_init(db_path, root / 'backups')
            c = sqlite3.connect(db_path)
            try:
                version = c.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]
                condition = c.execute("SELECT name,status,notes FROM conditions WHERE id=50").fetchone()
                correction_table = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clinical_corrections'").fetchone()
            finally:
                c.close()
            self.assertEqual(version, '7')
            self.assertEqual(condition, ('Asthma', 'chronic', 'preserved'))
            self.assertIsNotNone(correction_table)
            self.assertEqual(len(list((root / 'backups').glob('pre_schema_v7_*_health.db'))), 1)


if __name__ == '__main__':
    unittest.main()
