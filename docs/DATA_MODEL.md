# Data model and persistence

## 1. Database ownership

The live database is `DATA_HOME/health.db`. The schema and migration logic are defined in [`init_db.py`](../init_db.py), not in a separate migration directory. The current schema version stored in `app_meta` is `7`.

Connections should be created through [`core/db.py`](../core/db.py) where possible. That helper enables row access by column name, foreign keys, and WAL mode, and closes partially configured connections if setup fails. Direct SQLite owners must use `try/finally` or `contextlib.closing`; SQLite's connection context alone does not close the handle.

## 2. Entity relationship overview

```mermaid
erDiagram
  PERSONS ||--o{ DOCUMENT_PEOPLE : linked_to
  DOCUMENTS ||--o{ DOCUMENT_PEOPLE : includes
  DOCUMENTS ||--o{ DOCUMENT_TEXT_SOURCES : has
  DOCUMENTS ||--o{ EXTRACTION_PROPOSALS : produces
  PERSONS ||--o{ CONDITIONS : owns
  PERSONS ||--o{ MEDICATIONS : owns
  PERSONS ||--o{ TESTS : owns
  PERSONS ||--o{ VISITS : owns
  PERSONS ||--o{ TIMELINE : owns
  PERSONS ||--o{ ACTIONS : owns
  EXTRACTION_PROPOSALS }o--o| CONDITIONS : promotes_to
  EXTRACTION_PROPOSALS }o--o| MEDICATIONS : promotes_to
  EXTRACTION_PROPOSALS }o--o| TESTS : promotes_to
  EXTRACTION_PROPOSALS }o--o| VISITS : promotes_to
  EXTRACTION_PROPOSALS }o--o| TIMELINE : promotes_to
  EXTRACTION_PROPOSALS }o--o| ACTIONS : promotes_to
  AI_SESSIONS ||--o{ AI_MESSAGES : contains
```

The proposal-to-canonical relationships are polymorphic: `extraction_proposals.canonical_entity_type` and `canonical_entity_id` identify the target table and row. SQLite cannot enforce those polymorphic references directly, so application code must validate them.

## 3. Core tables

### `persons`

One row per household member. Important fields:

- `name` and `relation`;
- `is_patient`;
- optional `sex`, `date_of_birth`, `approx_age`, `overview`, `notes`;
- `created_at`.

`name` is globally unique.

### `family_relationships`

Stores explicit relationships between two people. The unique key is `(person_a_id, person_b_id, relationship_type)`. Deleting a person cascades to their relationship rows.

### `documents`

Stores original-file metadata:

- `primary_person_id`;
- `date`, `title`, `doc_type`;
- `rel_path`, `mime_type`, `sha256`;
- `doctor`, `facility`, `notes`;
- `processing_status`;
- `verification` and `created_at`.

`rel_path` is relative to `medical_files/` for current data. Older v1-style paths beginning with `medical_files/` are normalized at read time.

### `document_people`

Many-to-many document/person links with a `role`, normally `patient`. The primary person is also represented by `documents.primary_person_id` for efficient common queries.

### `document_text_sources`

Stores every text representation attached to a document:

- `kind` and `origin`;
- optional provider/model;
- `content`;
- `verification`;
- `is_preferred`;
- optional page map and notes.

Deleting a document cascades to its text sources. Canonical records reference a text source through nullable `source_text_source_id` columns.

### `document_text_fts`

An FTS5 virtual table containing `content`, with document and text-source IDs stored as unindexed values. Insert, update, and delete triggers on `document_text_sources` keep the index synchronized. `init_db.rebuild_fts()` repairs an empty index from existing text sources.

## 4. Canonical health tables

### `conditions`

`person_id`, `name`, `status`, optional onset date and notes, source document/text references, and verification.

### `medications`

`person_id`, `name`, `strength`, `schedule`, `duration`, lifecycle status, start/end dates, reason, prescriber, notes, source references, and verification.

### `tests`

Stores both investigation orders and results. In addition to name, result, unit, text, and status, it contains lifecycle dates:

- `ordered_date`;
- `scheduled_date`;
- `sample_collected_date`;
- `completed_date`;
- `cancelled_date`.

It also retains:

- `order_source_document_id`;
- `result_source_document_id`;
- legacy/general `source_document_id`;
- `source_text_source_id` and verification.

Investigation reconciliation is implemented in [`services/tests.py`](../services/tests.py): it requires the same patient, compatible chronology, an open existing investigation state, and a conservative normalized concept match. Exact/alias matches are preferred; only very strong specific-to-compound matches can reconcile automatically.

### `visits`

Stores person, episode, date, doctor, specialty, facility, reason, findings, plan, source references, and verification.

### `timeline`

Stores a dated event type, title, summary, person, optional episode, source references, verification, and creation time.

### `episodes`

Reserved grouping entity for a person’s related period of care. The current UI and extraction paths use it lightly; do not assume all records have an episode.

### `actions`

Stores follow-up coordination items. The v4 attention model remains active in schema v5 and has two deliberately separate layers:

- lifecycle `status` (`open`, `scheduled`, `done`, etc.);
- `attention_state` (`active` or `background`) describing whether an unresolved item belongs in the current-attention UI.

The original wording remains in `title`. `intent_kind`, `intent_key`, and `intent_confidence` provide a normalized internal care-intent identity for reconciliation. `last_reaffirmed_at` tracks repeated source evidence. `satisfied_by_type`, `satisfied_by_id`, and `match_confidence` make objective automatic satisfaction auditable. `auto_managed` identifies document-derived workflow items.

Other fields include priority, type, reason, due date/time, recurrence, provenance, responsible person, notes, source document, completion evidence, outcome reason, resolution timestamp, linked test, and optional replacement action.

### `action_sources`

Many-to-one provenance for care intents. Repeated documents can support one live action without creating duplicate current tasks. Source rows keep document/text-source references plus first/last seen timestamps. Removing one source document must not delete an action that is still supported by another source.

### `action_events`

Append-only transition history for actions. It records from/to status, event type, occurrence time, reasons, evidence, previous/new due dates, and optional JSON details.

### `record_relations`

Polymorphic cross-record graph used to preserve representation and clinical relationships without destructive conversion. Supported relationship vocabulary includes `represented_by`, `same_clinical_intent`, `satisfies`, `result_of`, `followup_of`, `alternative_to`, `replaces`, and `related_to`. Current-state queries treat a source row with a `represented_by` edge as historical rather than competing canonical truth.

### `record_states`

Stores reversible non-destructive record state. Schema v5 currently uses `voided` to remove a confirmed erroneous canonical row from current projections while retaining the physical row, source links, and revision history.

### `record_evidence`

Stores change-level provenance for later user/AI-approved assertions independently of the original document source. This allows one source to prove an order while a later approved correction separately proves cancellation/outcome.

## 5. Extraction and audit tables

### `extraction_proposals`

The review boundary between extracted/user-corrected facts and canonical records. Important fields:

- document and person references;
- `fact_type`, `semantic_type`, and `payload_json`;
- text-source and source-quote evidence, including the exact quote's page and character start/end offsets;
- confidence and reliability state/score;
- status and origin;
- AI run reference;
- canonical entity type/ID;
- original payload/person for correction history;
- edit note/time and resolution JSON/time;
- decision timestamps.

The payload is intentionally JSON because different fact types have different fields. Canonical persistence must still validate required fields before inserting a domain row.

`source_text_source_id` points to the immutable text representation used for extraction. `source_quote` is stored only as the exact contiguous slice of that source; token matches, paraphrases, ambiguous repeated quotes, and quotes with changed punctuation remain reviewable rather than becoming verified evidence.

### `record_revisions`

Append-only before/after snapshots for canonical edits, status changes, accepted facts, and deletions. `entity_type`/`entity_id` are polymorphic. The row also records person, source document, change reason, actor, and timestamp.

## 6. AI and generated-output tables

### `ai_providers`

Stores named text provider configurations, backend type, endpoint, model/reasoning references, an optional reference to a saved API key, context size, auto-start flag, activation flag, description, and timestamps. Vision requests inherit the active text configuration.

### `ai_api_keys`

Stores user-named API credentials. Providers reference a key by ID so several Gemini/API credentials can be saved and switched without duplicating or exposing the secret in the UI.

### `ai_settings`

The single-row active settings table (`id=1`). It mirrors the active provider and stores enabled/profile flags, text/vision backend and endpoint settings, model references, API keys, context tokens, auto-start, and update time.

### `ai_runs`

Audit record for document transcription, analysis, extraction, and research calls. It stores run type, people/documents JSON, model, prompt summary, character counts, status, timestamps, and error text.

### `extraction_jobs`

Schema-v7 durable snapshot for background extraction and unified-analysis jobs. It stores the linked AI run/document, job kind, model, status/phase/message, progress counters, serialized result/error, and timestamps. Runtime-only thread and cancellation objects are never persisted. Startup changes orphaned `queued`/`running` rows to `interrupted` without replaying the model call.

### `ai_sessions` and `ai_messages`

Persist research conversations. A session stores a title and selected person IDs. Messages store role, content, source-reference JSON, metadata JSON, and creation time. The application retains the most recent sessions according to its pruning policy.

### `generated_artifacts`

Stores saved AI outputs with title, type, content, MIME type, selected person IDs, source references, and creation time.

## 7. Gated AI mutation tables

### `ai_change_plans` and `ai_change_operations`

A plan is inert until explicitly accepted. Operations store semantic operation type, canonical entity references, before/after/precondition data, risk/warnings, and optional relation targets. `operation_key`, `entity_operation_key`, and `target_operation_key` allow later operations in the same atomic plan to reference IDs produced by earlier create/reclassify/merge operations.

Accepted operations create normal record revisions/evidence and are applied through the Clinical State Engine; the model never supplies SQL.

## 8. `app_meta`

Key/value metadata used for:

- `schema_version`;
- desktop window geometry;
- mirror folder path, auto-sync flag, and last-sync timestamp.

Do not store large data blobs here. Add a dedicated table or filesystem artifact instead.

## 9. Lifecycle vocabulary

The authoritative state definitions are in [`lifecycle.py`](../lifecycle.py):

| Domain | States |
|---|---|
| Action | `open`, `needs_confirmation`, `scheduled`, `deferred`, `done`, `cancelled`, `declined`, `superseded` |
| Medication | `active`, `needs_confirmation`, `completed`, `discontinued`, `historical_order`, `on_hold` |
| Test | `ordered`, `scheduled`, `sample_collected`, `completed`, `cancelled` |
| Condition | `active`, `chronic`, `resolved`, `recurrence`, `ruled_out` |

Legacy aliases are normalized at read/write boundaries but are intentionally not bulk-rewritten during migration.

## 10. Foreign keys and deletion behavior

Foreign keys are enabled by the shared connection helper and schema initialization. Important cascades:

- deleting a person cascades family relationships and document-person links;
- deleting a document cascades document-person links, text sources, and proposals;
- deleting an action cascades action events.

Canonical source references are nullable rather than cascading because deleting a source document must not destroy shared canonical evidence. `services.documents.canonical_exclusively_sourced_by_document()` checks accepted references, action sources, later evidence, relation endpoints, and historical void state before document-reset cleanup can physically remove an exclusive derived row. Normal canonical “delete” uses reversible void semantics instead of physical deletion.

## 11. Schema initialization and migration

`init_db.initialize()` performs these steps:

1. create vault directories;
2. copy legacy v1 data when configured;
3. detect the existing schema version;
4. create a one-time `pre_schema_v7_*_health.db` backup when upgrading an older vault;
5. create legacy-compatible bootstrap tables;
6. add missing columns/tables through additive migration helpers;
7. execute the complete base schema and indexes;
8. populate legacy lifecycle dates and v4 care-intent metadata where safe;
9. replay test/visit/document/medication evidence reconciliation;
10. conservatively repair strong legacy document-derived investigation-as-action representations without deleting the old rows;
11. rebuild missing FTS rows and seed default AI providers;
12. create/upgrade durable extraction-job storage and reconcile interrupted work;
13. write `schema_version=7`.

Migrations preserve existing IDs and rows. Do not remove or rename legacy columns without a new migration and rollback plan.

## 12. Data migration checklist

Before modifying schema:

- increment and document the schema version;
- add a fixture representing the previous version;
- create/verify a pre-upgrade backup path;
- preserve legacy IDs and source references;
- make initialization idempotent;
- test a second initialization run;
- test rollback using the generated database backup;
- update `services.backup.TRACKED_TABLES` and this document if tables change.
