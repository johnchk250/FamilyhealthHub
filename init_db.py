from __future__ import annotations

import sqlite3
from datetime import datetime
from core.version import SCHEMA_VERSION
from storage import BACKUPS, DB_PATH, ensure_dirs, migrate_legacy_storage
from services.backup_retention import BACKUP_RETENTION_LIMIT, prune_backups

BASE_SCHEMA = r'''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS persons (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  relation TEXT NOT NULL,
  is_patient INTEGER NOT NULL DEFAULT 1,
  sex TEXT,
  approx_age TEXT,
  date_of_birth TEXT,
  overview TEXT,
  notes TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS family_relationships (
  id INTEGER PRIMARY KEY,
  person_a_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  person_b_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  relationship_type TEXT NOT NULL,
  biological INTEGER,
  certainty TEXT NOT NULL DEFAULT 'user_asserted',
  notes TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(person_a_id, person_b_id, relationship_type)
);
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  primary_person_id INTEGER REFERENCES persons(id),
  date TEXT,
  title TEXT NOT NULL,
  doc_type TEXT NOT NULL,
  rel_path TEXT NOT NULL UNIQUE,
  mime_type TEXT,
  sha256 TEXT,
  doctor TEXT,
  facility TEXT,
  notes TEXT,
  processing_status TEXT NOT NULL DEFAULT 'stored',
  verification TEXT NOT NULL DEFAULT 'documented',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS document_people (
  document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'patient',
  PRIMARY KEY (document_id, person_id, role)
);
CREATE TABLE IF NOT EXISTS document_text_sources (
  id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  origin TEXT NOT NULL,
  provider_model TEXT,
  content TEXT NOT NULL,
  verification TEXT NOT NULL DEFAULT 'unverified',
  is_preferred INTEGER NOT NULL DEFAULT 0,
  page_map_json TEXT,
  notes TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_doc_text_document ON document_text_sources(document_id, is_preferred DESC, id DESC);
CREATE VIRTUAL TABLE IF NOT EXISTS document_text_fts USING fts5(
  content,
  document_id UNINDEXED,
  text_source_id UNINDEXED,
  tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS document_text_ai AFTER INSERT ON document_text_sources BEGIN
  INSERT INTO document_text_fts(rowid,content,document_id,text_source_id)
  VALUES(new.id,new.content,new.document_id,new.id);
END;
CREATE TRIGGER IF NOT EXISTS document_text_ad AFTER DELETE ON document_text_sources BEGIN
  DELETE FROM document_text_fts WHERE rowid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS document_text_au AFTER UPDATE OF content ON document_text_sources BEGIN
  UPDATE document_text_fts SET content=new.content,document_id=new.document_id,text_source_id=new.id WHERE rowid=new.id;
END;
CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  start_date TEXT,
  end_date TEXT,
  summary TEXT,
  verification TEXT NOT NULL DEFAULT 'ai_derived'
);
CREATE TABLE IF NOT EXISTS conditions (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  onset_date TEXT,
  notes TEXT,
  source_document_id INTEGER REFERENCES documents(id),
  source_text_source_id INTEGER REFERENCES document_text_sources(id),
  verification TEXT NOT NULL DEFAULT 'ai_derived'
);
CREATE TABLE IF NOT EXISTS visits (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  episode_id INTEGER REFERENCES episodes(id),
  visit_date TEXT NOT NULL,
  doctor TEXT,
  specialty TEXT,
  facility TEXT,
  reason TEXT,
  findings TEXT,
  plan TEXT,
  source_document_id INTEGER REFERENCES documents(id),
  source_text_source_id INTEGER REFERENCES document_text_sources(id),
  verification TEXT NOT NULL DEFAULT 'ai_derived'
);
CREATE TABLE IF NOT EXISTS medications (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  name TEXT NOT NULL,
  strength TEXT,
  schedule TEXT,
  duration TEXT,
  status TEXT NOT NULL DEFAULT 'needs_confirmation',
  start_date TEXT,
  end_date TEXT,
  reason TEXT,
  prescriber TEXT,
  source_document_id INTEGER REFERENCES documents(id),
  source_text_source_id INTEGER REFERENCES document_text_sources(id),
  notes TEXT,
  verification TEXT NOT NULL DEFAULT 'unverified'
);
CREATE TABLE IF NOT EXISTS tests (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  name TEXT NOT NULL,
  test_date TEXT,
  result_value TEXT,
  unit TEXT,
  result_text TEXT,
  status TEXT NOT NULL DEFAULT 'ordered',
  ordered_date TEXT,
  scheduled_date TEXT,
  sample_collected_date TEXT,
  completed_date TEXT,
  cancelled_date TEXT,
  order_source_document_id INTEGER REFERENCES documents(id),
  result_source_document_id INTEGER REFERENCES documents(id),
  source_document_id INTEGER REFERENCES documents(id),
  source_text_source_id INTEGER REFERENCES document_text_sources(id),
  verification TEXT NOT NULL DEFAULT 'ai_derived'
);
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY,
  person_id INTEGER REFERENCES persons(id),
  episode_id INTEGER REFERENCES episodes(id),
  title TEXT NOT NULL,
  due_date TEXT,
  order_date TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  priority TEXT NOT NULL DEFAULT 'normal',
  action_type TEXT NOT NULL DEFAULT 'task',
  reason TEXT,
  due_time TEXT,
  recurrence TEXT,
  provenance TEXT NOT NULL DEFAULT 'user_entered',
  responsible_person TEXT,
  notes TEXT,
  source_document_id INTEGER REFERENCES documents(id),
  verification TEXT NOT NULL DEFAULT 'user_asserted',
  completion_evidence TEXT,
  escalation_note TEXT,
  outcome_reason TEXT,
  resolved_at TEXT,
  superseded_by_action_id INTEGER REFERENCES actions(id),
  linked_test_id INTEGER REFERENCES tests(id),
  intent_kind TEXT,
  intent_key TEXT,
  intent_confidence REAL,
  attention_state TEXT NOT NULL DEFAULT 'active',
  attention_reason TEXT,
  last_reaffirmed_at TEXT,
  satisfied_by_type TEXT,
  satisfied_by_id INTEGER,
  match_confidence REAL,
  auto_managed INTEGER NOT NULL DEFAULT 0,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT
);
CREATE TABLE IF NOT EXISTS action_events (
  id INTEGER PRIMARY KEY,
  action_id INTEGER NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
  event_type TEXT NOT NULL,
  from_status TEXT,
  to_status TEXT,
  occurred_at TEXT NOT NULL,
  reason TEXT,
  evidence TEXT,
  previous_due_date TEXT,
  new_due_date TEXT,
  details_json TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_action_events_action ON action_events(action_id, occurred_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS action_sources (
  id INTEGER PRIMARY KEY,
  action_id INTEGER NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
  document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
  source_text_source_id INTEGER REFERENCES document_text_sources(id) ON DELETE SET NULL,
  source_quote TEXT,
  first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_action_sources_action ON action_sources(action_id,id);
CREATE INDEX IF NOT EXISTS idx_actions_intent ON actions(person_id,intent_key,status);
CREATE INDEX IF NOT EXISTS idx_actions_attention ON actions(attention_state,status,person_id);
CREATE TABLE IF NOT EXISTS timeline (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  event_date TEXT NOT NULL,
  event_type TEXT NOT NULL,
  title TEXT NOT NULL,
  summary TEXT,
  source_document_id INTEGER REFERENCES documents(id),
  source_text_source_id INTEGER REFERENCES document_text_sources(id),
  episode_id INTEGER REFERENCES episodes(id),
  verification TEXT NOT NULL DEFAULT 'ai_derived',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS extraction_proposals (
  id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  person_id INTEGER REFERENCES persons(id),
  fact_type TEXT NOT NULL,
  semantic_type TEXT,
  payload_json TEXT NOT NULL,
  source_text_source_id INTEGER REFERENCES document_text_sources(id),
  source_quote TEXT,
  source_page INTEGER,
  source_start INTEGER,
  source_end INTEGER,
  source_bbox_json TEXT,
  confidence REAL,
  status TEXT NOT NULL DEFAULT 'proposed',
  origin TEXT NOT NULL DEFAULT 'ai_extraction',
  extraction_run_id INTEGER REFERENCES ai_runs(id),
  reliability_state TEXT NOT NULL DEFAULT 'amber',
  reliability_score REAL,
  auto_decision_reason TEXT,
  canonical_entity_type TEXT,
  canonical_entity_id INTEGER,
  original_payload_json TEXT,
  original_person_id INTEGER REFERENCES persons(id),
  was_edited INTEGER NOT NULL DEFAULT 0,
  edited_at TEXT,
  edit_note TEXT,
  resolution_json TEXT,
  resolved_at TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_proposals_doc_status ON extraction_proposals(document_id,status);
CREATE INDEX IF NOT EXISTS idx_proposals_reliability ON extraction_proposals(document_id,reliability_state);
CREATE TABLE IF NOT EXISTS record_revisions (
  id INTEGER PRIMARY KEY,
  entity_type TEXT NOT NULL,
  entity_id INTEGER NOT NULL,
  person_id INTEGER REFERENCES persons(id),
  before_json TEXT,
  after_json TEXT NOT NULL,
  source_document_id INTEGER REFERENCES documents(id),
  change_reason TEXT,
  actor TEXT DEFAULT 'user',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_record_revisions_entity ON record_revisions(entity_type, entity_id, created_at DESC);
CREATE TABLE IF NOT EXISTS record_relations (
  id INTEGER PRIMARY KEY,
  person_id INTEGER REFERENCES persons(id),
  source_entity_type TEXT NOT NULL,
  source_entity_id INTEGER NOT NULL,
  relation_type TEXT NOT NULL,
  target_entity_type TEXT NOT NULL,
  target_entity_id INTEGER NOT NULL,
  confidence REAL,
  provenance TEXT NOT NULL DEFAULT 'system',
  reason TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(source_entity_type,source_entity_id,relation_type,target_entity_type,target_entity_id)
);
CREATE INDEX IF NOT EXISTS idx_record_relations_source ON record_relations(source_entity_type,source_entity_id);
CREATE INDEX IF NOT EXISTS idx_record_relations_target ON record_relations(target_entity_type,target_entity_id);
CREATE INDEX IF NOT EXISTS idx_record_relations_person ON record_relations(person_id,created_at DESC);
CREATE TABLE IF NOT EXISTS record_states (
  entity_type TEXT NOT NULL,
  entity_id INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'voided',
  reason TEXT,
  actor TEXT NOT NULL DEFAULT 'user',
  change_plan_id INTEGER REFERENCES ai_change_plans(id) ON DELETE SET NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(entity_type,entity_id)
);
CREATE INDEX IF NOT EXISTS idx_record_states_state ON record_states(state,entity_type,entity_id);
CREATE TABLE IF NOT EXISTS record_evidence (
  id INTEGER PRIMARY KEY,
  entity_type TEXT NOT NULL,
  entity_id INTEGER NOT NULL,
  field_name TEXT,
  source_kind TEXT NOT NULL,
  source_ref TEXT NOT NULL,
  source_document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
  source_text_source_id INTEGER REFERENCES document_text_sources(id) ON DELETE SET NULL,
  change_plan_id INTEGER REFERENCES ai_change_plans(id) ON DELETE SET NULL,
  assertion_text TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_record_evidence_entity ON record_evidence(entity_type,entity_id,created_at DESC);
CREATE TABLE IF NOT EXISTS clinical_corrections (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  concept TEXT NOT NULL,
  original_claim TEXT,
  corrected_assertion TEXT NOT NULL,
  polarity TEXT NOT NULL DEFAULT 'corrected',
  entity_type TEXT,
  entity_id INTEGER,
  source_refs_json TEXT,
  source_message_id INTEGER REFERENCES ai_messages(id) ON DELETE SET NULL,
  change_plan_id INTEGER REFERENCES ai_change_plans(id) ON DELETE SET NULL,
  reason TEXT,
  verification TEXT NOT NULL DEFAULT 'user_asserted',
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_clinical_corrections_person ON clinical_corrections(person_id,status,updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_clinical_corrections_concept ON clinical_corrections(person_id,concept,status);
CREATE TABLE IF NOT EXISTS ai_api_keys (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  api_key TEXT NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ai_providers (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  provider_type TEXT NOT NULL DEFAULT 'cloud',
  backend TEXT NOT NULL DEFAULT 'openai_compatible',
  reasoning_effort TEXT NOT NULL DEFAULT 'default',
  text_model TEXT NOT NULL,
  text_base_url TEXT NOT NULL,
  text_api_key TEXT,
  api_key_id INTEGER REFERENCES ai_api_keys(id) ON DELETE SET NULL,
  text_managed_ref TEXT,
  vision_model TEXT,
  vision_base_url TEXT,
  vision_api_key TEXT,
  vision_managed_ref TEXT,
  vision_backend TEXT DEFAULT 'openai_compatible',
  context_tokens INTEGER DEFAULT 8192,
  auto_start INTEGER DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 0,
  description TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ai_settings (
  id INTEGER PRIMARY KEY CHECK(id=1),
  enabled INTEGER NOT NULL DEFAULT 0,
  profile TEXT NOT NULL DEFAULT 'compact',
  text_backend TEXT NOT NULL DEFAULT 'llamacpp',
  text_base_url TEXT NOT NULL DEFAULT 'http://127.0.0.1:11500/v1',
  text_model TEXT NOT NULL DEFAULT 'openbmb/MiniCPM5-1B-GGUF:Q4_K_M',
  reasoning_effort TEXT NOT NULL DEFAULT 'default',
  text_managed_ref TEXT DEFAULT 'openbmb/MiniCPM5-1B-GGUF:Q4_K_M',
  text_api_key TEXT,
  api_key_id INTEGER REFERENCES ai_api_keys(id) ON DELETE SET NULL,
  vision_backend TEXT NOT NULL DEFAULT 'llamacpp',
  vision_base_url TEXT NOT NULL DEFAULT 'http://127.0.0.1:11501/v1',
  vision_model TEXT NOT NULL DEFAULT 'openbmb/MiniCPM-V-4.6-gguf:Q4_K_M',
  vision_managed_ref TEXT DEFAULT 'openbmb/MiniCPM-V-4.6-gguf:Q4_K_M',
  vision_api_key TEXT,
  context_tokens INTEGER NOT NULL DEFAULT 8192,
  auto_start INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
INSERT OR IGNORE INTO ai_settings(id) VALUES(1);
CREATE TABLE IF NOT EXISTS ai_runs (
  id INTEGER PRIMARY KEY,
  run_type TEXT NOT NULL,
  person_ids_json TEXT,
  document_ids_json TEXT,
  model TEXT,
  prompt_summary TEXT,
  status TEXT NOT NULL DEFAULT 'started',
  input_chars INTEGER DEFAULT 0,
  output_chars INTEGER DEFAULT 0,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  finished_at TEXT,
  error TEXT
);
CREATE TABLE IF NOT EXISTS ai_sessions (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  person_ids_json TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ai_messages (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  source_refs_json TEXT,
  metadata_json TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ai_change_plans (
  id INTEGER PRIMARY KEY,
  session_id INTEGER REFERENCES ai_sessions(id) ON DELETE SET NULL,
  request TEXT NOT NULL,
  person_ids_json TEXT NOT NULL,
  response_type TEXT NOT NULL DEFAULT 'change_plan',
  summary TEXT NOT NULL DEFAULT '',
  clarification TEXT,
  risk_level TEXT NOT NULL DEFAULT 'medium',
  status TEXT NOT NULL DEFAULT 'proposed',
  model TEXT,
  warnings_json TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  applied_at TEXT
);
CREATE TABLE IF NOT EXISTS ai_change_operations (
  id INTEGER PRIMARY KEY,
  plan_id INTEGER NOT NULL REFERENCES ai_change_plans(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL DEFAULT 0,
  operation TEXT NOT NULL,
  operation_key TEXT,
  entity_type TEXT NOT NULL,
  entity_id INTEGER NOT NULL,
  entity_operation_key TEXT,
  target_entity_id INTEGER,
  target_entity_type TEXT,
  target_operation_key TEXT,
  relation_type TEXT,
  before_json TEXT NOT NULL,
  after_json TEXT NOT NULL,
  changes_json TEXT,
  reason TEXT,
  source_refs_json TEXT,
  risk_level TEXT NOT NULL DEFAULT 'medium',
  status TEXT NOT NULL DEFAULT 'proposed',
  expected_hash TEXT NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  applied_at TEXT
);
CREATE TABLE IF NOT EXISTS generated_artifacts (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  artifact_type TEXT NOT NULL,
  content TEXT NOT NULL,
  mime_type TEXT NOT NULL DEFAULT 'text/markdown',
  person_ids_json TEXT,
  source_refs_json TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS app_meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE INDEX IF NOT EXISTS idx_docs_person_date ON documents(primary_person_id, date);
CREATE INDEX IF NOT EXISTS idx_timeline_person_date ON timeline(person_id, event_date DESC);
CREATE INDEX IF NOT EXISTS idx_actions_person_status ON actions(person_id, status);
CREATE INDEX IF NOT EXISTS idx_meds_person_status ON medications(person_id, status);
CREATE INDEX IF NOT EXISTS idx_tests_person_date ON tests(person_id, test_date DESC);
CREATE INDEX IF NOT EXISTS idx_tests_person_status ON tests(person_id, status);
CREATE INDEX IF NOT EXISTS idx_ai_change_plans_session ON ai_change_plans(session_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_change_plans_status ON ai_change_plans(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_change_operations_plan ON ai_change_operations(plan_id, sequence, id);
'''


def columns(c: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def add_column(c: sqlite3.Connection, table: str, definition: str) -> None:
    name = definition.split()[0]
    if name not in columns(c, table):
        c.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")


def migrate_v1(c: sqlite3.Connection) -> None:
    # SQLite CREATE TABLE IF NOT EXISTS does not add new columns to v1 tables.
    if "persons" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "persons", "date_of_birth TEXT")
    if "documents" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "documents", "mime_type TEXT")
        add_column(c, "documents", "sha256 TEXT")
        add_column(c, "documents", "processing_status TEXT NOT NULL DEFAULT 'stored'")
        add_column(c, "documents", "page_count INTEGER")
        add_column(c, "documents", "processed_pages INTEGER")
    for table in ("conditions", "visits", "medications", "tests", "timeline"):
        if table in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            add_column(c, table, "source_text_source_id INTEGER REFERENCES document_text_sources(id)")
    if "tests" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "tests", "ordered_date TEXT")
        add_column(c, "tests", "scheduled_date TEXT")
        add_column(c, "tests", "sample_collected_date TEXT")
        add_column(c, "tests", "completed_date TEXT")
        add_column(c, "tests", "cancelled_date TEXT")
        add_column(c, "tests", "order_source_document_id INTEGER REFERENCES documents(id)")
        add_column(c, "tests", "result_source_document_id INTEGER REFERENCES documents(id)")
    if "ai_messages" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "ai_messages", "metadata_json TEXT")
    if "ai_providers" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "ai_providers", "reasoning_effort TEXT NOT NULL DEFAULT 'default'")
        add_column(c, "ai_providers", "api_key_id INTEGER REFERENCES ai_api_keys(id) ON DELETE SET NULL")
    if "ai_settings" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "ai_settings", "reasoning_effort TEXT NOT NULL DEFAULT 'default'")
        add_column(c, "ai_settings", "api_key_id INTEGER REFERENCES ai_api_keys(id) ON DELETE SET NULL")
    if "actions" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "actions", "action_type TEXT NOT NULL DEFAULT 'task'")
        add_column(c, "actions", "reason TEXT")
        add_column(c, "actions", "due_time TEXT")
        add_column(c, "actions", "recurrence TEXT")
        add_column(c, "actions", "provenance TEXT NOT NULL DEFAULT 'user_entered'")
        add_column(c, "actions", "responsible_person TEXT")
        add_column(c, "actions", "completion_evidence TEXT")
        add_column(c, "actions", "escalation_note TEXT")
        add_column(c, "actions", "outcome_reason TEXT")
        add_column(c, "actions", "resolved_at TEXT")
        add_column(c, "actions", "superseded_by_action_id INTEGER REFERENCES actions(id)")
        add_column(c, "actions", "linked_test_id INTEGER REFERENCES tests(id)")
        add_column(c, "actions", "order_date TEXT")
        add_column(c, "actions", "intent_kind TEXT")
        add_column(c, "actions", "intent_key TEXT")
        add_column(c, "actions", "intent_confidence REAL")
        add_column(c, "actions", "attention_state TEXT NOT NULL DEFAULT 'active'")
        add_column(c, "actions", "attention_reason TEXT")
        add_column(c, "actions", "last_reaffirmed_at TEXT")
        add_column(c, "actions", "satisfied_by_type TEXT")
        add_column(c, "actions", "satisfied_by_id INTEGER")
        add_column(c, "actions", "match_confidence REAL")
        add_column(c, "actions", "auto_managed INTEGER NOT NULL DEFAULT 0")
    if "extraction_proposals" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "extraction_proposals", "original_payload_json TEXT")
        add_column(c, "extraction_proposals", "original_person_id INTEGER REFERENCES persons(id)")
        add_column(c, "extraction_proposals", "was_edited INTEGER NOT NULL DEFAULT 0")
        add_column(c, "extraction_proposals", "edited_at TEXT")
        add_column(c, "extraction_proposals", "edit_note TEXT")
        add_column(c, "extraction_proposals", "resolution_json TEXT")
        add_column(c, "extraction_proposals", "resolved_at TEXT")
        add_column(c, "extraction_proposals", "origin TEXT NOT NULL DEFAULT 'ai_extraction'")
        add_column(c, "extraction_proposals", "extraction_run_id INTEGER REFERENCES ai_runs(id)")
        add_column(c, "extraction_proposals", "reliability_state TEXT NOT NULL DEFAULT 'amber'")
        add_column(c, "extraction_proposals", "reliability_score REAL")
        add_column(c, "extraction_proposals", "auto_decision_reason TEXT")
        add_column(c, "extraction_proposals", "canonical_entity_type TEXT")
        add_column(c, "extraction_proposals", "canonical_entity_id INTEGER")
        add_column(c, "extraction_proposals", "semantic_type TEXT")
        add_column(c, "extraction_proposals", "source_start INTEGER")
        add_column(c, "extraction_proposals", "source_end INTEGER")
    c.execute("""CREATE TABLE IF NOT EXISTS record_revisions (
      id INTEGER PRIMARY KEY,
      entity_type TEXT NOT NULL,
      entity_id INTEGER NOT NULL,
      person_id INTEGER REFERENCES persons(id),
      before_json TEXT,
      after_json TEXT NOT NULL,
      source_document_id INTEGER REFERENCES documents(id),
      change_reason TEXT,
      actor TEXT DEFAULT 'user',
      created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_record_revisions_entity ON record_revisions(entity_type, entity_id, created_at DESC)")
    if "ai_settings" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "ai_settings", "text_api_key TEXT")
        add_column(c, "ai_settings", "vision_api_key TEXT")
    if "ai_change_operations" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        add_column(c, "ai_change_operations", "target_entity_type TEXT")
        add_column(c, "ai_change_operations", "relation_type TEXT")
        add_column(c, "ai_change_operations", "operation_key TEXT")
        add_column(c, "ai_change_operations", "entity_operation_key TEXT")
        add_column(c, "ai_change_operations", "target_operation_key TEXT")


def rebuild_fts(c: sqlite3.Connection) -> None:
    count = c.execute("SELECT COUNT(*) FROM document_text_fts").fetchone()[0]
    src = c.execute("SELECT COUNT(*) FROM document_text_sources").fetchone()[0]
    if src and not count:
        c.execute("INSERT INTO document_text_fts(rowid,content,document_id,text_source_id) SELECT id,content,document_id,id FROM document_text_sources")


def consolidate_default_groq_providers(c: sqlite3.Connection) -> None:
    """Collapse the two legacy seeded Groq rows into one selectable provider."""
    legacy_models = {"llama-3.3-70b-versatile", "qwen/qwen3.6-27b"}
    legacy_names = {"Groq · Llama 3.3 70B", "Groq · Qwen 3.6 27B"}
    providers = c.execute(
        "SELECT id, is_active, text_model, name, api_key_id, text_api_key FROM ai_providers WHERE backend='groq' ORDER BY is_active DESC, id ASC"
    ).fetchall()
    legacy = [p for p in providers if p[2] in legacy_models or p[3] in legacy_names]
    if len(legacy) < 2:
        return

    # Keep the active row so the user's current model/key remains selected.
    target = next((p for p in legacy if p[1]), legacy[0])
    if target[4] is None:
        source_key = next((p[4] for p in legacy if p[4] is not None), None)
        if source_key is not None:
            c.execute("UPDATE ai_providers SET api_key_id=? WHERE id=?", (source_key, target[0]))
    if not target[5]:
        source_text_key = next((p[5] for p in legacy if p[5]), None)
        if source_text_key:
            c.execute("UPDATE ai_providers SET text_api_key=? WHERE id=?", (source_text_key, target[0]))
    c.execute(
        """UPDATE ai_providers SET name='Groq', description=? WHERE id=?""",
        ("Select a fast Groq model for cloud-based reasoning and clinician briefs.", target[0]),
    )
    for provider in legacy:
        if provider[0] != target[0]:
            c.execute("DELETE FROM ai_providers WHERE id=?", (provider[0],))


def seed_ai_providers(c: sqlite3.Connection) -> None:
    count = c.execute("SELECT COUNT(*) FROM ai_providers").fetchone()[0]
    if count == 0:
        curr = c.execute("SELECT * FROM ai_settings WHERE id=1").fetchone()
        curr_cols = [col[1] for col in c.execute("PRAGMA table_info(ai_settings)").fetchall()]
        curr_dict = dict(zip(curr_cols, curr)) if curr else {}
        curr_profile = curr_dict.get("profile", "compact")
        curr_key = curr_dict.get("text_api_key")
        groq_model = "qwen/qwen3.6-27b" if "qwen" in str(curr_profile).lower() else "llama-3.3-70b-versatile"
        migrated_key_id = None
        if curr_key:
            c.execute(
                "INSERT OR IGNORE INTO ai_api_keys(name, api_key) VALUES(?, ?)",
                ("Migrated API key", curr_key),
            )
            migrated_key_id = c.execute(
                "SELECT id FROM ai_api_keys WHERE name=?", ("Migrated API key",)
            ).fetchone()[0]
        
        defaults = [
            (
                "Google Gemini 3.7 Flash",
                "cloud",
                "google_gemini",
                "gemini-3.7-flash",
                "https://generativelanguage.googleapis.com/v1beta/openai/",
                curr_key if "gemini" in curr_profile else None,
                "gemini-3.7-flash",
                "gemini-3.7-flash",
                "https://generativelanguage.googleapis.com/v1beta/openai/",
                curr_key if "gemini" in curr_profile else None,
                "gemini-3.7-flash",
                "google_gemini",
                8192,
                0,
                1 if "gemini" in curr_profile else 0,
                "Google flagship multimodal model with native handwriting OCR, structured extraction, and 1M context.",
            ),
            (
                "Groq",
                "cloud",
                "groq",
                groq_model,
                "https://api.groq.com/openai/v1",
                curr_key if ("groq" in curr_profile or curr_key) else None,
                groq_model,
                groq_model,
                "https://api.groq.com/openai/v1",
                curr_key if ("groq" in curr_profile or curr_key) else None,
                groq_model,
                "groq",
                8192,
                0,
                1 if curr_profile in ("groq_llama70b", "groq_qwen27b") or (curr_key and curr_profile not in ("compact", "balanced")) else 0,
                "Select a fast Groq model for cloud-based reasoning and clinician briefs.",
            ),
            (
                "OpenCode · Free Models",
                "cloud",
                "opencode_zen",
                "big-pickle",
                "https://opencode.ai/zen/v1",
                None,
                "big-pickle",
                "big-pickle",
                "https://opencode.ai/zen/v1",
                None,
                "big-pickle",
                "opencode_zen",
                8192,
                0,
                0,
                "OpenCode Zen free chat models through an OpenAI-compatible gateway. Availability and rate limits are controlled by OpenCode.",
            ),
            (
                "Local Compact (1B)",
                "local",
                "llamacpp",
                "openbmb/MiniCPM5-1B-GGUF:Q4_K_M",
                "http://127.0.0.1:11500/v1",
                None,
                "openbmb/MiniCPM5-1B-GGUF:Q4_K_M",
                "openbmb/MiniCPM-V-4.6-gguf:Q4_K_M",
                "http://127.0.0.1:11501/v1",
                None,
                "openbmb/MiniCPM-V-4.6-gguf:Q4_K_M",
                "llamacpp",
                8192,
                1,
                1 if curr_profile == "compact" and not curr_key else 0,
                "Offline local execution with minimal RAM footprint.",
            ),
            (
                "Local Balanced (Qwen 4B)",
                "local",
                "llamacpp",
                "Qwen/Qwen3-4B-GGUF:Q4_K_M",
                "http://127.0.0.1:11500/v1",
                None,
                "Qwen/Qwen3-4B-GGUF:Q4_K_M",
                "openbmb/MiniCPM-V-4.6-gguf:Q4_K_M",
                "http://127.0.0.1:11501/v1",
                None,
                "openbmb/MiniCPM-V-4.6-gguf:Q4_K_M",
                "llamacpp",
                8192,
                1,
                1 if curr_profile == "balanced" and not curr_key else 0,
                "Offline local GGUF model.",
            ),
        ]
        
        has_active = any(d[14] == 1 for d in defaults)
        if not has_active:
            defaults[1] = (*defaults[1][:14], 1, defaults[1][15])
            
        c.executemany(
            """INSERT INTO ai_providers(
                name, provider_type, backend, text_model, text_base_url, text_api_key, text_managed_ref,
                vision_model, vision_base_url, vision_api_key, vision_managed_ref, vision_backend,
                context_tokens, auto_start, is_active, description
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            defaults,
        )
        if migrated_key_id:
            c.execute(
                "UPDATE ai_providers SET api_key_id=? WHERE text_api_key=? AND api_key_id IS NULL",
                (migrated_key_id, curr_key),
            )
            c.execute("UPDATE ai_settings SET api_key_id=? WHERE id=1 AND api_key_id IS NULL", (migrated_key_id,))

    consolidate_default_groq_providers(c)

    def ensure_saved_key(value: str, preferred_name: str) -> int:
        existing = c.execute("SELECT id FROM ai_api_keys WHERE api_key=? LIMIT 1", (value,)).fetchone()
        if existing:
            return existing[0]
        name = preferred_name
        suffix = 2
        while c.execute("SELECT 1 FROM ai_api_keys WHERE name=?", (name,)).fetchone():
            name = f"{preferred_name} {suffix}"
            suffix += 1
        cur = c.execute("INSERT INTO ai_api_keys(name, api_key) VALUES(?, ?)", (name, value))
        return cur.lastrowid

    # Convert credentials from older provider rows into selectable named keys.
    for legacy in c.execute(
        "SELECT id, text_api_key FROM ai_providers WHERE COALESCE(text_api_key,'')<>'' AND api_key_id IS NULL"
    ).fetchall():
        key_id = ensure_saved_key(legacy[1], f"Migrated API key {legacy[0]}")
        c.execute("UPDATE ai_providers SET api_key_id=? WHERE id=?", (key_id, legacy[0]))

    # The first OpenRouter UI template used the generic backend name. Promote
    # those rows so existing vaults receive the live catalog and key checks.
    c.execute(
        """UPDATE ai_providers SET backend='openrouter', vision_backend='openrouter'
           WHERE lower(COALESCE(text_base_url,'')) LIKE '%openrouter.ai%'
             AND backend='openai_compatible'"""
    )
    legacy_settings = c.execute(
        "SELECT text_api_key FROM ai_settings WHERE id=1 AND COALESCE(text_api_key,'')<>'' AND api_key_id IS NULL"
    ).fetchone()
    if legacy_settings:
        key_id = ensure_saved_key(legacy_settings[0], "Migrated API key")
        c.execute("UPDATE ai_settings SET api_key_id=? WHERE id=1", (key_id,))

    # Add the supported Codex App Server provider to existing vaults without
    # changing the currently active provider or storing a second credential.
    codex_exists = c.execute(
        "SELECT 1 FROM ai_providers WHERE backend='codex_app_server' LIMIT 1"
    ).fetchone()
    if not codex_exists:
        c.execute(
            """INSERT INTO ai_providers(
                name, provider_type, backend, text_model, text_base_url, text_api_key, text_managed_ref,
                vision_model, vision_base_url, vision_api_key, vision_managed_ref, vision_backend,
                context_tokens, auto_start, is_active, description
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "Codex · ChatGPT usage",
                "chatgpt",
                "codex_app_server",
                "codex-default",
                "codex://app-server",
                None,
                "codex-default",
                "codex-default",
                "codex://app-server",
                None,
                "codex-default",
                "codex_app_server",
                8192,
                0,
                0,
                "Use the installed Codex App Server with ChatGPT-managed sign-in and rate limits. Text and image requests are sent to OpenAI through Codex.",
            ),
        )

    # Add the OpenCode Zen free-model provider to existing vaults without
    # changing the currently active provider or requiring a credential.
    opencode_exists = c.execute(
        "SELECT 1 FROM ai_providers WHERE backend='opencode_zen' LIMIT 1"
    ).fetchone()
    if not opencode_exists:
        c.execute(
            """INSERT INTO ai_providers(
                name, provider_type, backend, text_model, text_base_url, text_api_key, text_managed_ref,
                vision_model, vision_base_url, vision_api_key, vision_managed_ref, vision_backend,
                context_tokens, auto_start, is_active, description
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "OpenCode · Free Models",
                "cloud",
                "opencode_zen",
                "big-pickle",
                "https://opencode.ai/zen/v1",
                None,
                "big-pickle",
                "big-pickle",
                "https://opencode.ai/zen/v1",
                None,
                "big-pickle",
                "opencode_zen",
                8192,
                0,
                0,
                "OpenCode Zen free chat models through an OpenAI-compatible gateway. Availability and rate limits are controlled by OpenCode.",
            ),
        )

    # Add OpenRouter as an inactive selectable provider. A saved key is still
    # required before activation, so existing users are not switched silently.
    openrouter_exists = c.execute(
        "SELECT 1 FROM ai_providers WHERE backend='openrouter' LIMIT 1"
    ).fetchone()
    if not openrouter_exists:
        c.execute(
            """INSERT INTO ai_providers(
                name, provider_type, backend, text_model, text_base_url, text_api_key, text_managed_ref,
                vision_model, vision_base_url, vision_api_key, vision_managed_ref, vision_backend,
                context_tokens, auto_start, is_active, description
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "OpenRouter · Free Models",
                "cloud",
                "openrouter",
                "openrouter/free",
                "https://openrouter.ai/api/v1",
                None,
                "openrouter/free",
                "openrouter/free",
                "https://openrouter.ai/api/v1",
                None,
                "openrouter/free",
                "openrouter",
                8192,
                0,
                0,
                "Live OpenRouter free-model catalog through an OpenAI-compatible gateway. Availability and rate limits are controlled by OpenRouter.",
            ),
        )

def _existing_schema_version() -> int:
    if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
        return 0
    c = None
    try:
        c = sqlite3.connect(DB_PATH)
        has_meta = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_meta'").fetchone()
        if not has_meta:
            return 1
        row = c.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
        return int(row[0]) if row and str(row[0]).isdigit() else 1
    except sqlite3.DatabaseError:
        return 0
    finally:
        if c:
            c.close()


def _backup_before_upgrade(target_version: int) -> str | None:
    current = _existing_schema_version()
    if current <= 0 or current >= target_version:
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = BACKUPS / f"pre_schema_v{target_version}_{stamp}_health.db"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    return f"Created pre-upgrade database backup: {target}"


def initialize() -> list[str]:
    ensure_dirs()
    notes = migrate_legacy_storage()
    backup_note = _backup_before_upgrade(SCHEMA_VERSION)
    if backup_note:
        notes.append(backup_note)
    c = sqlite3.connect(DB_PATH)
    # Migration/backfill services use named columns. sqlite3.Row remains fully
    # compatible with existing positional indexing while making v4 backfills safe.
    c.row_factory = sqlite3.Row
    try:
        # Establish WAL once during single-threaded bootstrap so the first
        # concurrent HTTP requests do not race while changing journal mode.
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        # First create legacy-compatible base tables where needed, then migrate columns,
        # then execute the complete schema.
        legacy_bootstrap = '''
        CREATE TABLE IF NOT EXISTS persons (id INTEGER PRIMARY KEY,name TEXT NOT NULL UNIQUE,relation TEXT NOT NULL,is_patient INTEGER NOT NULL DEFAULT 1,sex TEXT,approx_age TEXT,overview TEXT,notes TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY,primary_person_id INTEGER REFERENCES persons(id),date TEXT,title TEXT NOT NULL,doc_type TEXT NOT NULL,rel_path TEXT NOT NULL UNIQUE,doctor TEXT,facility TEXT,notes TEXT,verification TEXT NOT NULL DEFAULT 'documented',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS conditions (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL REFERENCES persons(id),name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'active',onset_date TEXT,notes TEXT,source_document_id INTEGER REFERENCES documents(id),verification TEXT NOT NULL DEFAULT 'summary_derived');
        CREATE TABLE IF NOT EXISTS visits (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL REFERENCES persons(id),episode_id INTEGER,visit_date TEXT NOT NULL,doctor TEXT,specialty TEXT,facility TEXT,reason TEXT,findings TEXT,plan TEXT,source_document_id INTEGER REFERENCES documents(id),verification TEXT NOT NULL DEFAULT 'summary_derived');
        CREATE TABLE IF NOT EXISTS medications (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL REFERENCES persons(id),name TEXT NOT NULL,strength TEXT,schedule TEXT,duration TEXT,status TEXT NOT NULL DEFAULT 'needs_confirmation',start_date TEXT,end_date TEXT,reason TEXT,prescriber TEXT,source_document_id INTEGER REFERENCES documents(id),notes TEXT,verification TEXT NOT NULL DEFAULT 'needs_verification');
        CREATE TABLE IF NOT EXISTS tests (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL REFERENCES persons(id),name TEXT NOT NULL,test_date TEXT,result_value TEXT,unit TEXT,result_text TEXT,status TEXT NOT NULL DEFAULT 'ordered',source_document_id INTEGER REFERENCES documents(id),verification TEXT NOT NULL DEFAULT 'summary_derived');
        CREATE TABLE IF NOT EXISTS timeline (id INTEGER PRIMARY KEY,person_id INTEGER NOT NULL REFERENCES persons(id),event_date TEXT NOT NULL,event_type TEXT NOT NULL,title TEXT NOT NULL,summary TEXT,source_document_id INTEGER REFERENCES documents(id),episode_id INTEGER,verification TEXT NOT NULL DEFAULT 'summary_derived',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        '''
        c.executescript(legacy_bootstrap)
        # document_text_sources must exist before FK columns are added.
        c.execute('''CREATE TABLE IF NOT EXISTS document_text_sources (
          id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          kind TEXT NOT NULL, origin TEXT NOT NULL, provider_model TEXT, content TEXT NOT NULL,
          verification TEXT NOT NULL DEFAULT 'unverified', is_preferred INTEGER NOT NULL DEFAULT 0,
          page_map_json TEXT, notes TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        migrate_v1(c)
        c.executescript(BASE_SCHEMA)
        # Additive persisted extraction-job snapshots.  The live worker remains
        # cooperative, while restart recovery can now inspect durable state.
        c.execute('''CREATE TABLE IF NOT EXISTS extraction_jobs (
          id INTEGER PRIMARY KEY,
          ai_run_id INTEGER REFERENCES ai_runs(id) ON DELETE SET NULL,
          document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
          job_kind TEXT NOT NULL DEFAULT 'structured_extraction',
          status TEXT NOT NULL, phase TEXT, message TEXT, model TEXT,
          completed INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
          facts_found INTEGER NOT NULL DEFAULT 0, model_calls INTEGER NOT NULL DEFAULT 0,
          result_json TEXT, error TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        existing_job_columns = {row[1] for row in c.execute("PRAGMA table_info(extraction_jobs)")}
        for column, definition in {
            "job_kind": "TEXT NOT NULL DEFAULT 'structured_extraction'",
            "completed": "INTEGER NOT NULL DEFAULT 0", "total": "INTEGER NOT NULL DEFAULT 0",
            "facts_found": "INTEGER NOT NULL DEFAULT 0", "model_calls": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if column not in existing_job_columns:
                c.execute(f"ALTER TABLE extraction_jobs ADD COLUMN {column} {definition}")
        c.execute("CREATE INDEX IF NOT EXISTS idx_extraction_jobs_status ON extraction_jobs(status)")
        c.execute("UPDATE extraction_jobs SET status='interrupted', phase='interrupted', message='Interrupted by application restart', updated_at=CURRENT_TIMESTAMP WHERE status IN ('queued','running')")
        # Preserve all legacy test rows while populating lifecycle metadata where safe.
        c.execute("UPDATE tests SET completed_date=COALESCE(completed_date,test_date), result_source_document_id=COALESCE(result_source_document_id,source_document_id) WHERE status='completed'")
        c.execute("UPDATE tests SET ordered_date=COALESCE(ordered_date,test_date), order_source_document_id=COALESCE(order_source_document_id,source_document_id) WHERE status='ordered'")
        c.execute('''INSERT INTO action_events(action_id,event_type,from_status,to_status,occurred_at,reason,evidence,previous_due_date,new_due_date,details_json)
          SELECT a.id,'baseline',NULL,a.status,COALESCE(a.resolved_at,a.completed_at,a.created_at,CURRENT_TIMESTAMP),
                 a.outcome_reason,a.completion_evidence,NULL,a.due_date,'{"migration":"Existing action state captured when audited outcomes were enabled."}'
          FROM actions a
          WHERE NOT EXISTS(SELECT 1 FROM action_events e WHERE e.action_id=a.id)''')
        backfilled_dates = c.execute(
            """UPDATE actions SET order_date=(SELECT date FROM documents d WHERE d.id=actions.source_document_id)
               WHERE order_date IS NULL AND source_document_id IS NOT NULL
                 AND EXISTS(SELECT 1 FROM documents d WHERE d.id=actions.source_document_id AND d.date IS NOT NULL AND d.date<>'')"""
        ).rowcount
        if backfilled_dates:
            notes.append(f"Set order/recommendation dates for {backfilled_dates} document-derived task(s).")
        try:
            from services.intents import backfill_action_intents
            intent_stats = backfill_action_intents(c)
            if intent_stats.get("duplicates_superseded"):
                notes.append(f"Consolidated {intent_stats['duplicates_superseded']} duplicate task(s) without deleting history.")
            if intent_stats.get("backgrounded"):
                notes.append(f"Moved {intent_stats['backgrounded']} low-signal/stale task(s) out of current attention while preserving them in history.")
        except Exception as exc:
            notes.append(f"Action-intent backfill was skipped safely: {exc}")
        try:
            from services.tests import backfill_action_links
            linked = backfill_action_links(c)
            if linked:
                notes.append(f"Reconciled {linked} open task(s) with completed test results.")
        except Exception as exc:
            notes.append(f"Action/result reconciliation was skipped safely: {exc}")
        try:
            from services.intents import backfill_action_evidence
            evidence_stats = backfill_action_evidence(c)
            total_evidence = evidence_stats.get("visits", 0) + evidence_stats.get("documents", 0) + evidence_stats.get("medications", 0)
            if total_evidence:
                notes.append(
                    f"Reconciled {total_evidence} open task(s) with existing visit/document evidence "
                    f"({evidence_stats.get('visits', 0)} visit, {evidence_stats.get('medications', 0)} medication, "
                    f"{evidence_stats.get('documents', 0)} document)."
                )
        except Exception as exc:
            notes.append(f"Visit/document/medication task reconciliation was skipped safely: {exc}")
        try:
            from services.intents import repair_invalid_auto_satisfactions
            repaired_stats = repair_invalid_auto_satisfactions(c)
            if repaired_stats.get("repaired"):
                notes.append(
                    f"Reopened {repaired_stats['repaired']} historical task(s) whose automatic completion evidence was earlier than the scheduled intent."
                )
        except Exception as exc:
            notes.append(f"Historical auto-completion repair was skipped safely: {exc}")
        try:
            from services.clinical_state import backfill_legacy_investigation_actions
            v5_stats = backfill_legacy_investigation_actions(c)
            if v5_stats.get("materialized"):
                notes.append(f"Materialized {v5_stats['materialized']} legacy investigation task(s) into the canonical test lifecycle without deleting history.")
            if v5_stats.get("superseded"):
                notes.append(f"Removed {v5_stats['superseded']} legacy duplicate investigation task(s) from current attention while preserving their audit history.")
        except Exception as exc:
            notes.append(f"Schema-v5 investigation reconciliation was skipped safely: {exc}")
        rebuild_fts(c)
        seed_ai_providers(c)
        c.execute("INSERT OR REPLACE INTO app_meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
        c.commit()
    finally:
        c.close()
    retention = prune_backups(BACKUPS, keep=BACKUP_RETENTION_LIMIT)
    if retention["deleted"]:
        notes.append(f"Removed {len(retention['deleted'])} backup copy/copies older than the newest {BACKUP_RETENTION_LIMIT}.")
    if retention["errors"]:
        notes.append(f"Could not remove {len(retention['errors'])} older backup copy/copies because they were in use.")
    return notes


if __name__ == "__main__":
    notes = initialize()
    print(f"Initialized Family Health Hub database: {DB_PATH}")
    for note in notes:
        print(note)
