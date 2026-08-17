# Medication Course Picker Rendering Fix

This patch fixes the medication-course selector appearing as an empty stack of horizontal lines.

## What changed

- The picker refreshes `/api/person/<id>` immediately before building its candidate list instead of relying only on the in-memory patient snapshot.
- Native checkbox rows were replaced with visible toggle-card buttons. This makes medication labels resilient to generic form/input CSS and future UI changes.
- Each candidate always displays a fallback name (`MED-<id>`) if a record has no display name.
- Course groups keep Select group / Clear group controls.
- For large medication lists, a filter field is shown automatically.
- The dialog now has one intentional scrolling region for the medication list; outcome/date/apply controls remain visible at the bottom.
- If no eligible medication exists after the fresh reload, the dialog displays an explicit empty state instead of a blank selector.
- Static cache token advanced to `2.3.2-medcourse2`.

## Compatibility

UI/client fix only. No schema change, migration, data rewrite, or medication lifecycle API change.

## Verification

- Full test suite: 123 passed.
- JavaScript syntax check passed.
- Python compile check passed.
- Existing action workflow smoke test passed.
- Browser rendering fixture confirmed visible medication names and selection controls.
