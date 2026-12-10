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

### M2. Upload and labeling
- Transcript parsing for JSON, CSV and pasted text (`docs/UPLOAD_FORMATS.md`).
- The PHI check, with redaction markers. The save route runs it again and refuses a save with findings (409) until the uploader redacts or confirms that the text is synthetic or de-identified. The conversation records the choice.
- Upload routes: parse (stores nothing), check, save. An upload stores a consent record with the uploader's statement.
- Conversation list and detail for labelers, in the public schema. Titles and user turns are masked for model names as well.
- Label routes with the direction rule for two-sided categories and labels that point to one or two turns.
- Category proposals, the admin queue, the draft version, publishing, discarding, and the YAML export of a version.
- Admin conversation view with model identity, every label and every review.

## Tested

171 tests pass (`make test`): open login accepts any non-empty credentials and rejects empty ones; production refuses to start in open login mode; session cookie; role checks; taxonomy loading, validation and versioning; direction required on two-sided categories, in the label rules and through the API; seed data coverage; transcript parsing for the three formats; the PHI check for each kind, its allowed values, redaction and one recorded limit; upload save rules; label routes; proposals, the draft version and publishing; model identity absent from the contract and from labeling responses; the repo scan; migrations match the models; `openapi.json` matches the app.

## Left

- M3: provider adapters, rotation, safety layer in the chat path, consent enforcement, streaming.
- M4: review queue, grading form, agreement statistics.
- M5: results, export, token-protected export route, `EXPORT_FORMAT.md`.
- `docs/REPORT.md`.
