# HTTP and API reference

## 1. Server contract

The backend is a small standard-library HTTP server implemented by `H` in [`app.py`](../app.py). The desktop shell binds it to `127.0.0.1` on an ephemeral port. The legacy browser mode uses `HEALTHHUB_PORT` or `8765`.

The API is intended for the launched local frontend and trusted local tooling only. The launcher places a random per-process capability in the URL fragment. `POST /api/auth/bootstrap` exchanges the `X-FHH-Token` header for an `HttpOnly`, `SameSite=Strict` session cookie. All other `/api/*` routes plus originals, artifacts, exports, and backup downloads require that cookie or header. State-changing requests with a hostile `Origin` are rejected. Static bootstrap assets remain public.

Successful JSON responses generally use HTTP `200`. Validation/JSON errors use `400`, missing authentication `401`, missing resources `404`, integrity conflicts `409`, missing required lengths `411`, and oversized bodies `413`. Unexpected failures use a redacted `500` response with a correlation reference; the traceback is logged server-side.

## 2. Static and file routes

| Method | Path | Purpose |
|---|---|---|
| GET | `/` or `/index.html` | Serve the application shell |
| GET | `/static/<name>` | Serve frontend assets |
| GET | `/file/<document_id>` | Stream the preserved original document inline |
| GET | `/api/artifact/<id>` | Download a generated artifact |
| GET | `/api/ai_packet/<person_id>` | Download a source-grounded Markdown handoff |

## 3. Read endpoints

### System and overview

| Method | Path | Response |
|---|---|---|
| GET | `/api/system/status` | App/schema versions, data paths, disk space, AI status (`ai_cloud`, `ai_codex`, `ai_antigravity`), lifecycle metadata |
| GET | `/api/dashboard` | Counts, people summaries, recent inbox items, open actions |
| GET | `/api/search?q=<term>` | Typed matches across people, documents/FTS text, conditions, medications, tests, visits, timeline, actions, artifacts, and AI sessions; optional `person_id`, `date_from`, and `date_to` filters |

### People and records

| Method | Path | Response |
|---|---|---|
| GET | `/api/persons` | All people ordered by patient flag and ID |
| GET | `/api/person/<id>` | Person plus conditions, medications, tests, actions, timeline, documents, visits |
| GET | `/api/relationships` | Explicit family relationships with resolved names |
| GET | `/api/documents` | Documents; optional `person_id` and `type` query filters |
| GET | `/api/document/<id>` | Document, text sources, proposals, and proposal statistics |
| GET | `/api/actions` | Actions ordered by lifecycle status and due date |
| GET | `/api/action/<id>/history` | One action and its transition history |
| GET | `/api/action/<id>/tests` | Completed results for the action's person, best name matches first (for the link picker) |
| GET | `/api/canonical/<type>/<id>/revisions` | Revision history for `condition`, `medication`, `test`, `visit`, `timeline`, or `action` |

### AI, backup, and mirror

| Method | Path | Response |
|---|---|---|
| GET | `/api/ai/settings` | Active AI settings |
| GET | `/api/ai/providers` | Configured providers ordered by activation |
| GET | `/api/ai/codex/models` | Local Codex App Server model and effort catalog |
| GET | `/api/ai/antigravity/models` | Local Antigravity CLI ACP model and effort catalog |
| GET | `/api/ai/opencode/models` | Live OpenCode Zen free-model catalog |
| GET | `/api/ai/openrouter/models` | Live OpenRouter zero-price text-model catalog |
| GET | `/api/ai/runs` | Recent AI runs |
| GET | `/api/ai/sessions` | Recent research sessions |
| GET | `/api/ai/session/<id>` | One session and all messages |
| GET | `/api/extraction-job/<id>` | Durable extraction/analysis job snapshot, including interrupted jobs after restart |
| GET | `/api/backups` | Local backup and schema-snapshot inventory |
| GET | `/api/vault/summary` | Table counts and medical-file/storage statistics |
| GET | `/api/mirror/status` | Mirror configuration, health, last sync, and revisions |
| GET | `/api/backup/download?file=<name>` | Download a local ZIP backup |
| GET | `/api/hub/inbox` | Hub handoff manifest: staged documents (with matched `person_id` and `exists`), `generated` timestamp, and the shared `ignored` list |

`/api/dashboard` returns `people[].dashboard_summary` from current structured conditions and active clinical corrections. `people[].overview` is the legacy profile narrative and is retained for fallback/backward compatibility; clients displaying current health state should use `dashboard_summary`.

## 4. Write endpoints

`POST /api/auth/bootstrap` is the only unauthenticated API endpoint. It requires the process capability in `X-FHH-Token`, returns `204`, and sets the session cookie.

### People and coordination

| Method | Path | Expected JSON fields |
|---|---|---|
| POST | `/api/person` | `name`, `relation`, optional demographic/overview fields |
| POST | `/api/person/<id>/delete` | Deletes a person and their clinical records while preserving vault documents |
| POST | `/api/relationship` | `person_a_id`, `person_b_id`, `relationship_type`, optional `biological`, `notes` |
| POST | `/api/relationship/<id>/delete` | Deletes a saved family relationship |
| POST | `/api/action` | `person_id`, `title`, optional due/status/priority/type/reason/notes fields |
| POST | `/api/action/<id>/edit` | Editable action fields and optional reason |
| POST | `/api/action/<id>/resolve` | `outcome`, optional outcome date, reason, evidence, due date, replacement action, optional `linked_test_id` (set/clear the linked result while recording the outcome) |
| POST | `/api/action/<id>/link` | `test_id` (or `null` to unlink), optional `reason` — manually pick which result a task refers to |
| POST | `/api/action/<id>/toggle` | Legacy action toggle behavior |
| POST | `/api/event` | Manual timeline-event fields |
| POST | `/api/medication` | Manual medication fields |
| POST | `/api/medication/<id>/status` | `status` |
| POST | `/api/test/<id>/status` | `status`, optional `event_date` |

### Documents and text

`/api/upload` is `multipart/form-data` rather than JSON. It requires an original `file` and `person_id`; the UI also sends `date`, `title`, `doc_type`, notes, optional companion fields, and an optional `hub_path`. When `hub_path` refers to an item in the current Hub handoff manifest (the form-first "Prepare import" flow), the item is removed from the manifest after a successful store.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/upload` | Store original, metadata, person link, timeline entry, and optional companion text |
| POST | `/api/document/<id>/people` | Replace linked people while always preserving the document's primary person |
| POST | `/api/document/<id>/text` | Add a companion text source using JSON |
| POST | `/api/document/<id>/companion` | Add companion text using JSON |
| POST | `/api/text-source/<id>/preferred` | Mark a text source preferred for its document |
| POST | `/api/text-source/<id>/delete` | Delete a text source and null dependent references |
| POST | `/api/document/<id>/native-text` | Run local native text extraction |
| POST | `/api/document/<id>/vision` | Run synchronous vision transcription |
| POST | `/api/document/<id>/analyze` | Run synchronous unified analysis |
| POST | `/api/document/<id>/analyze/start` | Start background unified analysis |
| POST | `/api/document/<id>/extract` | Run synchronous structured extraction |
| POST | `/api/document/<id>/extract/start` | Start background structured extraction |
| POST | `/api/extraction-job/<id>/cancel` | Request cancellation of a running background job |
| POST | `/api/document/<id>/proposals/clear` | Clear selected, pending, accepted, or all proposals according to the request body |
| POST | `/api/document/<id>/delete` | Delete document and optionally exclusively sourced canonical facts |
| POST | `/api/document/<id>/fact/add` | Manually create a documented/user-entered fact from a document |

### Proposals and canonical records

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/proposal/<id>/accept` | Validate and promote a proposal |
| POST | `/api/proposal/<id>/edit` | Edit an open proposal payload/person |
| POST | `/api/proposal/<id>/delete` | Delete an accepted proposal and safely remove its canonical record when exclusive |
| POST | `/api/proposal/<id>/reject` | Reject an open proposal |
| POST | `/api/proposal/<id>/resolve` | Resolve an open conflict |
| POST | `/api/proposal/<id>/reopen` | Reopen a rejected/resolved proposal |
| POST | `/api/canonical/<type>/<id>/edit` | Edit a canonical entity and create a revision |
| POST | `/api/canonical/<type>/<id>/delete` | Non-destructively void an erroneous canonical entity, preserve history, and reconcile current state |

Supported canonical types are `condition`, `medication`, `test`, `visit`, `timeline`, and `action`.

### AI

| Method | Path | Expected fields |
|---|---|---|
| POST | `/api/ai/settings` | Active text/vision settings, enabled/profile/context/auto-start fields |
| POST | `/api/ai/provider` | Provider name, type, backend, text model/URL/key, optional vision fields |
| POST | `/api/ai/provider/<id>/edit` | Provider fields to replace |
| POST | `/api/ai/provider/<id>/delete` | Provider ID in path |
| POST | `/api/ai/provider/<id>/activate` | Provider ID in path |
| POST | `/api/ai/provider/<id>/test` | Optional `kind=text|vision` |
| POST | `/api/ai/test` | Optional `kind` and `start` |
| POST | `/api/ai/runtime/start` | `kind=text|vision` |
| POST | `/api/ai/runtime/stop` | Optional `kind` |
| POST | `/api/ai/ask` | `person_ids`, `question`, optional `session_id`, `output_format` |
| GET | `/api/ai/change-plan/<id>` | Retrieve an inert gated change plan |
| POST | `/api/ai/change-plan/<id>/accept` | Optional `operation_ids`; applies one coherent selected plan atomically |
| POST | `/api/ai/change-plan/<id>/reject` | Reject the proposed plan without canonical mutation |
| POST | `/api/artifact` | `title`, `artifact_type`, `content`, optional person/source references |

`output_format` is `answer`, `doctor_brief`, `dataset`, or `handoff`. Dataset responses contain parsed JSON under `dataset` and text/source references alongside it.

For the Codex App Server provider, `text_base_url` and (when used) `vision_base_url` are the internal sentinel `codex://app-server`, `backend`/`vision_backend` is `codex_app_server`, and `provider_type` is `chatgpt`. The backend starts `codex app-server` locally; it does not expose that sentinel as a network URL.

For the Antigravity CLI provider, `text_base_url` and (when used) `vision_base_url` are the internal sentinel `antigravity://cli`, `backend`/`vision_backend` is `antigravity_cli`, and `provider_type` is `antigravity`. The backend starts `agy acp` locally in sandboxed mode; it does not expose that sentinel as a network URL.

AI change-plan operations may be `create`, `update`, `resolve`, `reclassify`, `merge`, `link`, `unlink`, `void`, or `restore`. Plans remain inert until accepted. Operations can use same-plan local keys so a later relationship can reference a record created/reclassified earlier in the same transaction. Accepted operations are compiled through domain services, create revision/evidence history, and trigger deterministic person-level reconciliation.

### Backups and mirrors

| Method | Path | Expected fields |
|---|---|---|
| POST | `/api/backup` | No body required |
| POST | `/api/backup/inspect` | `filename` |
| POST | `/api/backup/verify` | `filename` |
| POST | `/api/backup/restore` | `filename` |
| POST | `/api/backup/delete` | `filename` |
| POST | `/api/backup/upload` | Multipart backup `file` |
| POST | `/api/mirror/configure` | `path`, optional `auto_sync` |
| POST | `/api/mirror/sync` | Optional `force` |
| POST | `/api/mirror/inspect` | Optional `revision_file` |
| POST | `/api/mirror/restore` | Optional `revision_file` |
| POST | `/api/hub/inbox/ignore` | `rel` — hide a staged document from the ready list (reversible) |
| POST | `/api/hub/inbox/restore` | `rel` — return a dismissed document to the ready list |
| GET | `/api/hub/file?path=` | Stream a staged Hub document inline (PDF/image preview in a browser tab). `path` must be present in the current manifest; rejected otherwise. Also accepts the capability `token` as a query parameter so the system browser can open it |
| POST | `/api/preview/start` | Multipart `file` — stage a temporary preview copy (auto-purged after one hour); returns `{id, url}`. The URL is opened in the system browser with `?token=` for side-by-side reading while an external AI transcribes |
| GET | `/api/preview/<id>` | Stream a staged preview inline; accepts the capability `token` as a query parameter |
| POST | `/api/hub/import` | `path`, `person_id`, optional `date`, `title`, `doc_type`, `notes`. `path` must be present in the current Hub handoff manifest; stores the original through the same pipeline as `/api/upload`, then removes the item from the manifest |

### Hub handoff manifest

The Hub companion tool writes `hub_inbox.json` into the data home
(`DATA_HOME/hub_inbox.json`) with `items[]` (`rel`, `person`, `path`,
`sha256`, `size_mb`) and a shared `ignored[]` list. Import copies the
original into the vault (originals stay in the watch folder); the manifest
item is removed on success. The ignore list is shared with the Hub tool, so
dismissing a document in either app hides it in both.

## 5. Background job protocol

`/api/document/<id>/analyze/start` and `/extract/start` return a job object whose ID is also an `ai_runs.id`. The frontend polls `/api/extraction-job/<id>`.

Typical fields are:

```json
{
  "job_id": 42,
  "document_id": 7,
  "status": "running",
  "phase": "extracting",
  "message": "Extracting section group 1/3",
  "completed": 1,
  "total": 3,
  "facts_found": 4,
  "model_calls": 1,
  "result": null,
  "error": null
}
```

Possible terminal statuses are `completed`, `cancelled`, `error`, and `interrupted`. Snapshots are stored in SQLite. On startup, previously queued/running jobs become `interrupted`; the application never replays AI work automatically.

## Request and archive limits

JSON, ordinary document multipart, and backup-upload multipart requests have separate bounded limits (`FHH_JSON_LIMIT`, `FHH_DOCUMENT_LIMIT`, and `FHH_BACKUP_LIMIT`, each capped by a safe ceiling). Invalid lengths return `400`, required missing lengths `411`, and oversized requests `413`. Imported ZIPs additionally enforce member-count, per-member, total-uncompressed-size, and compression-ratio quotas before extraction.

## 6. Automatic mirror trigger

Most mutating person, relationship, action, event, medication, upload, document, canonical, proposal, artifact, provider, and text-source routes call `trigger_auto_sync()` in the POST `finally` block. The mirror service debounces actual work.

Backup restore and mirror restore are intentionally explicit operations and should not be triggered by ordinary writes.

## 7. Adding an endpoint

When adding an endpoint:

1. add dispatch in `H.do_GET()` or `H.do_POST()`;
2. validate path IDs and body fields at the boundary;
3. use a transaction and close the connection;
4. document request/response behavior here;
5. add a focused test or smoke path;
6. consider whether the mutation should trigger mirror synchronization;
7. update the frontend only after the backend contract is stable.
