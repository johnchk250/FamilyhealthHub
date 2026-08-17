# Family Health Hub 2.3 — Unified Clinical State and AI Workflow (Schema v5)

Schema v5 is a compatibility upgrade for existing Family Health Hub vaults. It fixes the class of problems where the same clinical fact can be classified differently by document extraction, the pending-task system, AI research, manual editing, and AI-approved database modification.

The core rule is now:

> **AI interprets and proposes clinical meaning. Domain services decide how that meaning is represented and reconciled.**

The model is no longer expected to know private SQLite column conventions in order to make a safe correction.

## End-to-end flow

All supported entry paths now converge on the same state-management layer:

```text
Document / later evidence / user AI instruction / manual correction
                           |
                    semantic meaning
                           |
                  Entity Registry
                           |
                Clinical State Engine
                           |
      canonical record + evidence + relations
                           |
            deterministic reconciliation
                 /                    \
       clinical history          current attention
```

This covers document extraction, proposal acceptance, canonical writes, future corrections, investigation lifecycle, medication-course updates, action/pending resolution, later-result matching, AI retrieval, and gated AI mutation.

## One canonical entity vocabulary

`services/entity_registry.py` is the shared machine-readable definition for conditions, medications, tests, visits, timeline events, and actions. It owns:

- table/ref identity;
- canonical field names and safe aliases such as `test_name -> name`;
- fields exposed to research and mutation context;
- editable vs system-owned fields;
- lifecycle models;
- semantic-event-to-entity mapping.

This replaces the old pattern where extraction, prompts, mutation validation, research retrieval, and manual editors could each drift into a different field vocabulary.

## Semantic extraction before storage classification

Document extraction can now retain semantic events such as:

- `investigation_order`, `investigation_result`, `investigation_update`;
- `medication_start`, `medication_change`, `medication_stop`;
- `diagnosis_assertion`, `diagnosis_resolution`;
- `followup_instruction`;
- visits, procedures/timeline events, general advice, and conditional advice.

The semantic event is interpreted before canonical persistence. Explicit investigations therefore go into the test lifecycle rather than becoming generic actions. A genuine follow-up after a test remains a separate care intent.

Verified investigation orders are not rejected merely because no result exists yet. General or conditional advice does not automatically become a durable permanent task.

## Domain-safe Clinical State Engine

`services/clinical_state.py` is the mutation gateway. New/changed record state should go through this layer rather than generic `UPDATE table SET ...` behavior.

It provides domain operations for:

- create/update/resolve;
- reclassification when the clinical fact is right but the record type is wrong;
- non-destructive merge;
- relationship creation/removal;
- void/restore of erroneous canonical rows;
- change-level evidence;
- whole-person reconciliation.

Proposal acceptance, “Add fact from this document”, manual canonical editing, gated AI plans, and document auto-promotion are routed through the same domain behavior where applicable.

### Tests / investigations

Test lifecycle transitions use the existing investigation service. Later completed/cancelled evidence can satisfy a strong objective test intent. A result does not automatically satisfy a separate “review with doctor after result” follow-up.

### Medications

A medication is treated as a longitudinal course. Later stop/change evidence updates the current course rather than blindly creating a new canonical row. Strong medication-specific pending intents such as “Stop Metformin” or “Change Metformin dose” can be satisfied by the matching later course event.

### Conditions

Later condition assertions/resolutions reconcile into the same condition concept when appropriate. Revision history records the state change instead of requiring another competing canonical condition row.

### Visits and documents

A later matching visit can satisfy a specific follow-up intent. A later matching uploaded report/document can satisfy a document intent. These same rules are replayed during migration/backfill.

## Care intent and Current attention

The v4 action/attention model remains the foundation, but v5 makes it downstream of canonical clinical state.

- An explicit ordered test is primarily represented by the test lifecycle, not a duplicate “do this test” task.
- A medication fact in a document can suppress a redundant medication action from the same document.
- Repeated document recommendations converge into one care intent while retaining all source evidence.
- Low-signal/stale/conditional extracted recommendations may remain historically unresolved while leaving Current attention.
- User-entered tasks, scheduled items, due dates, recurrence, and important explicit follow-up remain protected.
- Later tests, medications, visits, or documents can satisfy compatible high-confidence intents automatically.
- Every automatic action resolution remains auditable through `action_events` and evidence pointers.

The goal is that more evidence makes the active queue converge rather than grow forever.

## Gated AI changes are semantic operations

The AI change planner supports semantic operations instead of raw database editing:

- `create`
- `update`
- `resolve`
- `reclassify`
- `merge`
- `link`
- `unlink`
- `void`
- `restore`

A model can use ordinary clinical intent such as “this GeneXpert was never done; AFB was done instead and was negative; the doctor dropped GeneXpert” and propose one coherent change set. The server validates and compiles the plan through domain services.

The user approves the clinical assertions once. Deterministic consequences—attention refresh, relation updates, pending reconciliation, and retrieval projection refresh—do not generate additional approval cards.

### Same-plan local references

One plan may create/reclassify records and relate those newly generated records in the same atomic approval. `operation_key`, `entity_operation_key`, and `target_operation_key` resolve new IDs only after earlier operations succeed. This allows one plan to reclassify a legacy investigation action, create an alternative performed test, and link the two without requiring a second manual round trip.

Partial approval cannot apply a dependent relation while skipping the operation that creates its endpoint.

## Correcting wrong record types without deleting history

A `reclassify` operation does not rewrite the old row into another table and does not delete it. Instead:

1. the correct canonical representation is created or matched;
2. the older representation is linked with `record_relations(relation_type='represented_by')`;
3. the old row remains available for audit/mutation history;
4. current-state projections exclude the old competing representation;
5. source documents, revisions, and action history remain preserved.

This is the intended repair path for legacy investigation-as-action records.

## Non-destructive merge and remove

Schema v5 distinguishes “not part of current clinical state” from physical deletion.

- **Merge** keeps the absorbed canonical row as historical evidence and links it to the survivor with `represented_by`.
- **Void** marks an erroneous row in `record_states`; current views exclude it while history and provenance remain.
- **Restore** removes the void state and returns the row to current projections.
- The generic manual canonical delete route uses safe void semantics.

Physical deletion remains limited to narrowly scoped source-document extraction reset/cleanup when the row is provably exclusive to that document and has no later evidence, relation graph, shared action source, or historical state.

## Relationships and evidence

`record_relations` provides a generic cross-record graph for relationships including:

- `represented_by`
- `same_clinical_intent`
- `satisfies`
- `result_of`
- `followup_of`
- `alternative_to`
- `replaces`
- `related_to`

`record_evidence` can preserve change-level evidence separately from the original document. This matters when a document proves that an investigation was ordered but a later user-approved correction proves that it was ultimately cancelled.

## Research context vs mutation context

Current clinical research excludes voided/absorbed historical rows and includes important lifecycle outcomes such as action `outcome_reason` and completion evidence.

Mutation planning gets additional audit context:

- recent revisions;
- change-level evidence;
- voided records;
- older representations hidden by `represented_by`;
- relation information and normal current clinical state.

This prevents the AI from creating a competing record simply because the old representation is hidden from the normal patient view.

## Migration from existing vaults

Initialization targets schema version 5 and is additive. Before modifying any existing pre-v5 database, Family Health Hub creates:

```text
backups/pre_schema_v5_YYYYMMDD_HHMMSS_health.db
```

Migration preserves existing canonical rows, IDs, original documents, proposals, revisions, action events, and user-entered tasks. It adds the v5 relation/state/evidence structures and semantic metadata.

The migration then conservatively:

- backfills action intent/attention metadata;
- reconciles existing completed/cancelled tests with pending objective intents;
- replays visit/document/medication evidence reconciliation;
- materializes strong legacy document-derived investigation actions into the canonical test lifecycle;
- preserves the legacy action and links it to the test via `represented_by`;
- moves the redundant legacy action out of Current attention without deleting it.

The legacy-investigation repair deliberately excludes ordinary user-entered tasks and requires strong test-like classification.

Migration/backfill phases are designed to be idempotent. Failures in a reconciliation backfill are reported as safe skips rather than triggering bulk destructive cleanup.

## GeneXpert-style correction example

A single approved AI plan can represent this sequence:

1. Reclassify the existing legacy GeneXpert action as a canonical GeneXpert investigation.
2. Resolve GeneXpert as cancelled/not performed, preserving the supplied reason.
3. Create AFB microscopy as a separate completed negative investigation when that fact is user-confirmed or source-supported.
4. Link AFB to GeneXpert as an alternative/related investigation where appropriate.
5. Keep the legacy Action row in history as represented by the canonical test.
6. Reconcile pending state automatically.
7. Make the corrected result immediately available to subsequent AI research.

The user does not need to know the old table or field names.

## Approval and automation boundary

Clinical facts/assertions introduced by AI remain gated. After approval, deterministic consequences are automatic. High-confidence reconciliation is conservative; ambiguous clinical interpretation should result in clarification rather than silent invention.

This provides a practical rule:

> **Approve facts once; let the application maintain their consequences.**

## Rollback

If an upgrade must be rolled back:

1. Close Family Health Hub.
2. Preserve a copy of the current vault.
3. Restore the older application version.
4. Replace `health.db` with the generated `pre_schema_v5_..._health.db` backup.
5. Launch the older application and verify the vault before continuing.

Do not run an older application against a partially migrated v5 database without restoring the matching pre-v5 backup.
