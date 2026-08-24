# Family Health Hub

Family Health Hub is a local-first family health-record workspace for Windows. It preserves original documents, organizes extracted health facts, tracks follow-up work, and provides optional local or cloud AI assistance for transcription, structured extraction, comparison, and clinician-oriented summaries.

This repository contains **2.3.2 (schema v7)**. It is an information-management and research tool, not a diagnostic system, treatment planner, genetic-risk engine, or clinical record system.

## Start here

- End users: [README_SETUP.md](README_SETUP.md) and [QUICK_START.txt](QUICK_START.txt)
- Maintainers and contributors: [docs/README.md](docs/README.md)
- System design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- User-visible behavior: [docs/FUNCTIONAL_SPEC.md](docs/FUNCTIONAL_SPEC.md)
- Database and provenance model: [docs/DATA_MODEL.md](docs/DATA_MODEL.md)
- Action/attention workflow foundation: [ACTION_WORKFLOW_V4.md](ACTION_WORKFLOW_V4.md)
- Unified clinical-state / AI mutation upgrade: [AI_CLINICAL_STATE_V5.md](AI_CLINICAL_STATE_V5.md)
- HTTP/API contract: [docs/API.md](docs/API.md)
- Installation, upgrades, backups, and troubleshooting: [docs/OPERATIONS.md](docs/OPERATIONS.md)
- Development and verification: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- Privacy and threat model: [docs/SECURITY.md](docs/SECURITY.md)
- Script and maintenance reference: [docs/TOOLS.md](docs/TOOLS.md)

## What the application does

- Stores people, family relationships, original health documents, and structured records in a private local vault.
- Preserves original files and SHA-256 hashes while keeping multiple text representations beside them.
- Supports native text extraction, vision transcription, manual or external companion transcription, and structured extraction.
- Tracks conditions, medications, tests/investigations, visits, timeline events, and follow-up actions.
- Records source-document provenance, extraction proposals, revisions, and action history.
- Provides a records-grounded research workspace for selected people.
- Creates ZIP backups and optional incremental folder mirrors with integrity checks and rollback snapshots.

## 2.3.2 local-hardening upgrade (schema v7)

Schema v7 adds durable extraction-job snapshots and hardens the loopback application boundary. The launcher supplies a random per-process capability through the URL fragment, exchanges it for an `HttpOnly`, `SameSite=Strict` session, and requires that session for health-data APIs and file downloads. Request and backup-archive resource limits, shared resolved-path containment, safe HTTP errors, provider-secret redaction tests, typed cross-domain search, and a strict frontend script CSP are covered by regression tests. Interrupted extraction jobs remain inspectable after restart and are marked `interrupted`; AI work is never replayed automatically.

## 2.3.1 correction-orchestration upgrade (schema v6)

Schema v6 is an additive compatibility upgrade over the v5 clinical-state engine. It fixes a structural failure where a clear user correction could still produce “please identify the specific record” when the earlier AI statement was only a derived interpretation and no canonical row existed.

Key changes:

- mutation retrieval is **target-first**: the prior assistant claim, its cited evidence, and ranked canonical candidates are placed before broad history;
- Gemini/cloud mutation planning gets a larger retrieval budget while remaining fully gated;
- a one-pass anti-clarification adjudication asks the model to solve storage/type details itself when the user already supplied the clinical truth;
- schema v6 adds an internal `clinical_corrections` evidence overlay for approved corrections to derived AI interpretations that have no safe canonical row to edit;
- active corrections are injected ahead of AI-derived research context, so future summaries do not repeat a disproven inference;
- original documents remain unchanged and every correction is tied to the approved change plan / conversation evidence;
- existing v2-v5 vaults are migrated additively after a `pre_schema_v6_*_health.db` backup.

## 2.3.0 clinical-state upgrade

Schema v5 unifies document extraction, proposal acceptance, manual correction, gated AI changes, lifecycle transitions, and pending-item reconciliation behind one domain-safe clinical-state layer. AI plans describe semantic changes rather than raw SQL/table edits; reclassification, merge, and removal preserve the historical row and provenance. See [AI_CLINICAL_STATE_V5.md](AI_CLINICAL_STATE_V5.md) and [PATCH_UPGRADE.md](PATCH_UPGRADE.md) before upgrading an existing vault.

## Run from source

The supported developer runtime is Python 3.12 or newer on Windows. Create an environment and install the runtime dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Launch the desktop shell:

```powershell
.\.venv\Scripts\python.exe desktop.py
```

For a browser-only development run, use the backend directly:

```powershell
.\.venv\Scripts\python.exe app.py
```

The default data location is `%LOCALAPPDATA%\FamilyHealthHub`. For isolated development or tests, point the application at a temporary vault:

```powershell
$env:FHH_DATA_HOME = Join-Path $env:TEMP "FamilyHealthHub-dev"
python desktop.py
```

Other storage controls are documented in [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Install the Windows application

For a normal user installation, run `INSTALL.cmd`. The installer creates a private virtual environment, installs dependencies, initializes or upgrades the vault, and creates shortcuts that launch `desktop.py` through `pythonw.exe`.

Optional local AI setup is performed by `SETUP_AI_COMPACT.cmd`. The AI runtime is not required for ordinary document storage, manual record entry, backups, or browsing existing records.

## Build standalone releases

To package standalone release binaries (Windows `.exe` or Android `.apk`), run:

```powershell
.\BUILD_RELEASE.bat
```

Select option `[1]` to produce a standalone Windows release under `dist/FamilyHealthHub/FamilyHealthHub.exe`, option `[2]` for Android release APK packaging, or `[3]` to build both.

## Repository map

```text
BUILD_RELEASE.bat          Interactive Windows (.exe) and Android (.apk) release builder
desktop.py                 Windows/pywebview entry point
native_drag.py             Windows OLE native drag-and-drop integration
hub_inbox.py               Hub companion intake handoff manifest manager
app.py                     Loopback HTTP server, API handlers, orchestration
storage.py                 Application/data paths and vault directories
init_db.py                 SQLite schema, migrations, FTS setup, seeded providers
core/                      Shared database, version, error, and security helpers
lifecycle.py               Canonical state machines and transitions
document_pipeline.py       Text acquisition, AI extraction, reliability, persistence
ai_runtime.py              OpenAI-compatible calls and managed llama.cpp processes
services/                  Domain, backup, mirror, search, and safety helpers
pipeline/                  Incremental pipeline helper boundaries
static/                    HTML, vanilla JavaScript SPA, and CSS
tests/                     unittest coverage and temporary-vault API tests
tools/                     Migration, curation, verification, and smoke utilities
```

## Verification

Run the full test suite with its data redirected away from any real vault:

```powershell
$env:FHH_DATA_HOME = Join-Path $env:TEMP ("FamilyHealthHub-test-" + $PID)
python -m unittest discover -s tests -v
node --check static/core.js
node --check static/app.js
```

The test suite uses temporary databases for its fixtures. Do not run maintenance tools against a real vault until you have read [docs/OPERATIONS.md](docs/OPERATIONS.md) and created a backup.

## Current boundaries

- The application is local-first and binds its HTTP server to loopback.
- The loopback API uses a per-process capability, but there is no multi-user authorization, SQLCipher encryption, mobile client, or hosted synchronization service.
- Cloud AI providers are optional but can receive health data when selected.
- The current extraction pipeline can auto-promote high-confidence, source-quote-verified facts; amber/red facts remain review proposals. See the implementation note in [docs/FUNCTIONAL_SPEC.md](docs/FUNCTIONAL_SPEC.md).
- The application and documentation are a preview and must not replace source-document review or professional medical advice.

## Medication course updates

The Medications view includes a course-oriented outcome flow so several medicines from the same treatment course can be completed, discontinued, or placed on hold together. Normal completion needs one date and no per-medication reason. See `MEDICATION_COURSE_WORKFLOW.md`.
