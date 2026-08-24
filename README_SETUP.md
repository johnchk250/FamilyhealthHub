# Family Health Hub 2.3 — Windows Setup & Use

Maintainer and contributor documentation is in [docs/README.md](docs/README.md). Start with [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the system design and [docs/FUNCTIONAL_SPEC.md](docs/FUNCTIONAL_SPEC.md) for current behavior.

This build converts the original localhost/browser prototype into a **desktop-window application** with a private local vault and an optional **fully local AI** layer.

## What is included

- Desktop application window using `pywebview` — normal use does not require an open Command Prompt or a browser tab.
- Health vault stored outside the application code under `%LOCALAPPDATA%\FamilyHealthHub`.
- SQLite health database, document vault, backups, generated artifacts, and AI logs.
- People and biological/family relationships.
- Original-document preservation with SHA-256 hashes.
- Multiple text representations per document:
  - embedded/native text,
  - local vision transcription,
  - manually pasted transcription,
  - external-AI transcription,
  - clinic-provided transcription,
  - interpreted/structured companion text.
- A preferred transcription can be selected without replacing the original document.
- AI extraction creates review proposals. High-confidence, source-quote-verified facts may be auto-promoted; amber/red facts remain proposals for review.
- Unreadable/uncertain medication names are blocked from automatic acceptance.
- Local `Ask Health Hub` workspace for multi-person comparison, summaries, clinician briefs, handoff packets, and JSON datasets.
- Provenance categories keep documented information separate from user-entered and AI-derived information.
- Built-in ZIP backup of the SQLite database + original document vault.

> This is a personal information-management/research workspace, not a diagnostic system. Its AI prompts are deliberately configured to organize and summarize records, surface possible documented overlaps, preserve uncertainty, and avoid diagnostic/genetic claims.

---

## 1. Install the desktop app

1. Extract the whole `FamilyHealthHub_v2` folder somewhere on Windows.
2. Double-click **`INSTALL.cmd`**.
3. The installer will:
   - locate or install Python 3.12,
   - create a private Python environment for the app,
   - install the required desktop/document libraries,
   - initialize/upgrade the vault,
   - create **Family Health Hub** shortcuts on the Desktop and Start Menu.
4. After installation, launch **Family Health Hub** from the shortcut. Normal launches use `pythonw.exe`, so no persistent console window is shown.

Application code is installed to:

`%LOCALAPPDATA%\Programs\FamilyHealthHub`

Private user data is stored separately at:

`%LOCALAPPDATA%\FamilyHealthHub`

Updating/replacing application code therefore does not require keeping the database beside the program files.

### Upgrading an existing Family Health Hub vault to 2.3

Close the app and run this package's **`INSTALL.cmd`**. The installer replaces only application code. Before the current schema v7 migration is applied, the upgrader creates a one-time SQLite copy under `%LOCALAPPDATA%\FamilyHealthHub\backups`, then performs additive migrations and conservative reconciliation that preserve existing records and IDs. `PATCH_UPGRADE.md` documents the earlier v6 upgrade; current schema details are in `docs/DATA_MODEL.md` and `docs/OPERATIONS.md`.

---

## 2. If you have an existing v1 vault

Install v2 first, close Family Health Hub, then double-click **`IMPORT_FROM_V1.cmd`**.

Paste the path to your old v1 project folder — the folder that contains both:

- `data\health.db`
- `medical_files\`

The importer:

1. makes a safety copy of any current v2 database,
2. copies the v1 database and documents,
3. upgrades the schema in-place for v2,
4. leaves the old v1 folder untouched.

Open the app and verify your people/documents before archiving the old installation.

---

## 3. Install the compact local AI

AI is optional; the health-record app works without it.

For your 16 GB Core Ultra laptop, the supplied compact preset uses models sequentially so they do not need to remain loaded together:

- **MiniCPM5-1B Q4_K_M** — organizer, extraction-to-JSON, summarizer, record-query response generation.
- **MiniCPM-V 4.6 Q4_K_M** — difficult image/prescription transcription.

To install them:

1. Close Family Health Hub if it is open.
2. Double-click **`SETUP_AI_COMPACT.cmd`**.
3. The script installs `llama.cpp` through WinGet if necessary.
4. It starts each model once so `llama.cpp` downloads/caches the model files.
5. When both models report ready, the script enables the compact AI preset in Family Health Hub.

The first AI setup needs internet access to download software/model weights. After the runtime and models are present, ordinary inference is performed on your PC through local loopback servers (`127.0.0.1`).

If a model download is interrupted, rerun `SETUP_AI_COMPACT.cmd`; the runtime/cache will normally reuse already downloaded data where possible.

If WinGet reports `InternetOpenUrl() failed` or error `0x80072F78` while installing `llama.cpp`, the Windows HTTP client cannot retrieve the GitHub release asset on that network. Download either the official Vulkan x64 or CPU x64 ZIP using a browser, then enter its path when the setup script asks for it or place it beside `SETUP_AI_COMPACT.cmd` as `llama.cpp.zip` and run the script again. The setup copies the portable runtime under `%LOCALAPPDATA%\FamilyHealthHub\llama.cpp` and adds it to the current user's PATH.

### Stronger optional text model

If MiniCPM5-1B is too weak for a difficult cross-person synthesis, open **Settings → Local AI** and choose the **Balanced 4B** preset. The preset points to `Qwen/Qwen3-4B-GGUF:Q4_K_M` while retaining MiniCPM-V for vision. Starting that model for the first time causes `llama.cpp` to download it.

Use Compact for routine organization/extraction first; escalate to 4B only when the output quality justifies the extra disk/RAM/time.

---

## 4. Recommended document-ingestion workflow

### Printed PDF/report with selectable text

1. Open **Inbox**.
2. Select the person, date and document type.
3. Add the original PDF.
4. Upload it.
5. Open the document and choose **Extract native text**.
6. Choose **Extract structured data**.
7. Review any remaining proposed conditions, medications, tests, visits, timeline events and tasks.
8. Accept only the items you verified; also spot-check any high-confidence facts saved automatically.

Native text parsing should be preferred over OCR whenever the document already contains usable text.

### Scanned report / prescription image

1. Upload the **original** image/PDF first.
2. Run **Vision transcription**.
3. Inspect the result — `[unclear]` is intentional and should not be guessed away.
4. If the transcription is good enough, make it preferred and run **Structured extraction**.
5. Review remaining proposals before accepting them. High-confidence source-verified facts may already be saved automatically.

### Very difficult Bangladeshi handwriting

Do not force the local model to guess.

During upload — or later from the document page — attach a **Companion transcription**. You can paste text produced manually, by a clinic, or by another AI/model.

Recommended settings when you had a frontier model transcribe it:

- Type: **Literal transcription** if it attempts to reproduce exactly what is visible.
- Origin: **External AI**.
- Provider/model: optional (for example, model name, or leave blank).
- Preferred: **Yes** if you trust this transcription more than the local OCR/VLM.

The app keeps all of these linked together:

`Original prescription → companion transcription(s) → local transcription → extraction proposals → accepted health facts`

The original image/PDF is never replaced by the text transcription.

If local and companion transcriptions disagree, structured extraction is instructed to create a conflict instead of silently deciding which medicine/dose is correct.

---

## 5. People and family relationships

Go to **People** and add each person whose records you maintain.

Then add relationships such as:

- biological father,
- biological mother,
- sibling,
- child,
- spouse/other relative.

The relationship graph is what allows the research workspace to perform scoped comparisons without mixing everybody's records indiscriminately.

---

## 6. Ask Health Hub

Open **Ask Health Hub**.

1. Select one or more people whose records may be searched.
2. Ask a records-oriented question, for example:

   `Compare my cardiovascular history with my father's. List documented overlaps and differences that may be worth showing a doctor. Do not diagnose or claim inheritance.`

3. Choose an output format:
   - Answer
   - Clinician brief
   - Dataset (JSON; can be downloaded as CSV from the UI)
   - AI/frontier handoff

The app builds a context from structured records plus local full-text search. The model is instructed to distinguish source evidence from possible relationships and missing information.

For important medical decisions, open the cited/source records and verify the information against the original documents.

---

## 7. Generated datasets and handoff packets

Use the AI workspace for requests such as:

- `Create a chronological dataset of Dad's creatinine/eGFR results and nearby medications.`
- `Prepare a two-page history to take to a cardiologist.`
- `List all medication changes after hospital admissions.`
- `Compare documented hypertension/lipid history between me and my father.`

You can save generated artifacts inside Family Health Hub. A handoff artifact is useful when you deliberately want to copy only a scoped evidence packet into a frontier AI or give it to a human reviewer instead of sharing the entire vault.

---

## 8. Evidence / provenance rules

The v2 design keeps these concepts separate:

- **documented** — backed by an original source document.
- **user_asserted** — entered/confirmed by the user but not directly extracted from a source.
- **ai_derived** — generated comparison, summary, relationship or interpretation.
- **unverified** — machine/external extraction that has not yet been sufficiently reviewed.

A transcription can help create a documented record only because it remains linked back to the original document and is presented for review. It is not treated as a replacement for the original evidence.

---

## 9. Backups

Use **Settings → Backup now** regularly.

A backup ZIP contains:

- a consistent SQLite database backup,
- the medical-document vault.

Backups are written under:

`%LOCALAPPDATA%\FamilyHealthHub\backups`

For resilience, periodically copy backup ZIPs to another encrypted drive/location you control.

---

## 10. AI troubleshooting

### “llama.cpp not installed”

Run `SETUP_AI_COMPACT.cmd` again. The app itself does not require llama.cpp when AI is disabled.

### Runtime test fails immediately after installing llama.cpp

Close/reopen the AI setup script so Windows refreshes WinGet command links, then rerun it.

### AI is slow

Your 16 GB laptop is intentionally configured for compact models. Keep the compact preset and an 8K context. Close very memory-heavy applications while processing difficult image documents.

### Vision transcription is poor

For genuinely illegible handwriting, attach a companion transcription. This is a supported primary workflow, not a failure mode.

### AI invents/guesses a medicine

Use **Edit** on the proposal to correct its fields or assigned person, then choose **Save correction** or **Save and accept**. The original AI payload remains available under **Correction history**, and corrected accepted records remain linked to the source document. Rejected proposals stay in the review history and can be reopened. Add a companion literal transcription as well when the source transcription itself is wrong.

---

## 11. Developer / packaged release options (Windows EXE / Android APK)

The normal installer is already desktop-like because it launches `pythonw.exe` + pywebview without a console.

If you want to build standalone redistributable releases, run **`BUILD_RELEASE.bat`** on Windows. It lets you build:
- **Windows Standalone Executable (.exe)**: creates a windowed PyInstaller build under `dist\FamilyHealthHub\FamilyHealthHub.exe`.
- **Android Release APK (.apk)**: packages the release APK with automated SDK and Java environment discovery.

The local data vault remains outside the executable.

---

## Current preview limitations

This build intentionally prioritizes a safe architecture over pretending every workflow is production-complete:

- The vision reader is a compact general VLM, not a clinically validated handwriting OCR system.
- There is no automatic diagnosis and no genetic-risk engine.
- Amber/red AI proposals require review; high-confidence source-verified facts may be auto-promoted.
- Authentication/cloud sync are not included in this local-first preview.
- The database is local SQLite and is not yet an encrypted SQLCipher vault.
- Mobile sync and hosted multi-device access would be a later platform phase.

These boundaries are deliberate. They keep the source record trustworthy while the local AI does the cumbersome organization work.
