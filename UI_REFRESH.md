# Family Health Hub UI System Refresh

This patch is **visual/layout only**. It does not change database schema, API behavior, clinical-state logic, AI behavior, routes, lifecycle rules, or record semantics.

## Why this patch exists

The previous UI accumulated several layout rules over time. Individually they worked, but together they created inconsistent spacing and density: equal-height grid cards with large empty areas, task controls consuming a narrow third column, wide medical tables squeezed into half-width overview cards, row actions stacking vertically, native selects with inconsistent proportions, long source/provider text escaping intended widths, and responsive rules being overridden later in the stylesheet.

The refresh moves those concerns into a small reusable layout system so current and future screens inherit safer defaults.

## Main changes

- Grid cards align to their own content height instead of stretching to the tallest sibling.
- Problem-list rows reserve space for content first and keep Edit / History / Delete in a compact action group.
- Task rows use a two-column content layout; task controls move below the task body so long task details do not collapse into a vertical strip.
- Person overview medication/test panels use the same card language as the rest of the dashboard.
- Medication and test tables now have bounded responsive wrappers. In narrow overview cards they become readable record cards instead of compressed six-column tables.
- Full-page medical tables remain table-shaped on larger screens and switch to compact record cards on small mobile screens.
- Wide audit/change-plan/API-key/verified-fact tables are contained and scroll safely rather than overflowing the viewport.
- Inputs, selects, textareas, buttons, labels and dropdown arrows share consistent heights, padding, focus treatment and maximum widths.
- Modals now keep the header fixed while only the body scrolls, preventing oversized forms from pushing controls outside the dialog.
- Document rows, source cards, visits, timeline items, provider cards, backup rows and settings components receive consistent min-width/wrapping rules.
- Search results are bounded to the workspace instead of relying on a fixed viewport width.
- The compact sidebar no longer allows brand text to spill out at intermediate desktop/tablet widths.
- Responsive AI layout rules are re-established at the end of the cascade so later desktop rules cannot accidentally override tablet/mobile behavior.
- The mobile **More** navigation item is explicitly restored; the earlier stylesheet order could hide it.
- Toasts, prompt controls, tabs, action toolbars and modal content are constrained for small displays.
- Long names, source IDs, provider models, task notes and clinical descriptions wrap without forcing neighboring columns to collapse.

## Files changed

- `static/style.css` — design-system/layout refresh and responsive containment rules.
- `static/app.js` — presentation-only class/wrapper changes for task rows, problem-list rows, visits/timeline, verified facts and medical tables. Existing API calls, event handlers and application behavior are unchanged.
- `static/index.html` — cache token only, so browsers load the new CSS/JS immediately.

## Database / migration compatibility

There is **no schema migration** in this patch and no database file is touched by installation. It is compatible with the existing schema-v6 vault and existing application state.

Normal backups are still recommended before any application update, but restoring the previous UI requires only restoring the previous static application files; no database rollback is necessary.

## Validation performed

- `112` project tests passed.
- Existing action-workflow smoke test passed.
- Python compilation passed.
- `node --check static/app.js` passed.
- Representative visual fixtures were rendered at desktop, compact-sidebar/tablet and mobile widths.
- Checked viewports had no horizontal document overflow.

## Installation

### Complete source package

Use the complete source archive and install it the same way as the current source tree. The existing vault remains separate from the program files.

### Overlay package

For an installation/source tree that already contains your latest functional changes, copy the overlay files over the matching paths. Only the three static application files and this documentation file are included in the overlay.

Because `index.html` uses a new UI asset cache token, a normal reload should fetch the new styles immediately. If an already-open browser window retains old assets, close/reopen Family Health Hub once.
