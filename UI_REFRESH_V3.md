# Family Health Hub UI Refresh V3 — Layout Contract

This release is presentation-only. It does not alter database schema, API behavior, clinical logic, AI logic, routes, or record lifecycle semantics.

## Why V3 exists

Earlier UI passes fixed individual symptoms but still allowed the same classes of layout failure to reappear in other containers. V3 defines structural layout invariants so the interface adapts to content and to the *actual width of each component*, not only to browser-width breakpoints.

## Layout invariants

1. **Independent cards flow independently.** Panels whose heights are unrelated must not share CSS-grid row height. Patient Overview now uses two independent vertical column stacks. A tall Problem List cannot reserve empty height beneath Current Attention.
2. **Narrative medical data is not forced into narrow spreadsheet columns.** Tests and medications use record cards. Genuine audit/data tables remain tables inside bounded horizontal containers.
3. **Components respond to their own width.** Problem rows, document rows, record cards, visit cards, source cards, change plans, and form cards use container queries. A component placed in a half-width panel behaves correctly even on a wide desktop viewport.
4. **Actions stay attached to their content.** Edit/History/Delete and similar controls wrap beneath content when the container is narrow instead of becoming a detached vertical action rail.
5. **Forms auto-fit.** Two- and three-field form grids automatically reduce columns based on available component width rather than waiting for a global mobile breakpoint.
6. **Summary grids are intentionally symmetrical.** Person summary cards stretch within a row and keep their metadata footer aligned. Variable-length longitudinal panels do not.
7. **Long content cannot dictate page width.** Paths, IDs, evidence text, provider metadata, source text, narrative results, and markdown tables are contained and wrap/scroll according to content type.
8. **Empty states remain compact.** An empty neighbour does not imitate the height of a data-heavy card.
9. **Intermediate widths are first-class.** Layouts collapse before they become cramped; desktop/tablet is not treated as a binary switch.
10. **Future additions have reusable primitives.** `.flow-columns` + `.flow-column`, `.record-card`, `.document-list-card`, adaptive `.form-grid`, and component-level container queries should be reused instead of inventing page-specific fixed widths.

## Major structural changes

### Patient Overview

Old pattern:

- Problem List + Current Attention in one grid row
- Medicines + Recent Tests in a second grid row
- The taller card defined each row height, causing large dead-space gaps beside shorter cards

New pattern:

- Left independent stack: Problem List → Current/uncertain medicines
- Right independent stack: Current Attention → Recent tests
- At compact widths the stacks flatten into a sensible single-column order

### Document Inbox

The import form and the explanatory/documents area now use independent columns. Documents can start directly below the shorter right-side guidance instead of being forced beneath the full height of the import form.

### Container-aware components

Named container queries cover:

- Problem List rows
- Document list rows
- Clinical record cards
- Visit cards
- Source/evidence cards
- AI change-plan cards
- Form cards

This specifically prevents the common failure where the browser is wide but a component is only 400–500 px wide inside a two-column page.

## Compatibility

- Database migration: **none**
- Backend Python changes: **none**
- API endpoint changes: **none**
- Clinical/AI behavior changes: **none**
- Existing schema-v6 vault: compatible

The browser asset cache token is advanced to `2.3.2-ui3` so stale CSS/JS from earlier UI passes is not reused.

## Regression coverage

`tests/test_ui_layout_contract.py` checks that:

- the Overview uses independent column flow;
- the old synchronized overview grids cannot reappear;
- key components retain container-query behavior;
- form grids remain available-width adaptive;
- Inbox documents stay inside the independent-column structure;
- the asset cache token is current.
