# UI Refresh v2 — Content-aware clinical records

This follow-up UI-only patch addresses a remaining density problem discovered with long investigation results and other narrative medical fields.

## What changed

- Tests no longer force long result/interpretation text into one narrow table column.
- Test records now use a full-width record card: date/name/status/provenance in the header, result across the available width, source and actions in the footer.
- Long results inside the compact patient overview use an expandable preview so one report cannot dominate the entire dashboard.
- Medication history uses the same content-aware record pattern, preventing long reasons/schedules from producing tall narrow columns.
- Generic record-card classes were added so future narrative longitudinal record types can reuse the same layout.
- Remaining genuinely tabular views receive defensive minimum narrative-cell widths and horizontal containment rather than collapsing text into vertical strips.
- Browser cache tokens were advanced to `2.3.2-ui2` so the corrected CSS/JS is loaded after installation.

## Functional impact

None. API calls, record mutation behavior, lifecycle logic, database schema, AI logic, routes, and data are unchanged. This patch changes presentation markup and CSS only.
