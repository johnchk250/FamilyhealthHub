# Medication Course Picker Fix v2

This follow-up removes the fragile picker layout that could render medication candidates as blank horizontal separator lines.

## What changed

- Medication candidates are now semantic checkbox rows (`label + checkbox + text`) instead of button-based pseudo-checkboxes.
- Checkbox dimensions are explicitly scoped so the application's global `input { width: 100% }` rule can never stretch them across the row.
- The modal no longer uses a fixed-height form plus an independently scrolling medication list. The modal itself is the single scroll container.
- The picker still refreshes the patient record from `/api/person/<id>` before rendering eligible medications.
- A small critical picker style block is injected by the JavaScript at runtime. This duplicates only the essential picker geometry and protects the mutation UI from stale or partially cached CSS after upgrades.
- Search, course grouping, group selection, individual selection, outcome/date/reason, and the existing bulk lifecycle endpoint are unchanged functionally.
- Static cache token advanced to `2.3.2-medcourse3`.

## Data / backend impact

None. No database migration, schema change, or medication lifecycle API change is included in this patch.
