# Project documentation

This directory is the maintainer-facing documentation set for Family Health Hub. It describes the behavior implemented by the current source tree, not an aspirational future architecture.

## Documentation map

| Document | Audience | Purpose |
|---|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Maintainers, reviewers | Runtime topology, module boundaries, data flow, concurrency, and extension points |
| [../AI_CLINICAL_STATE_V5.md](../AI_CLINICAL_STATE_V5.md) | Maintainers, release reviewers | Schema-v5 clinical-state engine, semantic AI mutations, migration, reconciliation, and preservation rules |
| [FUNCTIONAL_SPEC.md](FUNCTIONAL_SPEC.md) | Product owners, maintainers, testers | User concepts, workflows, state machines, provenance, and behavioral rules |
| [DATA_MODEL.md](DATA_MODEL.md) | Backend maintainers, data curators | SQLite tables, relationships, FTS, migrations, and data-integrity rules |
| [API.md](API.md) | Frontend/backend maintainers | Loopback HTTP endpoints, payload conventions, jobs, and error behavior |
| [OPERATIONS.md](OPERATIONS.md) | Users, support, release maintainers | Install, run, upgrade, AI setup, backup, restore, mirror, and troubleshooting |
| [CODEX_INTEGRATION.md](CODEX_INTEGRATION.md) | Users, support, maintainers | Codex App Server setup, auth, sandbox boundary, and troubleshooting |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Contributors | Local development, tests, safe fixtures, change workflow, and verification |
| [SECURITY.md](SECURITY.md) | Maintainers, privacy reviewers | Threat model, privacy boundaries, current controls, and hardening backlog |
| [TOOLS.md](TOOLS.md) | Operators, maintainers | Windows wrappers, maintenance utilities, backfill tools, and safe invocation |

## Source-of-truth rules

When documentation and implementation disagree, treat the following as the order of authority:

1. Safety-critical persistence and migration behavior in the source and tests.
2. The current API and UI behavior in `app.py` and `static/app.js`.
3. This documentation set.
4. Older preview/setup notes such as `README_SETUP.md`, `PATCH_UPGRADE.md`, and `ENHANCEMENT_IMPLEMENTATION.md`.

Disagreements should be corrected in the same change that changes behavior. Do not silently update a user-facing promise without adding or updating a regression test where practical.

## Terminology

- **Vault**: the directory rooted at `DATA_HOME` that contains the database and user files.
- **Source document**: the preserved original PDF, image, text, or other uploaded file.
- **Text source**: a representation derived from or attached to a source document.
- **Proposal**: an extracted or manually created candidate fact stored in `extraction_proposals`.
- **Canonical record**: a row in a domain table such as `medications`, `tests`, or `conditions`.
- **Provenance**: source-document and text-source references plus verification labels.
- **Research session**: a persisted conversation scoped to selected people and retrieved vault evidence.

## Documentation maintenance

Update the relevant document when you change:

- a route, request field, response shape, or status code;
- a database table, migration, foreign key, index, or lifecycle state;
- a user workflow or safety invariant;
- installation, packaging, AI-provider, backup, or restore behavior;
- a test command or supported Python/dependency version.

Prefer short executable examples and link to the source file that implements the behavior. State explicitly when a behavior is a current limitation or a deliberate preview trade-off.
