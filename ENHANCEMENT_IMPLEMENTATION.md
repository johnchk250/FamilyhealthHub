# Enhancement Plan Implementation Notes

Maintainer documentation for the complete system is indexed at [docs/README.md](docs/README.md).

## Phase 1 — Canonical domain state machines: implemented

`lifecycle.py` is now the dependency-free source of truth for action, medication, test, and condition states plus legal transitions and conservative legacy aliases. The backend exposes lifecycle metadata to the UI, and write paths validate/canonicalize statuses.

## Phase 2 — Serious automated tests: implemented

A built-in `unittest` suite covers:

- legal/illegal lifecycle transitions;
- multi-person patient assignment safety, including Unicode names;
- exact-match deduplication and cross-patient separation;
- medication/test revision audit records and action events;
- blank schema initialization plus v2/v3 → v4 migration preservation;
- migration idempotency and one-time pre-upgrade backup creation;
- prescription order → later lab result reconciliation.

The existing end-to-end action workflow smoke test is retained and still passes.

## Phase 3 — Full test/investigation lifecycle: implemented

The test domain now supports `ordered`, `scheduled`, `sample_collected`, `completed`, and `cancelled`, with lifecycle dates and separate order/result document provenance. Structured extraction can create ordered investigations from prescriptions. A later completed result can reconcile into the existing open test for the same patient and normalized exact test name.

## Phase 4 — Incremental modularization: started deliberately, not a risky rewrite

New modules were introduced for database connection helpers, lifecycle/services, document safety, and pipeline normalization/ingest/text/prompt stages. New enhancement logic is routed through these modules. The large legacy router/pipeline have **not** been wholesale rewritten in this patch because that would increase migration/regression risk. Further extraction can continue behind the existing HTTP contract.

## Phase 5 — Workflow validation: automated harness implemented; real household dogfooding remains manual

The repository now has deterministic workflow tests using temporary databases. They validate critical upgrade behavior without exposing or mutating real user health data. Actual messy prescriptions, multi-patient invoices, and clinician handoff documents should still be dogfooded manually on copied/non-production data before relying on a new extraction model or prompt in routine care.

## Additional safety changes made during implementation

- Pre-schema-v4 SQLite backup before migration.
- Existing IDs/rows preserved; migration is additive.
- No bulk rewrite of legacy medication/condition statuses.
- New blank databases default newly inserted tests to `ordered`.
- The patient resolver avoids ambiguous multi-patient fallback, but the structured-extraction persistence path still has a primary-person fallback; manual verification remains required until that inconsistency is removed.
- Canonical deduplication is patient-scoped and conservative.
- Deleting/clearing a source document does not delete a canonical record still referenced by another accepted source.
- Generic canonical edit excludes immutable attribution/provenance fields.
- Pre-upgrade database backups are visible in Settings along with normal ZIP backups.
- No new third-party runtime dependency was added.


## Phase 6 — Care-intent / attention convergence: implemented in 2.2

The extracted-action workflow now separates durable medical evidence from current attention. Schema v4 adds normalized care-intent metadata, multi-document `action_sources`, auditable evidence satisfaction, and a non-destructive background attention state. Repeated recommendations merge instead of multiplying, ordered-test task duplicates are suppressed, strong later tests/visits/documents can satisfy the matching intent, and ambiguous or generic recommendations no longer require manual clearing simply to keep the interface usable. Existing action rows are preserved; duplicate migration uses `superseded` plus audit events rather than deletion.
