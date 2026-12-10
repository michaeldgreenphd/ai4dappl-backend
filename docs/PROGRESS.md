# Progress

## Built

### M0. Plan and ground rules
- `AGENTS.md`, `CLAUDE.md`, `docs/PLAN.md`.

### M1. Login, data model, taxonomy and seed data
- Settings from environment variables, and the startup guard: the app refuses to start with open login in production and prints the reason.
- Open login behind the `AuthProvider` interface; HTTP-only session cookie; role switch.
- All entities and the first Alembic migration.
- Taxonomy version 0.1 in `taxonomy/v0.1.yaml` (2 layers, 20 categories, 2 two-sided), the loader, and `docs/TAXONOMY.md` generated from the file.
- 24 synthetic seed conversations in `seed/conversations.yaml`, with the author's intended labels.
- Safety files: red-flag rules, shared system prompt version 1, consent text version 1.0.
- Routes: meta, auth, taxonomy (read), admin overview.
- `openapi.json`, the scan for keys and PHI patterns, pre-commit config, CI workflow.

## Tested

59 tests pass (`make test`): open login accepts any non-empty credentials and rejects empty ones; production refuses to start in open login mode; session cookie; role checks; taxonomy loading, validation and versioning; direction required on two-sided categories; label rules; seed data coverage; migrations match the models; `openapi.json` matches the app.

## Left

- M2: upload, PHI check, labeling routes, category proposals.
- M3: provider adapters, rotation, safety layer in the chat path, consent enforcement, streaming.
- M4: review queue, grading form, agreement statistics.
- M5: results, export, token-protected export route, `EXPORT_FORMAT.md`.
- `docs/REPORT.md`.
