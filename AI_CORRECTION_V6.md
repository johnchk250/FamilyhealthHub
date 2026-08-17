# Family Health Hub 2.3.1 — AI correction orchestration (schema v6)

## Why this patch exists

Schema v5 made canonical writes domain-safe, but one structural failure remained: the change planner still had to rediscover the writable row from a long research context. When the previous AI answer contained a *derived interpretation* rather than a canonical record, a clear correction could end in “which specific record should I update?” even though the user had already explained the truth.

Schema v6 separates **correction targeting** from broad research retrieval and adds a durable, non-destructive way to correct AI-derived interpretations that have no canonical row.

## New correction flow

1. User gives a normal-language correction.
2. The server extracts quoted claims / clinical anchor terms and retrieves the most recent assistant claim plus its cited sources.
3. Canonical rows are ranked across conditions, medications, tests, visits, timeline events and actions.
4. This target block is placed **first** in the mutation prompt; broad history follows only as supporting evidence.
5. Gemini proposes domain operations (`update`, `resolve`, `reclassify`, `void`, etc.).
6. If Gemini asks for a database record even though the server already resolved the claim and the user supplied the clinical truth, the server performs one focused adjudication pass.
7. If an explicit negative correction concerns an AI-derived claim with no writable canonical row, the gated plan can use `assert_correction`.
8. Only after approval is the correction written.
9. Future research context receives active user corrections before AI-derived summaries, preventing the disproven inference from being repeated.

## `clinical_corrections`

This is an internal evidence overlay, not another task list or visible medical category. It stores:

- patient;
- clinical concept;
- original AI/derived claim when known;
- corrected assertion;
- polarity (`corrected`, `denied`, `qualified`, `replaced`);
- optional related canonical entity;
- source references / prior assistant message;
- approved change-plan ID;
- active/superseded state.

Original source documents are never rewritten. A newer correction to the same concept supersedes the earlier correction without deleting it.

## Example: hypertension

If an AI summary says `history of reported hypertension`, but the user clarifies that hypertension was investigated and never confirmed, the planner no longer requires an existing `COND-*` row. It can either:

- update/resolve an existing matching condition when one exists and the transition is clinically appropriate; or
- preserve an approved correction assertion such as `No confirmed history of hypertension; prior wording was an investigated/reported possibility`, with the original documents unchanged.

## Migration

- Schema version becomes **6**.
- Existing v2-v5 data is preserved.
- Before migrating any database older than v6, the initializer creates:
  `backups/pre_schema_v6_YYYYMMDD_HHMMSS_health.db`
- `clinical_corrections` is added; no existing canonical table is destructively rewritten.
- Re-running initialization is idempotent and does not create another migration backup once the vault is already v6.

## Gemini/cloud behavior

The patch assumes a capable cloud planner (including Gemini Flash-class models) and therefore does **not** blame failures on small-model limitations. Cloud mutation retrieval is expanded to 70,000 characters, but the primary reliability improvement is target ordering, not raw context size.

Gemini still never writes SQL. It proposes semantic operations, the server validates them, the user approves them, and the clinical-state engine applies them atomically.
