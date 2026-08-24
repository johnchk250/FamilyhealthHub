# Operations and runbook

## 1. Supported deployment model

The supported deployment is a per-Windows-user installation:

- application code: `%LOCALAPPDATA%\Programs\FamilyHealthHub`;
- private vault: `%LOCALAPPDATA%\FamilyHealthHub`;
- launcher: a Desktop/Start Menu shortcut targeting the environment’s `pythonw.exe` and `desktop.py`.

The vault is deliberately outside the application directory so application upgrades do not replace user data.

## 2. Install from the package

Run `INSTALL.cmd` as the intended Windows user. The installer:

1. locates or installs Python 3.12/3.13;
2. copies application files to the per-user program directory;
3. creates `.venv`;
4. installs `requirements.txt`;
5. initializes/upgrades the vault;
6. creates shortcuts;
7. optionally launches the application.

The installer excludes build directories, virtual environments, `user_data`, and Python cache directories from the copied application payload.

## 3. Run from source

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py
```

For direct browser mode:

```powershell
.\.venv\Scripts\python.exe app.py
```

The desktop shell chooses a random loopback port. The direct server uses `HEALTHHUB_PORT` when set and otherwise defaults to `8765`.

## 4. Storage configuration

`storage.py` resolves the vault in this order:

1. `FHH_DATA_HOME`, if set;
2. `FHH_PORTABLE=1` → `user_data` beside the source tree;
3. Windows `%LOCALAPPDATA%\FamilyHealthHub`;
4. platform-specific application-support paths on macOS/Linux.

For isolated work:

```powershell
$env:FHH_DATA_HOME = Join-Path $env:TEMP ("FamilyHealthHub-" + $PID)
python desktop.py
```

Never point a test or migration fixture at the real vault.

## 5. Local AI setup

AI is optional. The non-AI application supports manual records, document storage, browsing, and backup/restore.

Run `SETUP_AI_COMPACT.cmd` to install or locate llama.cpp and prefetch the compact text and vision models. The script configures the active provider in the installed vault.

### Local runtime behavior

- text defaults to `127.0.0.1:11500`;
- vision defaults to `127.0.0.1:11501`;
- the application starts only the model it needs when `auto_start` is enabled;
- switching between text and vision may stop the other managed process to reduce memory pressure;
- runtime logs are written under `AI_LOGS`;
- the AI manager only starts processes it owns.

### Cloud providers

Providers use an OpenAI-compatible chat-completions contract. The configured base URL, model, backend, and API key are stored in SQLite. Selecting a cloud provider can transmit selected record context and source passages outside the machine.

Before enabling a cloud provider:

- verify the provider, endpoint, model, and account;
- understand the provider’s retention and training policy;
- avoid sending records that are outside the intended scope;
- prefer local mode for private or uncertain material.

### Codex App Server

The Settings → AI Providers & Models page includes **Codex · ChatGPT usage**. This provider invokes the documented local `codex app-server` protocol over stdio JSONL; the desktop Codex UI is not used as an HTTP endpoint and its cookies are not scraped.

The provider uses ChatGPT-managed Codex authentication when the same Windows user is signed in. It is inactive by default when added during an upgrade. Activate it, then run **Test Text** (and **Test Vision** if needed). If the installed desktop package does not expose a callable `codex` command, install the Codex CLI or set `FHH_CODEX_COMMAND` to its full executable path before launching Family Health Hub.

Family Health Hub sends only the retrieved request context and source images needed for the current turn. The bridge asks for read-only/no-network execution in a temporary directory and rejects tool or approval requests. Codex still processes the selected health context according to the active account/provider policy, so treat activation as an external AI data-egress decision.

See [CODEX_INTEGRATION.md](CODEX_INTEGRATION.md) for setup and failure messages.

## 6. Normal user workflows

The recommended sequence is:

1. add people and explicit relationships;
2. upload the original document;
3. add a companion transcription for genuinely difficult handwriting;
4. extract native text when the document already contains selectable text;
5. use vision transcription only when necessary;
6. run structured extraction or unified analysis;
7. inspect source quotes, patient attribution, reliability, and conflicts;
8. correct, accept, reject, or resolve proposals;
9. verify canonical records against the original;
10. create a backup after meaningful changes.

See [FUNCTIONAL_SPEC.md](FUNCTIONAL_SPEC.md) for the behavior of each step.

## 7. Backup runbook

### Create and verify

Use Settings → Vault & Backups → Create Vault Backup, or call the backup API through the UI. The generated ZIP contains `manifest.json`, `health.db`, and `medical_files/`.

After creating an important backup:

1. inspect it in the UI;
2. run integrity verification;
3. copy it to another encrypted location;
4. periodically perform a test restore into an isolated vault.

### Restore

Before restoring:

1. close active extraction/AI work;
2. create or confirm a recent backup of the live vault;
3. inspect and verify the target archive;
4. confirm that the archive is the intended version.

The restore operation creates a pre-restore safety snapshot automatically. Do not delete that snapshot until the restored vault has been checked.

Restore does not merge two vaults. It replaces the live database content and copies archived medical files into the live medical directory.

Files already present in the live medical directory but absent from the archive are not automatically removed; inspect the restored vault before any cleanup.

## 8. Folder mirror runbook

The mirror is a folder-level copy, not a Family Health Hub server or synchronization protocol. It is compatible with a local folder managed by Google Drive, OneDrive, Dropbox, or similar software.

Recommended operation:

1. choose a dedicated mirror folder;
2. configure the path in Settings;
3. run a manual sync and inspect the result;
4. enable auto-sync only after confirming the path and permissions;
5. retain the historical revisions and periodically test restore.

The service keeps up to three database revisions. It does not delete stale medical files from the mirror during normal incremental sync, so the mirror can contain files no longer present in the live vault.

## 9. Upgrades and migrations

### Normal application upgrade

Run `INSTALL.cmd` with the application closed. It replaces code under the program directory and leaves the vault directory in place.

The application automatically keeps the five newest managed backup files in the vault's `backups` folder. This includes full ZIP backups and pre-schema migration snapshots; older copies are removed after backup creation and during startup. Keep an additional exported copy elsewhere if you need longer-term history.

### Schema upgrade

On the first startup that detects an older schema, `init_db.initialize()` creates a `pre_schema_v7_<timestamp>_health.db` copy before additive migration. Existing IDs and rows should be preserved.

After upgrading:

- inspect Settings → Backups;
- verify several people, documents, medications, tests, and actions;
- confirm the schema version is `7` in system status;
- keep the pre-upgrade database until validation is complete.

### Rollback

If a migration fails or you need to return to the previous database state:

1. Close Family Health Hub.
2. Restore the previous application source/binary if applicable.
3. In `%LOCALAPPDATA%\FamilyHealthHub`, copy the automatically created `backups\pre_schema_v7_<timestamp>_health.db` over `health.db`.
4. Keep the newer DB copy separately until you have confirmed the rollback.

### v1 import

Install v2/2.1 first, close the app, and run `IMPORT_FROM_V1.cmd`. The importer expects a v1 folder containing `data/health.db` and `medical_files/`. It copies data and leaves the old folder untouched.

## 10. Troubleshooting

### Application opens a browser instead of a desktop window

pywebview is missing or failed to load. Reinstall `requirements.txt`. Browser fallback is intentional and still uses the local server.

### AI reports that llama.cpp is not installed

Run `SETUP_AI_COMPACT.cmd`, restart the shell after installation, and test the runtime from Settings. Confirm `llama-server.exe`/`llama.exe` is visible on PATH.

### Vision transcription is poor

Keep the original, add a literal companion transcription, mark the trusted source preferred, and extract from that text. Do not force the model to guess unreadable handwriting.

### Extraction is slow or fails on a local GPU

Use the compact preset, reduce other memory-heavy applications, restart the local runtime, or switch to a CPU backend. Check `AI_LOGS` for llama.cpp errors.

### A backup cannot be restored

Inspect and verify the archive first. Confirm it contains `health.db` and a valid manifest/integrity check. Preserve the live vault and safety snapshot while investigating.

### Database is locked

Stop overlapping extraction, restore, mirror, and maintenance operations. Ensure only one application instance is writing the vault. Retry after the active operation finishes.

## 11. Packaging standalone releases (Windows EXE / Android APK)

`BUILD_RELEASE.bat` provides a release packaging menu for Windows and Android:
- **Windows Release (`.exe`)**: invokes `Build-Windows-Release.ps1` to produce a PyInstaller build under `dist\FamilyHealthHub\FamilyHealthHub.exe`.
- **Android Release (`.apk`)**: invokes `Build-APK-Release.ps1` to auto-discover Android SDK and Java JDK/JBR environments and package the release APK.

The executable/app still expects user data outside the bundle. Build output is not the recommended day-to-day installation path for desktop users; use `INSTALL.cmd` for normal installations.

## 12. Operational safety rules

- Back up before migration, restore, curation, or bulk cleanup.
- Use copied/temporary data for testing and demonstrations.
- Never paste API keys into source files or commit them.
- Treat cloud-provider activation as a data-export decision.
- Do not manually edit `health.db` while the app is running.
- Verify a restored vault before deleting safety snapshots.
