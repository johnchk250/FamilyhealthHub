from __future__ import annotations

import sqlite3


MINIMAL_SCHEMA = r'''
PRAGMA foreign_keys=ON;
CREATE TABLE persons (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  relation TEXT NOT NULL DEFAULT 'Self'
);
CREATE TABLE documents (
  id INTEGER PRIMARY KEY,
  primary_person_id INTEGER REFERENCES persons(id),
  date TEXT,
  title TEXT NOT NULL DEFAULT 'Document',
  doc_type TEXT,
  doctor TEXT,
  facility TEXT
);
CREATE TABLE conditions (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  onset_date TEXT,
  notes TEXT,
  source_document_id INTEGER REFERENCES documents(id),
  source_text_source_id INTEGER,
  verification TEXT NOT NULL DEFAULT 'ai_derived'
);
CREATE TABLE medications (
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
  source_text_source_id INTEGER,
  notes TEXT,
  verification TEXT NOT NULL DEFAULT 'unverified'
);
CREATE TABLE tests (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  name TEXT NOT NULL,
  test_date TEXT,
  result_value TEXT,
  unit TEXT,
  result_text TEXT,
  status TEXT NOT NULL DEFAULT 'completed',
  ordered_date TEXT,
  scheduled_date TEXT,
  sample_collected_date TEXT,
  completed_date TEXT,
  cancelled_date TEXT,
  order_source_document_id INTEGER REFERENCES documents(id),
  result_source_document_id INTEGER REFERENCES documents(id),
  source_document_id INTEGER REFERENCES documents(id),
  source_text_source_id INTEGER,
  verification TEXT NOT NULL DEFAULT 'ai_derived'
);
CREATE TABLE actions (
  id INTEGER PRIMARY KEY,
  person_id INTEGER REFERENCES persons(id),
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
CREATE TABLE action_sources (
  id INTEGER PRIMARY KEY,
  action_id INTEGER NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
  document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
  source_text_source_id INTEGER,
  source_quote TEXT,
  first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE visits (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id),
  visit_date TEXT NOT NULL,
  doctor TEXT,
  specialty TEXT,
  facility TEXT,
  reason TEXT,
  findings TEXT,
  plan TEXT,
  source_document_id INTEGER REFERENCES documents(id)
);
CREATE TABLE action_events (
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
CREATE TABLE record_revisions (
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
'''


def memory_db() -> sqlite3.Connection:
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript(MINIMAL_SCHEMA)
    return c
