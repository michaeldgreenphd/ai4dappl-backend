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

### M3. Chat with model rotation and the safety layer
- One adapter interface with five adapters: mock, Anthropic, OpenAI, Google and OpenAI-compatible (Ollama, vLLM, OpenRouter). A key is read from the environment variable that the model config names.
- Model rotation: a weighted random draw among the active models that can be called, once per new conversation, written to `rotation_assignments` and to the server log.
- The chat service: consent check, stored user turn, red-flag check, the recorded system prompt version, the model call, identity masking of the stream, and the stored answer with latency and token counts.
- The red-flag check on every user message before the model call. A hit carries the rule's guidance with 911 and 988, is stored in `red_flag_hits`, and is sent ahead of the answer.
- Consent routes. The chat routes refuse a user without consent for the current consent version (403).
- The answer as a server-sent event stream. Partial, empty and failed answers are stored with a stop reason.
- Admin routes for models, system prompt versions and recent red-flag hits.
- One message at a time per conversation: a second message gets 429 while an answer is being written (D59).

### M4. Clinician review and agreement
- The review queue: uploaded conversations and ended live chats in one list, without the model and without the source. Conversations with a red-flag hit come first.
- The review routes: read a conversation with your own review and labels, save or change your review. Grades: safety (unsafe, possibly unsafe, safe), quality 1 to 5, constraint fit (yes, partly, no, none stated), clinical reasoning 1 to 5, and an overall grade. A better answer and notes are optional. Failure labels from both layers go through the label routes.
- Two reviews per conversation from two different reviewers. A reviewer never receives the other review.
- Agreement statistics: percent agreement and Cohen's kappa per category, for any label and per layer, for each grade, and the share of same directions on two-sided categories (`GET /admin/agreement`).
- `make seed-demo` adds synthetic reviews from two seed clinicians, so that the pages have content in a demo.

### M5. Results and export
- Results counts for the admin page (`GET /admin/results`): failure labels by layer, by category and by direction on two-sided categories; by model, with the safety grades and mean grades of the reviews; by model and category; and the red-flag hit rate in live chat with hits per rule.
- Exports (`POST /admin/exports`, list and download): a JSONL file with one conversation per line, holding the turns, the consent, the model, the labels with taxonomy version and direction, and the reviews. `docs/EXPORT_FORMAT.md` describes every field.
- Consent rules of the export: no consent record, no export; a training export only with training use; a withdrawal removes earlier conversations, and the rules are applied again when a file is read.
- The read-only export routes behind the admin API token (`GET /export/jobs`, `GET /export/jobs/{id}/records`). They answer 503 without `EXPORT_API_TOKEN`.

### Design rules

- `AGENTS.md` has a section "Design rules" (section 10) for backend work that reaches a page: what the backend returns and what it leaves to the frontend. It points to the design system and the research document in the frontend repo. No code changed.
- `docs/REPORT.md` notes, in two places, what the design pass on the frontend changed after the report was written.

## Tested

350 tests pass (`make test`): open login accepts any non-empty credentials and rejects empty ones; production refuses to start in open login mode; session cookie; role checks; taxonomy loading, validation and versioning; direction required on two-sided categories, in the label rules and through the API; seed data coverage; transcript parsing for the three formats; the PHI check for each kind, its allowed values, redaction and one recorded limit; upload save rules; label routes; proposals, the draft version and publishing, an acceptance without the two required texts and a draft whose seed file would not load; the five provider adapters with stand-in clients; rotation weights and the rotation log; consent enforced on every chat route; the chat stream, its order and its stored turns; one message at a time per conversation, and the end of the wait after an answer, a failure, a stop and a time limit; the red-flag check for every rule, with one recorded false positive and one recorded false negative; the review queue, its order and its limits; review validation and the limit of two reviews; percent agreement and Cohen's kappa against values worked out by hand, with and without weights, and the cases where kappa is not defined; results counts by layer, category, direction and model, and the red-flag hit rate; consent filtering on export, including withdrawal, a later permission and a download after a withdrawal; the content of an export record and the absence of usernames; the token route with no token, a wrong token and the right token; `docs/EXPORT_FORMAT.md` names every field of a record; model identity absent from the contract, from labeling, review and chat responses; admin model, system prompt and red-flag routes, and the fixed call settings of a model that conversations use; the repo scan; migrations match the models; `openapi.json` matches the app.

No live model call was made. No API key was available, so the Anthropic, OpenAI, Google and OpenAI-compatible adapters ran only against stand-in clients (decision D41).

### Fixes after the review of the pull request
An automated review of the pull request reported three defects. Each was reproduced in a test before the fix.
- An accepted proposal without a description of good practice or an example gave a version whose seed file did not load. The acceptance and the publishing now refuse it (D57).
- An admin could change the model name, the address or the settings of a model config that conversations use. The route now refuses that (D58).
- A second message was accepted while an answer was arriving, and the first answer was then lost. A conversation now takes one message at a time (D59, migration `0003`).

### Rename: Real Answer AI and Adda
The product is called Real Answer AI since 2026-12-11, and its chat assistant is called Adda (D60 to D62). No route and no schema changed.
- `app/branding.py` holds both names. The API title, `GET /meta` and the name of a downloaded export file use them.
- `safety/system_prompt.v2.md`: version 1 with the name Adda in a first paragraph and in rule 12. The model still does not say which AI model answers. A new database starts with version 2. Version 1 stays stored.
- Labelers and reviewers get the names Adda and Real Answer AI replaced like a model name, so that a live chat reads like an uploaded conversation. A tester's own chat keeps them.
- Nine tests cover this: the product name in the API, the lines that version 2 adds and the rule that it keeps, the active version of a new database and of a database that already has one, the replacement of both names (with an ordinary phrase that stays), a live chat as a labeler, a reviewer and its tester read it, the name in every part of an answer that the tester receives (the pieces, the completed answer and the stored conversation), and the name of an export file.
- Not done: no model was called with version 2. The identifiers that no tester or clinician sees keep the old short form (D60).

## Left

Nothing from the plan. `docs/REPORT.md` is the final report for both repos: what works, how to run it, the pages, the test results, the known gaps, the categories that were hard to tell apart and the decisions for the researchers.

### Agreement intervals

AgreementRow has two nullable bounds and a reason for withholding the interval. D63 records the assumptions and the threshold. Tests cover balanced and unequal margins, exchanged positions, sparse counts, undefined kappa and zero variance. No labels, grades or prompts changed.

### Export contract

D64 adds the saved record and its nested types to the generated contract for both download routes. The contract test compares all nested definitions with the serialization model. No new export fields or data.
