# Architecture

## 1. Scope and design goals

Family Health Hub is a single-user, local-first desktop application with an embedded browser UI. Its architecture optimizes for:

- preserving original health evidence;
- keeping structured facts traceable to source documents;
- working without AI when AI is unavailable or disabled;
- supporting optional local AI without requiring a hosted backend;
- allowing safe backup, inspection, restore, and migration;
- remaining simple to install on a Windows household computer.

It does not currently optimize for multi-user access, remote networking, horizontal scaling, cloud synchronization, strong adversarial security, or independently deployable services.

## 2. System context

```mermaid
flowchart LR
  U["User"] --> W["pywebview window or browser"]
  W --> H["app.py loopback HTTP server"]
  H --> UI["static/index.html + app.js + style.css"]
  H --> DB[("SQLite health.db + FTS5")]
  H --> FS["Vault filesystem"]
  H --> DP["document_pipeline.py"]
  H --> SVC["services/"]
  DP --> DB
  DP --> AI["ai_runtime.py"]
  AI --> LOCAL["llama.cpp child process"]
  AI --> CLOUD["Optional cloud OpenAI-compatible endpoint"]
  AI --> CODEX["Optional local Codex App Server"]
  AI --> AGY["Optional local Antigravity CLI (ACP)"]
  SVC --> DB
  SVC --> FS
```

## 3. Process and boot sequence

The installed shortcut targets `desktop.py`.

1. `desktop.py` imports the application modules and calls `init_db.initialize()`.
2. `app.py` also performs `ensure_dirs()` and `init_db.initialize()` at import time. This is currently safe for normal startup but makes importing the module side-effectful.
3. `desktop.py` creates a `ThreadingHTTPServer` on `127.0.0.1` using an ephemeral port.
4. A daemon server thread starts `serve_forever()`.
5. pywebview opens the local URL. If pywebview cannot be imported, the code falls back to opening the URL in the system browser.
6. On shutdown, the HTTP server is stopped and managed llama.cpp processes are terminated.

The legacy `app.run()` function can start the server on the configured `HEALTHHUB_PORT` and optionally open a browser. The installer and normal desktop launch use `desktop.py` instead.

## 4. Component responsibilities

### `desktop.py` and `native_drag.py`

Owns the Windows desktop experience: pywebview creation, window geometry persistence, fallback browser launch, Windows OLE native file drag-out bridge (`native_drag.py`), and clean application shutdown.

### `hub_inbox.py`

Coordinates Hub companion intake handoffs (`hub_inbox.json` manifest) between external folder watchers and the vault inbox, including matching persons, ignore list synchronization, and automated staging.

### `app.py`

Owns the current HTTP boundary and much of the application orchestration:

- manual URL dispatch in `H(BaseHTTPRequestHandler)`;
- static file serving;
- person, relationship, document, task, canonical-record, proposal, AI, backup, and mirror APIs;
- database reads and writes;
- extraction job coordination;
- research-context construction and AI-session persistence.

This file is currently both controller and application service. It is the largest coupling point in the repository.

### `storage.py`, `core/db.py`, and `init_db.py`

- `storage.py` computes application and vault paths.
- `core/db.py` provides SQLite connections with row factories, foreign keys, and WAL mode.
- `init_db.py` owns schema creation, additive migrations, FTS triggers, seeded AI providers, and schema version `7`.

There is no ORM or repository layer. Most queries are raw SQL embedded in `app.py`, `document_pipeline.py`, or service modules.

### `lifecycle.py` and `services/`

`lifecycle.py` is the dependency-free source of truth for action, medication, test, and condition states. Service modules contain lifecycle validation, care-intent/attention reconciliation, deduplication, test reconciliation, document safety, backup, and mirror behavior. `services/intents.py` is the boundary between durable extracted evidence and temporary user attention.

Schema v5 adds three central domain modules:

- `services/entity_registry.py` defines the canonical entity/field/lifecycle vocabulary used by extraction, retrieval, mutation validation, and manual editing.
- `services/clinical_state.py` is the domain-safe canonical mutation gateway and runs downstream reconciliation.
- `services/relations.py` / `services/record_state.py` preserve cross-record representation history and current-vs-historical visibility.

`app.py` remains the HTTP/orchestration boundary, but shared version/security/error primitives live in `core/`, typed search lives in `services/search.py`, and durable background-job snapshots live in `services/extraction_jobs.py`. Canonical writes initiated by proposal acceptance, manual correction, and gated AI changes are routed through the clinical-state service rather than maintaining independent raw-field semantics.

### `document_pipeline.py`

Implements the document flow:

1. resolve a document path inside the medical vault;
2. acquire native text from text-like files, PDFs, or DOCX;
3. render image/PDF pages for vision transcription;
4. select and prioritize text sources;
5. prepare section-aware, bounded extraction chunks;
6. call the configured text model for atomic semantic facts/events;
7. resolve patient names conservatively;
8. deduplicate facts within an extraction run;
9. verify source quotes and classify reliability;
10. map semantic events through the Entity Registry and Clinical State Engine;
11. suppress redundant test/medication actions, persist proposals/canonical records, and reconcile strong later evidence;
12. run person-level reconciliation after ingestion so pending state converges immediately.

### Gated AI mutation flow (schema v5)

Conversational correction is a two-layer process. The model proposes semantic operations (`create`, `update`, `resolve`, `schedule`, `reclassify`, `merge`, `link`, `unlink`, `void`, `restore`) against retrieved record references. `services/ai_change_plans.py` validates the plan against the Entity Registry, compiles relative action timing into canonical dates, stores inert operations, and on explicit approval compiles them through `services/clinical_state.py` in one transaction. Scheduling is a domain command: a terminal action is explicitly reopened before it is scheduled again. Deterministic reconciliation runs after the approved facts are applied.

Existing endpoints can be expressed with canonical refs as well as IDs. Factual
status corrections use an explicitly gated `update` path with revision/audit
history; strict `resolve` transitions remain reserved for actual new outcomes.
Historical/voided rows require `restore`, and any apply-time incompatibility is
rolled back and converted into a stale-plan response.

Normal research context shows current clinical state. Mutation context additionally shows revisions, change-level evidence, voided rows, and older representations hidden by `represented_by`, preventing corrective AI from losing sight of preserved history.

### `ai_runtime.py`

Provides the OpenAI-compatible client, the local Codex App Server JSONL bridge, the local Antigravity CLI (`agy acp`) JSON-RPC bridge, and `ManagedRuntimeManager`. Both CLI bridges serialize calls, use an isolated temporary work directory, support text/image inputs, refuse interactive agent tool/command actions, and close/delete temporary sessions/threads. The manager starts only llama.cpp processes owned by the application, binds them to loopback, writes runtime logs under `AI_LOGS`, and can stop or replace text/vision processes to reduce memory use.

### `static/`

The frontend is a no-build vanilla JavaScript SPA. `static/core.js` owns authenticated API calls, escaping, Markdown URL policy, and the allowlisted delegated-action dispatcher. `static/app.js` contains navigation, rendering, forms, modals, extraction polling, AI workspace behavior, and backup/mirror controls. `style.css` contains all styling. A CSP disallows inline scripts; generated markup contains data actions rather than executable event attributes. The home dashboard reads `/api/dashboard` from the live vault on every entry, then rechecks it every 15 seconds while visible and on window focus, so the installed app's homepage reflects changes made by another app window or local API client without a manual navigation refresh. Person cards and person headers use a derived summary from current structured conditions and active clinical corrections; the legacy `persons.overview` narrative is fallback-only and cannot override a correction.

### `services/backup.py` and `services/mirror.py`

Backups are ZIP archives containing a SQLite snapshot, manifest, and medical files. Mirrors are user-selected folders, including cloud-synced folders, containing an active database, medical files, manifest, and up to three historical database revisions.

## 5. Request and data flow

### Ordinary record flow

```text
UI form
  -> HTTP POST
  -> H handler in app.py
  -> validation and SQL transaction
  -> SQLite canonical table / provenance row / revision row
  -> optional debounced mirror sync
  -> JSON response
```

### Document analysis flow

```text
Original file
  -> documents + document_people
  -> native text, vision text, or companion text
  -> document_text_sources + FTS5 trigger
  -> structured extraction job
  -> extraction_proposals
  -> reliability gate
  -> green canonical records or amber/red review proposals
```

### Research flow

```text
Selected people + question
  -> structured-record retrieval
  -> FTS/LIKE source-text retrieval
  -> bounded evidence context
  -> configured AI endpoint
  -> cited response or dataset
  -> ai_runs + ai_sessions + ai_messages
  -> optional generated_artifacts
```

## 6. Storage topology

`storage.py` determines these paths under `DATA_HOME`:

| Path | Purpose |
|---|---|
| `health.db` | SQLite database |
| `medical_files/` | Preserved original documents |
| `backups/` | ZIP backups and schema-upgrade database snapshots |
| `exports/` | Reserved/generated exports area |
| `ai_logs/` | Managed llama.cpp process logs |
| `temp/` | Temporary application workspace |

The default Windows location is `%LOCALAPPDATA%\FamilyHealthHub`. `FHH_DATA_HOME` overrides it. `FHH_PORTABLE=1` places the vault in `user_data` beside the source tree.

## 7. Concurrency model

The server accepts concurrent requests through `ThreadingHTTPServer`. Long-running document extraction and unified analysis run in daemon threads created by `app.py`. Live thread/cancellation objects remain in the process-local `EXTRACTION_JOBS` dictionary behind an `RLock`, while every serializable job snapshot is persisted in SQLite through `services/extraction_jobs.py`.

Auto-mirror synchronization uses a debounced `threading.Timer`. Managed AI runtimes are separate subprocesses protected by an `RLock` and can be stopped when switching between text and vision models.

Implications:

- every request/job should use its own SQLite connection;
- `app.db()` owns commit/rollback and closes each connection at the context boundary;
- job history survives restart; queued/running snapshots are reconciled to terminal `interrupted` state and are never replayed automatically;
- multiple writes can contend on SQLite locks;
- there is no durable queue or worker supervisor;
- a graceful shutdown does not persist in-flight job state.

## 8. Architectural invariants

These are safety-relevant and should remain true when refactoring:

1. Original uploaded files are not replaced by transcriptions.
2. A canonical fact should retain source-document provenance whenever it came from a document.
3. Multi-person extraction must not silently assign an ambiguous fact to the primary person.
4. Test results reconcile with an open order only for the same patient and normalized exact test name.
5. Deleting one source document must not delete a canonical record still supported by another accepted source.
6. Lifecycle transitions must be validated through `lifecycle.py` rather than duplicated in the UI.
7. Backup restore creates a safety snapshot before replacing the live vault.
8. Cloud AI use must be explicit through provider/settings configuration.

## 9. Recommended future boundaries

The safest incremental refactor is:

1. Add an explicit `bootstrap()`/`main()` path and remove import-time initialization.
2. Continue migrating remaining raw SQLite owners to the context-managed helper that closes connections.
3. Extract repositories for documents, canonical records, proposals, people, and AI sessions.
4. Extract application use cases such as `UploadDocument`, `AnalyzeDocument`, `AcceptProposal`, and `RestoreBackup`.
5. Leave the existing HTTP contract in place while moving handlers to thin controllers.
6. Add an explicit opt-in retry operation if restartable AI work becomes necessary; never infer replay from an interrupted snapshot.

Avoid a wholesale rewrite: migrations and source-document provenance are higher-risk than the current file layout.
