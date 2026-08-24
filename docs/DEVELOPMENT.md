# Development guide

## 1. Development goals

Changes should preserve source-document trust, maintain migration safety, and keep the application usable without AI. Prefer incremental extraction behind the existing HTTP contract over large rewrites.

## 2. Prerequisites

- Windows for the supported desktop workflow;
- Python 3.12 or newer;
- Node.js only for the JavaScript syntax check;
- optional PyMuPDF/pywebview dependencies from `requirements.txt`;
- optional PyInstaller from `requirements-dev.txt` for packaging;
- optional llama.cpp for local AI.

Install dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 3. Safe local setup

Always use an isolated data home while developing:

```powershell
$env:FHH_DATA_HOME = Join-Path $env:TEMP ("FamilyHealthHub-dev-" + $PID)
python desktop.py
```

The current source imports `app.py` with initialization side effects. Set `FHH_DATA_HOME` before importing application modules or running tests that import `app`.

## 4. Code organization

| Area | Change location |
|---|---|
| Startup/window behavior | `desktop.py` |
| Native OLE drag-and-drop | `native_drag.py` |
| Hub companion handoff & manifest | `hub_inbox.py` |
| HTTP route and current application orchestration | `app.py` |
| Paths and vault locations | `storage.py` |
| DB connection behavior | `core/db.py` |
| Version/security/HTTP errors | `core/version.py`, `core/security.py`, `core/http_errors.py` |
| Schema and migration | `init_db.py` |
| Status vocabulary/transitions | `lifecycle.py` |
| Document acquisition/extraction | `document_pipeline.py` |
| Model calls/processes | `ai_runtime.py` |
| Reusable domain/safety helpers | `services/` |
| Future pipeline seams | `pipeline/` |
| Frontend security/API dispatcher | `static/core.js` |
| Frontend views/workflows | `static/app.js` |
| Tests and temporary schemas | `tests/` |
| Data curation and smoke tools | `tools/` |

## 5. Local run and build commands

```powershell
# Desktop shell
python desktop.py

# Browser/server mode
python app.py --no-browser

# Release builds (Windows standalone .exe / Android .apk)
.\BUILD_RELEASE.bat

# Unit and API tests
$env:FHH_DATA_HOME = Join-Path $env:TEMP ("FamilyHealthHub-test-" + $PID)
python -m unittest discover -s tests -v

# Frontend syntax
node --check static/core.js
node --check static/app.js

# Python syntax/import compilation
python -m compileall -q .
```

The compile command writes cache files. Do not commit generated `__pycache__` content.

## 6. Test strategy

The current suite covers:

- lifecycle state machines;
- patient attribution helper behavior;
- exact-match deduplication and test-result reconciliation;
- action/medication/test audit revisions;
- v2-to-v3 migration and idempotence;
- document deletion safety;
- ZIP backup creation, inspection, verification, restore, and deletion;
- folder mirror rotation, anti-wipe protection, integrity checks, and restore;
- backup API lifecycle;
- action workflow smoke behavior.
- capability/bootstrap/origin enforcement, request and ZIP quotas, path containment, typed search, durable interrupted jobs, frontend handler/CSP contracts, and provider-secret redaction.

The suite does not yet provide full model-backed coverage for vision transcription, structured extraction, research answers, cloud data egress, or browser interaction. Add deterministic tests around pure normalization/reliability functions before adding live-model tests.

## 7. Test fixtures

`tests/support.py` contains a minimal in-memory schema for service-level tests. API and backup tests patch storage paths to temporary directories. Keep fixtures minimal when testing a service; use `init_db.initialize()` when validating the real schema and migrations.

Never use the live `%LOCALAPPDATA%\FamilyHealthHub` database as a fixture.

## 8. Change workflow

### For a lifecycle or domain change

1. Update `lifecycle.py` first.
2. Update service validation and persistence paths.
3. Update API metadata in `/api/system/status` if the UI needs the new state.
4. Update frontend controls to use lifecycle metadata rather than hard-coded transitions.
5. Add legal and illegal transition tests.
6. Update [FUNCTIONAL_SPEC.md](FUNCTIONAL_SPEC.md) and [DATA_MODEL.md](DATA_MODEL.md).

### For a schema change

1. Add an additive migration path in `init_db.py`.
2. Preserve old rows, IDs, and source references.
3. Update `BASE_SCHEMA`, bootstrap compatibility, and tracked backup tables.
4. Add a legacy fixture and an idempotence assertion.
5. Create a pre-upgrade backup in the migration path where required.
6. Test blank initialization, upgrade, second initialization, and rollback assumptions.
7. Update the data-model and operations documentation.

### For a document/extraction change

1. Keep the original file untouched.
2. Preserve text-source and source-quote references.
3. Decide whether the change affects patient attribution, reliability, deduplication, or canonical promotion.
4. Test readable, unreadable, multi-person, conflicting, and incomplete inputs.
5. Update the functional specification and user-facing setup text.

### For an API change

1. Validate and normalize inputs at the handler boundary.
2. Keep writes transactional.
3. Use a connection that is definitely closed.
4. Return a stable JSON shape and document error conditions.
5. Add a test or smoke step.
6. Update `docs/API.md` and the frontend caller.

## 9. Database connection discipline

The required pattern is a context manager that closes the connection, not only SQLite’s transaction context:

```python
from contextlib import closing

with closing(db_connect()) as connection:
    with connection:
        connection.execute("...")
```

Do not share a connection between request threads. Keep transactions short and avoid holding a write transaction while waiting on an AI request or filesystem copy.

## 10. Frontend conventions

- Use `api()` and `post()` from `static/core.js` for JSON requests; do not bypass the authenticated client.
- Render actions with `actionAttrs()` and register an explicit allowlisted handler in `static/core.js`; never add executable `on*` HTML attributes or string evaluation.
- Pass user-visible Markdown links through `safeMarkdownHref()` and preserve the strict script CSP.
- Escape user/database content with `esc()` before inserting into HTML.
- Use lifecycle metadata from `/api/system/status` where possible.
- Show source, verification, and uncertainty labels near medical facts.
- Do not imply that a coordination action is a medical result.
- Add an error state for every new asynchronous workflow.

## 11. Maintenance tools

Tools under `tools/` may mutate a vault. Read their `--help` and source before use. In particular, curation/import utilities should run against a copy or after a verified backup.

The action smoke scripts start a temporary local server and are useful for checking the HTTP contract without a browser.

## 12. Review checklist

Before merging a change, verify:

- source paths and data paths remain separated;
- no new secret, generated file, or live-vault artifact is committed;
- migrations are additive and idempotent;
- source-document provenance remains intact;
- multi-person attribution is safe;
- backup/restore behavior remains recoverable;
- tests pass with an isolated `FHH_DATA_HOME`;
- documentation describes the actual current behavior;
- known preview limitations were not accidentally presented as guarantees.
