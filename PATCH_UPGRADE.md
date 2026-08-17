# Upgrade to Family Health Hub 2.3.1 / schema v6

## Compatibility

This package upgrades existing Family Health Hub vaults in place. It is designed for existing schema v2, v3, v4, or v5 databases and preserves canonical IDs and medical source files.

## Before migration

1. Close Family Health Hub.
2. Use **Backup Now** if the current application still opens normally.
3. Install/overlay the 2.3.1 source.
4. On first launch, `init_db.initialize()` detects any schema older than v6 and creates `backups\pre_schema_v6_YYYYMMDD_HHMMSS_health.db` before schema changes.

## Schema v6 addition

`clinical_corrections` is an internal, user-approved interpretation-correction store. It does not replace conditions/tests/medications/actions and does not create another visible queue. It exists for statements that need to override an AI-derived interpretation when no safe canonical row exists to edit.

Existing rows are not converted or deleted merely to populate this table.

## AI correction behavior

- prior assistant claim + citations are handed into the next correction turn;
- likely canonical targets are ranked before broad document history;
- no existing row is required to correct an AI inference;
- Gemini gets one focused retry when it asks for a record ID despite sufficient clinical correction information;
- explicit negative corrections with no canonical target can become a gated `assert_correction` operation;
- after approval, research context treats active corrections as higher-priority interpretation evidence than AI-derived summaries;
- original documents remain unchanged.

## Rollback

If the migration itself fails or you need to return to the previous application/database state:

1. Close the app.
2. Restore the previous application source/binary.
3. Copy the automatically created `pre_schema_v6_..._health.db` over `%LOCALAPPDATA%\FamilyHealthHub\health.db`.
4. Keep the newer DB separately until you have confirmed the rollback.

Do not run an older application binary against a v6 database as a substitute for restoring the pre-v6 snapshot.
