# Security, privacy, and threat model

## 1. Security posture

Family Health Hub is designed for a trusted single user on a local Windows computer. It binds the application server to loopback and keeps the health vault outside the program directory, but it is not hardened as a network service or multi-user system.

The application handles highly sensitive health information. Treat the machine, vault directory, backups, mirror folders, API keys, and cloud-provider accounts as sensitive assets.

## 2. Assets

| Asset | Examples |
|---|---|
| Original evidence | PDFs, scans, prescriptions, images in `medical_files/` |
| Structured health data | Conditions, medications, tests, visits, timeline, actions |
| Identity/family data | Names, relationships, dates of birth, notes |
| AI context and outputs | Prompts, retrieved source passages, sessions, artifacts |
| Credentials | Provider API keys in AI settings/provider rows |
| Recovery copies | ZIP backups, schema snapshots, mirror folders |
| Runtime logs | llama.cpp logs under `ai_logs/` |

## 3. Trust boundaries

### Local UI to local server

The pywebview/browser communicates with a loopback HTTP server. Each server instance creates a random capability supplied to the launched UI in the URL fragment. The UI exchanges it for an `HttpOnly`, `SameSite=Strict` session; health-data APIs, originals, artifacts, exports, and backup downloads reject requests without the session or explicit capability header. Protected routes validate the active loopback `Host`, and state-changing requests reject hostile `Origin` values.

### Application to filesystem

The application writes originals, backups, temporary data, and runtime logs to user-selected or derived paths. Filesystem permissions are inherited from the Windows user account.

### Application to AI provider

Local llama.cpp traffic remains on loopback. Cloud-provider traffic may contain selected structured records and source text retrieved for a question. Provider choice is therefore a data-export decision.

The Codex App Server bridge starts a local `codex app-server` subprocess and uses its managed authentication when available. It provides only a temporary read-only/no-network work directory, rejects server requests for commands, file changes, approvals, MCP tools, or user input, and deletes the temporary thread after each call. The selected health context still leaves the machine through the Codex/OpenAI service, so ChatGPT-managed Codex is an external AI provider for privacy purposes.

### Imported backup to live vault

Backup ZIPs may be uploaded through the UI and restored. They should be treated as untrusted input even though the normal user is expected to create them.

## 4. Current controls

- HTTP server binds to `127.0.0.1`, not all network interfaces.
- Protected routes require a per-process capability/session, and the fragment is removed after bootstrap.
- Frontend-generated markup uses an allowlisted delegated-action dispatcher under a CSP that disallows inline scripts.
- Responses add CSP, `nosniff`, same-origin framing/resource, and no-referrer headers.
- JSON/document/backup request bodies and imported ZIP expansion are bounded.
- Application data is separated from replaceable application code.
- Original file paths are derived from sanitized person/title components during normal upload.
- Document serving and backup download attempt to restrict paths to their intended roots.
- SQLite foreign keys are enabled by the shared connection helper.
- Document hashes and backup manifests use SHA-256.
- Backup creation uses SQLite’s online backup API and integrity checks.
- Restore creates a safety snapshot before replacing the live database.
- Mirror sync has integrity and anti-wipe guards.
- Multi-person extraction has a dedicated patient resolver and related tests.
- Unclear medication names are blocked from automatic acceptance.
- Canonical records retain source and revision information.
- Codex App Server requests are serialized, bounded to text/image output, and isolated from the application database and vault filesystem.

## 5. Current limitations and risks

### Capability boundary is not host isolation

The capability blocks unsolicited browser-origin access and accidental calls to a discovered port. It is not a defense against a fully compromised process running as the same Windows user, which may inspect browser/process memory or the local vault.

Do not expose the port through a reverse proxy, firewall rule, LAN binding, or remote desktop workflow without adding authentication and authorization.

### Credentials remain stored as application data

AI provider keys are stored in SQLite. Provider/settings endpoints return only configuration and masked/key-presence metadata; raw credential columns are removed from responses and covered by regression tests. SQLite storage is still not an OS-backed secret store.

Future hardening should use the Windows Credential Manager/DPAPI or another OS secret store and return only masked key metadata to the UI.

### Cloud data egress

Selecting Gemini, Groq, OpenRouter, or another cloud-compatible endpoint can send health context outside the machine. The UI should make this explicit, and future releases should add provider privacy metadata, per-request confirmation or policy controls, and configurable redaction.

### Archive extraction

Restore validates every ZIP member, rejects absolute paths, `..` components, backslash paths, and symlinks, and extracts only the allowlisted layout (`manifest.json`, `health.db`, `medical_files/`) into a temporary directory.
Member count, individual uncompressed size, total uncompressed size, and suspicious compression ratios are also rejected before extraction.

### Path validation consistency

Static, document, backup, and archive destinations use one resolved `Path.relative_to()` containment helper, including sibling-prefix regression tests.

### No encryption at rest

SQLite, originals, backups, and mirror files are not encrypted by the application. Use Windows account protection and encrypted storage locations. Do not store backups on unencrypted removable media.

### Dependency and release integrity

Runtime requirements use minimum versions rather than a lockfile. Release builds should pin and review dependencies, verify downloaded AI/runtime artifacts, and publish checksums for installer/build outputs.

## 6. Safe operating practices

- Keep Windows, Python, pywebview, PyMuPDF, and llama.cpp updated through trusted sources.
- Protect the Windows account and enable full-disk encryption where available.
- Keep backups in an encrypted location separate from the primary machine.
- Do not commit `health.db`, `medical_files/`, `user_data/`, AI logs, API keys, or generated artifacts.
- Prefer local AI for sensitive material unless cloud use is intentional and understood.
- Verify the original document before treating a transcription or canonical row as clinically useful.
- Treat imported ZIPs and mirror folders as untrusted until inspected.
- Close the application before manually moving, restoring, or copying the live database.

## 7. Hardening backlog

The following changes are appropriate before any remote or multi-user deployment:

1. Move API keys to Windows Credential Manager/DPAPI or another OS secret store.
2. Add encrypted-vault or encrypted-backup support.
3. Pin dependencies and verify release artifacts.
4. Add explicit user policy/confirmation controls for cloud health-data egress.
5. Add a real-browser end-to-end security suite in addition to the current static/API contracts.
