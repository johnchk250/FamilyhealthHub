# Action / Care-Intent Workflow v4

## Design rule

**Medical evidence is durable; current attention is temporary.** Extraction records what a document says. It does not automatically grant every sentence permanent to-do status.

## State layers

1. **Evidence** — original documents, structured tests/visits/medications/conditions, extraction proposals, provenance.
2. **Care intent** — one normalized longitudinal coordination intent, possibly supported by several documents.
3. **Attention** — whether that still-unresolved intent belongs on the user's current screen today.

`status` and `attention_state` intentionally mean different things. An extracted recommendation can remain truthfully `open` in history while `attention_state='background'` means it is not a current obligation.

## Conservative automatic resolution thresholds

Automatic resolution is intentionally stricter than candidate/link ranking. It requires same patient, chronology compatible with the recommendation, a supported evidence type, and a high concept score. Recurring actions are never auto-completed.

A test result can satisfy `Repeat TSH`; it does **not** satisfy `Review with doctor after TSH`. The latter needs later visit evidence.

## Duplicate policy

Repeated source wording attaches provenance to one care intent when patient, normalized intent, and care-cycle timing strongly agree. The default same-cycle window is 120 days when usable dates exist. Separate user-created tasks are never merged automatically.

## Attention policy

Always current:

- user-created active tasks;
- high priority;
- explicit due date;
- recurrence;
- scheduled state;
- recent concrete follow-up/document/medication intents.

Quiet background candidates:

- conditional advice (`if symptoms persist`, etc.) without a concrete current obligation;
- generic document-derived advice/tasks without a due date or objective completion target;
- old undated extracted concrete intents that have not been reaffirmed.

Backgrounding never implies clinical completion.

## Extending matchers safely

New auto-satisfaction evidence types should use the same pattern as tests/visits/documents:

- require objective canonical evidence;
- enforce chronology;
- use a strict auto-close threshold separate from suggestion ranking;
- preserve source/provenance;
- emit an action audit event;
- never delete historical rows to make the UI cleaner.
