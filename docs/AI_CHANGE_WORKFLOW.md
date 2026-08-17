# Conversational AI change workflow — schema v6

Family Health Hub separates AI interpretation from database mutation. The user can describe a correction in ordinary language; the AI identifies the clinical meaning and proposes one gated semantic change set. The application, not the model, owns canonical field names, lifecycle transitions, provenance, relationships, and downstream reconciliation.

## User flow

1. In **Ask Health Hub**, select the people whose records may be involved.
2. Describe what actually happened, for example: “The GeneXpert was not performed. AFB microscopy was done instead and was negative, and the doctor dropped GeneXpert. Fix the records.”
3. Correction language routes to mutation planning. The planner receives current clinical records plus relevant revisions, change-level evidence, relationships, and historical/voided representations.
4. The model returns either one concise clarification, a no-change result, or a semantic plan.
5. The interface shows a grouped clinical change preview. The user approves/rejects the assertions; technical row mechanics remain secondary.
6. Acceptance revalidates relevant current fields and applies selected coherent operations atomically.
7. The Clinical State Engine runs deterministic reconciliation immediately after the write, so pending/current-attention and subsequent AI retrieval see the corrected state.

## Supported semantic operations

- `create` — add a source-supported or explicitly user-confirmed fact.
- `update` — correct attributes on the same canonical concept.
- `resolve` — perform a lifecycle outcome with the appropriate domain side effects.
- `schedule` — create or reschedule an action/follow-up. Relative timing such as
  `after 2 months` is compiled to a concrete `due_date` by the application.
- `reclassify` — repair “correct clinical fact, wrong record type” without deleting the original row.
- `merge` — consolidate duplicate canonical concepts non-destructively.
- `link` / `unlink` — maintain explicit cross-record relationships.
- `void` — remove an erroneous record from current clinical projections while preserving it for audit/history.
- `restore` — return a voided record to current state.

The model does not supply SQL. Safe aliases such as `test_name -> name` are normalized from the central Entity Registry; unknown/unsafe fields remain rejected.

Existing records may be addressed by their displayed canonical reference (`TEST-20`,
`MED-8`, `ACTION-31`, and similar) as well as a numeric ID. The compiler resolves
and scope-checks those references server-side. An omitted ID is inferred only from
one unambiguous cited canonical reference; ambiguous targets are never guessed.

`update` is the factual-correction command. It may deliberately correct an
inaccurate lifecycle status even when the normal state machine would reject that
edge; this is recorded as a high-risk revision and the old state remains in audit
history. `resolve` remains strict and is reserved for a new clinical outcome.
Voided or represented historical rows must go through `restore` before an update.

Scheduling is intentionally a first-class command rather than a raw action
status edit. If a previous action is terminal, the domain gateway records an
explicit reopen followed by the new scheduled state. This avoids leaking an
illegal lifecycle transition when a completed or cancelled follow-up is planned
again. If a request explicitly asks for a scheduled follow-up and the model
omits that consequence, the change compiler adds a reviewable schedule
operation to the same coherent plan for a single selected person.

## Domain safety

AI-approved operations are compiled through `services/clinical_state.py` rather than a generic SQL update path. This ensures the same meaning is used by AI modifications, proposal acceptance, document-derived writes, and manual canonical editing.

Examples:

- Test completion/cancellation uses investigation lifecycle semantics and triggers pending-test reconciliation.
- Action resolution stores outcome/evidence/timestamps/events rather than only changing a status string.
- Medication stop/change updates a longitudinal medication course and can satisfy compatible medication intents.
- Visit creation can satisfy a matching follow-up intent.
- Reclassification creates/matches the corrected representation and links the older row with `represented_by`.

## Same-plan local references

New IDs do not exist when a plan is proposed. Operations that produce a new/matched record may define an `operation_key`; later relation operations can refer to it using `entity_operation_key` or `target_operation_key`.

This lets one approval:

1. reclassify a legacy GeneXpert action into a canonical test;
2. create an AFB microscopy result;
3. link AFB as an alternative/related investigation to the corrected GeneXpert test.

A dependent relation cannot be approved while its producing operation is skipped.

## Current vs historical state

Normal patient views and research context exclude canonical rows that are explicitly voided or are older representations linked by `represented_by`. The physical rows remain in the database.

Mutation planning intentionally receives those historical rows in addition to revisions/evidence so the AI can repair or restore them instead of creating another competing record.

## Evidence and provenance

Original source documents are never rewritten to make them agree with a later correction. `record_evidence` can attach later user/AI-approved assertions to the affected canonical record separately from the document that originally established another part of the lifecycle.

For example, a prescription can remain evidence that GeneXpert was ordered while a later approved user statement is evidence that it was ultimately not performed.

## Stale-plan protection

Update/resolve operations use relevant-field preconditions instead of invalidating a plan for every unrelated background metadata change. High-risk structural operations such as reclassification/merge remain strict. If a relevant current value changes, the plan becomes stale and applies nothing. If a domain precondition fails during the transaction, the transaction is rolled back and the proposal is marked stale with a user-safe retry message instead of leaking a raw lifecycle/database exception.

## Approval boundary

The user approves new/changed clinical assertions. Deterministic consequences of those approved facts—attention refresh, lifecycle-derived timestamps, relation projection, high-confidence pending reconciliation, and current-state refresh—do not require separate approval dialogs.

Ambiguous clinical assertions should result in clarification rather than silent invention.

## Persistence

- `ai_change_plans` stores request/plan status and warnings.
- `ai_change_operations` stores semantic operations, snapshots/preconditions, relation targets, local-operation keys, and application status.
- `record_revisions` stores canonical before/after history.
- `record_relations` stores cross-record representation/clinical relationships.
- `record_states` stores reversible void state.
- `record_evidence` stores change-level evidence.

Plan generation itself does not mutate canonical health records.
