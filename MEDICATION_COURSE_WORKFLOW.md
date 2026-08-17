# Medication Course Outcome Workflow

This patch replaces repetitive medication-by-medication lifecycle editing with a course-oriented workflow while preserving every canonical medication row, source link, revision and downstream reconciliation rule.

## User flow

On a person's **Medications** tab, use **Update medication course** or **Finish / update course** on a medication card.

The dialog groups likely course mates using existing record context (source document, start date and duration). Nothing is changed until the user submits the dialog.

- **Completed as planned** — select one or more medications, choose one effective date, and apply. No reason is required.
- **Stopped early / discontinued** — select the cohort once, choose one date, and optionally enter one shared reason.
- **Placed on hold** — select the cohort once and optionally enter one shared reason.

Each medication is still updated separately in the canonical database so its audit history remains complete. The bulk operation validates every selected transition before the first write, preventing partial course completion.

## Data behavior

No schema migration is required.

Normal completion:

- transitions each selected medication to `completed`;
- writes the shared `end_date` when supplied;
- does not overwrite the medication's indication/reason or notes;
- records a canonical revision for every medication;
- runs medication-to-action reconciliation for every updated medication.

Early discontinuation / hold:

- uses one shared reason instead of prompting once per medication;
- preserves existing notes and appends the lifecycle note when useful;
- keeps the original source document and all prior revisions.

## AI behavior

Natural statements such as:

- "The 10-day medicines are finished."
- "All medicines from that prescription are completed."
- "She stopped those three medicines because of intolerance."

are recognized as change intent. The change planner receives a priority medication-course snapshot containing current medication IDs, source document, start date, duration, prescriber and status. The AI is instructed to produce one coherent plan for all clearly matching medications rather than asking the user to edit them one by one.

Normal course completion does not require a reason. Early discontinuation can reuse one shared reason across the cohort. Chronic/indefinite medicines should not be included unless the user's instruction clearly includes them.

## Compatibility

The patch is compatible with the existing schema-v6 vault and requires no database migration or backfill. Existing medication IDs and history remain unchanged until a user applies a course outcome.
