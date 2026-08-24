# Tool and script reference

The repository contains user-facing Windows wrappers, release scripts, and maintenance utilities. Scripts that touch a vault should be run only after reading their source and creating a backup.

## 1. Windows entry scripts

| Script | Purpose | Data impact |
|---|---|---|
| `INSTALL.cmd` / `Install-FamilyHealthHub.ps1` | Install/update the per-user application and initialize the vault | Copies application code; may migrate schema; does not intentionally delete the separate vault |
| `IMPORT_FROM_V1.cmd` / `Import-From-v1.ps1` | Import a v1 folder containing `data/health.db` and `medical_files/` | Copies legacy data into the configured v2 vault and creates a safety copy |
| `SETUP_AI_COMPACT.cmd` / `Setup-AI-Compact.ps1` | Locate/install llama.cpp, prefetch compact models, enable local AI | Downloads runtime/model artifacts and updates AI settings in the installed vault |
| `BUILD_RELEASE.bat` | Unified release builder menu: build Windows standalone release (.exe), Android APK release (.apk), or both | Creates `.buildvenv`, `build/`, `dist/`, and release outputs |
| `Build-Windows-Release.ps1` / `Build-Windows-EXE.ps1` | Build a PyInstaller standalone Windows bundle | Creates `.buildvenv`, `build/`, and `dist/FamilyHealthHub/` artifacts |
| `Build-APK-Release.ps1` | Build/package Android release APK with SDK and JDK environment auto-detection | Configures build environment and builds release APK |

The `.cmd` and `.bat` files are thin wrappers that change to the repository directory and invoke the corresponding PowerShell scripts.

## 2. Maintenance utilities

### `tools/smoke_action_workflow.py`

Starts an isolated local server and checks person creation, action creation/editing, legal/illegal outcome transitions, dashboard counts, reopening, cancellation, and action history.

### `tools/smoke_installed_action_workflow.py`

Runs a similar action workflow against an installed/configured vault. Use only with a deliberate test vault.

### `tools/verify_action_migration.py`

Builds or inspects a temporary migration scenario for action lifecycle/audit behavior. Read the current arguments before use because it is a developer verification tool rather than a user UI.

### `tools/verify_curated_vault.py`

Checks curation-related invariants and counts for a specified database. It is read-only unless the command is extended through another tool.

### `tools/curate_health_vault.py`

Creates a plan and can apply conservative normalization/merge operations to a vault. It writes reports and may modify rows. Always run against a copied database or after a verified backup; prefer a dry-run/plan mode first.

### `tools/create_web_backfill_package.py`

Creates a package for external/web-assisted AI backfill workflows. Treat generated packages as containing sensitive health information and keep them in controlled storage.

### `tools/import_external_backfill.py`

Imports externally prepared backfill records into a target database with discrepancy reporting and backup behavior. Verify its input format and target path before execution.

## 3. Existing backfill notes

`BACKFILL_WEB_AI_README.md` and `BACKFILL_WEB_AI_PROMPT.txt` describe the external/web-assisted backfill package. These files are workflow-specific and do not change the normal local extraction path.

## 4. Safe invocation pattern

Use an isolated vault for experiments:

```powershell
$env:FHH_DATA_HOME = Join-Path $env:TEMP ("FamilyHealthHub-tool-" + $PID)
python tools/smoke_action_workflow.py
```

For a real vault:

1. close Family Health Hub;
2. create and verify a backup;
3. copy the vault or database to a work directory;
4. run the tool with an explicit target path;
5. inspect its report and database counts;
6. restore/replace only after review.

## 5. Adding a tool

New tools should:

- use `argparse` with a clear `--help` message;
- default to read-only or dry-run behavior;
- require an explicit path for destructive operations;
- create a backup before mutation;
- emit machine-readable and human-readable results where practical;
- avoid importing `app.py` unless the HTTP server is intentionally required;
- document data impact in this file.
