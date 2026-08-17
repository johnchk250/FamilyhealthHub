# Family Health Hub 2.3 / Schema-v5 Patch Manifest

## Core architecture

- `services/entity_registry.py` — single machine-readable canonical entity/field/lifecycle vocabulary shared by AI, extraction, retrieval, and mutation validation.
- `services/clinical_state.py` — domain-safe mutation gateway for create/update/resolve/reclassify/merge/link/void/restore plus whole-person reconciliation and legacy investigation repair.
- `services/relations.py` — generic cross-record relationship graph.
- `services/record_state.py` — current-vs-historical projection and reversible void/restore state.

## End-to-end workflow changes

- `document_pipeline.py` — semantic event extraction, correct treatment of orders vs results, domain-state persistence, and automatic post-ingestion reconciliation.
- `services/ai_change_plans.py` — gated semantic operations instead of generic raw-field database writes; registry validation; field-level stale checks; atomic plan application; same-plan local references.
- `app.py` — registry-driven research context, richer mutation context (revisions/evidence/historical representations), semantic AI prompt/repair, state-engine routing for manual/proposal writes, non-destructive generic delete behavior, automatic reconciliation hooks.
- `services/intents.py` — v4 care-intent/attention model extended to medication evidence and same-document medication suppression.
- `services/tests.py` — current-state-safe investigation matching/reconciliation.
- `services/records.py` — condition/medication concept matching excludes historical/voided representations.
- `services/documents.py` — source-document cleanup preserves rows that have later evidence, relations, shared action provenance, or historical void state.
- `static/app.js` — grouped semantic change-plan presentation including new-record local relation references.

## Schema/migration changes

- `init_db.py` — schema version 5, pre-v5 SQLite backup, additive relation/state/evidence tables and AI operation metadata, conservative existing-vault reconciliation/backfill.

## Safety behavior

- No migration bulk-deletes canonical medical history.
- Reclassification, merge, and generic removal preserve historical rows.
- Original document evidence remains unchanged when a later user/AI-approved correction changes the clinical interpretation.
- Current research/UI projections hide rows that are voided or represented by a corrected canonical record; mutation/audit context can still inspect them.
- User-entered tasks are protected from automatic legacy investigation conversion.
- Ambiguous matches stay unresolved rather than being silently guessed complete.
- Approved clinical facts trigger deterministic reconciliation without additional manual cleanup prompts.

## Regression coverage added/expanded

- `tests/test_clinical_state_v5.py` — reclassification, non-destructive state, longitudinal conditions/medications, AI semantic plans, local references, partial-approval dependency protection, legacy investigation repair.
- `tests/test_intent_workflow.py` — test/visit/document/medication pending reconciliation and same-document suppression.
- `tests/test_database_migrations.py` — blank v5 and v2/v3/v4 preservation/migration paths, backup, local-operation schema, idempotency.
- `tests/test_document_deletion_safety.py` — evidence/relation/voided-history preservation during document cleanup.
- Existing AI pipeline, AI change-plan, lifecycle, revision, backup, deduplication, upload, patient-assignment, and workflow tests remain enabled.

## Verification performed for this package

- Full pytest suite: **99 passed**.
- Python compile-all: **passed**.
- JavaScript syntax check (`node --check static/app.js`): **passed**.
- Existing action-workflow smoke test: **passed** (`status=ok`, final declined-action lifecycle retained).
