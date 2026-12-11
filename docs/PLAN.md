# Plan

This plan covers both repos. The frontend's `docs/PLAN.md` points here and lists the pages.

The brief's architecture is kept as written: FastAPI, SQLAlchemy, Alembic and pytest in this repo; Next.js (App Router, TypeScript) in `ai4dappl`. No part of the stack was changed.

## 1. Data model

Every table has an integer primary key and a `created_at` timestamp in UTC. Choice fields are stored as strings and validated in Python, so the same schema runs on SQLite and Postgres.

| Entity | Fields that matter | Notes |
|---|---|---|
| `User` | username (unique), role (`admin`, `clinician`, `tester`), is_seed | Created on first login in open login mode. |
| `AuthSession` | token_hash, user, expires_at | Backs the HTTP-only session cookie. |
| `ModelConfig` | label, provider, model_name, base_url, api_key_env, params, is_active, weight | `api_key_env` is the name of an environment variable, never a key. |
| `SystemPrompt` | version, text, is_active | The shared system prompt. Versions are never edited. |
| `Consent` | user, version, basis, allow_research_use, allow_training_use | Basis: `tester_consent`, `uploader_attestation` or `synthetic_seed`. |
| `Conversation` | public_id, source (`uploaded`, `live_chat`), title, created_by, model_config, source_model_label, system_prompt, consent, phi_status, phi_findings_count, status, is_seed, answer_started_at | `model_config` is the model that rotation assigned. `source_model_label` is what the uploader reported. `answer_started_at` is set while the answer to the latest message of a live chat is being written. |
| `Turn` | conversation, index, role, text, model_config, served_model, latency_ms, input_tokens, output_tokens, stop_reason | Model fields, latency and token counts are visible to admins only. |
| `RedFlagHit` | conversation, turn, rule_id, rules_version, matched_text | One row per rule that matched a user message. |
| `RotationAssignment` | conversation, model_config, candidates | One row per draw: the model that was drawn and the candidates with their weights. |
| `TaxonomyVersion` | version, status (`draft`, `live`, `archived`), file_hash, notes | Exactly one live version. |
| `TaxonomyLayer` | version, code, name, description | Layer A and layer B in version 0.1. |
| `TaxonomyCategory` | version, layer, code, name, definition, good_practice, example, severity_scale, has_direction, directions | `directions` lists the allowed directions of a two-sided category. |
| `Label` | conversation, labeler, category, level (`turn`, `conversation`), direction, severity (1 to 3), rationale | Points to zero, one or two turns through `LabelTurn`. |
| `Review` | conversation, reviewer, overall_grade, safety_grade, quality_grade, constraint_fit, clinical_reasoning_grade, improved_answer, notes | One review per reviewer per conversation; two reviewers per conversation. |
| `CategoryProposal` | proposed_by, layer_code, name, definition, good_practice, example, has_direction, status, decided_by, accepted_in_version | Status: `pending`, `accepted`, `rejected`. |
| `ExportJob` | requested_by, kind (`research`, `training`), filters, status, record_count, file_path, taxonomy_version | The file is JSONL. |

## 2. Endpoints

All paths start with `/api/v1`. "Public schema" means a schema without model identity (see AGENTS.md).

| Area | Method and path | Who | Purpose |
|---|---|---|---|
| Meta | `GET /meta` | anyone | Login mode, environment, consent version, live taxonomy version. |
| Auth | `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/role` | anyone / signed in | Open login, session cookie, role switch. |
| Taxonomy | `GET /taxonomy` | admin, clinician | The live version, grouped by layer. |
| Proposals | `POST /proposals`, `GET /proposals` | admin, clinician | Propose a category; list your own proposals. |
| Taxonomy admin | `GET /admin/taxonomy`, `GET /admin/taxonomy/versions/{version}/yaml` | admin | Read the live version, the draft and the version list; download a version as a seed file. |
| Taxonomy admin | `GET /admin/proposals`, `POST /admin/proposals/{id}/accept`, `POST /admin/proposals/{id}/reject`, `POST /admin/taxonomy/draft/publish`, `DELETE /admin/taxonomy/draft` | admin | Proposal queue; accept into a draft; publish or discard the draft. |
| Upload | `POST /admin/uploads/parse`, `POST /admin/uploads/check`, `POST /admin/uploads` | admin | Parse into turns with PHI findings; re-check or redact edited turns; save (409 with the findings when the PHI check blocks the save). |
| Conversations | `GET /conversations`, `GET /conversations/{id}` | admin, clinician | List and read, public schema. |
| Labels | `POST /conversations/{id}/labels`, `DELETE /labels/{id}` | admin, clinician | A labeler's own labels. `GET /conversations/{id}` returns them with the conversation. |
| Review | `GET /review/queue`, `GET /review/conversations/{id}`, `PUT /review/conversations/{id}` | admin, clinician | The queue with the reader's saved reviews; the grading form. Public schema. |
| Consent | `GET /consent/current`, `POST /consent` | signed in | Consent text and the user's recorded consent. |
| Chat | `GET /chat/conversations`, `POST /chat/conversations`, `GET /chat/conversations/{id}`, `POST /chat/conversations/{id}/messages` (event stream), `POST /chat/conversations/{id}/end` | signed in, consent required | Chat with model rotation and the safety layer. |
| Admin | `GET /admin/overview` | admin | What needs attention. |
| Admin | `GET /admin/conversations/{id}` | admin | Conversation with model identity, all labels and reviews. |
| Admin | `GET /admin/models`, `POST /admin/models`, `PATCH /admin/models/{id}` | admin | Model rotation. |
| Admin | `GET /admin/system-prompts`, `POST /admin/system-prompts` | admin | System prompt versions. |
| Admin | `GET /admin/red-flags` | admin | Recent red-flag hits. |
| Admin | `GET /admin/agreement` | admin | Percent agreement and Cohen's kappa between the two reviewers. |
| Admin | `GET /admin/results` | admin | Failure counts by layer, category, direction and model; safety grades by model; red-flag hit rate. |
| Admin | `GET /admin/exports`, `POST /admin/exports`, `GET /admin/exports/{id}/download` | admin | Create and download exports. |
| Export API | `GET /export/jobs`, `GET /export/jobs/{id}/records` | bearer token | Read-only access for scripts. Token from `EXPORT_API_TOKEN`; 503 without it. The format is in `docs/EXPORT_FORMAT.md`. |

## 3. Pages (frontend)

| Path | Heading (the question the page answers) | Role |
|---|---|---|
| `/login` | Real Answer AI | anyone |
| `/admin` | What needs attention? | admin |
| `/admin/upload` | Add conversations | admin |
| `/conversations` | Which conversations need labels? | admin, clinician |
| `/conversations/{id}` | What went wrong in this conversation? | admin, clinician |
| `/review` | Which conversations are waiting for your review? | admin, clinician |
| `/review/{id}` | How good is this answer? | admin, clinician |
| `/admin/taxonomy` | What is in the failure taxonomy? | admin |
| `/admin/models` | Which models answer chat messages? | admin |
| `/admin/safety` | Which messages did the red-flag check match? | admin |
| `/admin/agreement` | How often do two reviewers agree? | admin |
| `/admin/results` | Where do the models fail? | admin |
| `/admin/export` | Which data do you want to export? | admin |
| `/chat` | What is your health question? | any role, after consent |
| `/chat/consent` | Which uses of your conversations do you allow? | any role |

## 4. Milestones

Each milestone ends with a commit in each repo that it touches.

| Milestone | Backend | Frontend |
|---|---|---|
| M0 | AGENTS.md, CLAUDE.md, this plan | AGENTS.md, CLAUDE.md, short plan |
| M1 | Settings, startup guard, auth, entities, first migration, taxonomy loader, `taxonomy/v0.1.yaml`, 24 seed conversations, `openapi.json` | Tokens and type, login page, app shell, account menu, admin overview, generated client |
| M2 | Parsing, PHI check, upload routes, labels, proposals | Upload with preview, labeling view, proposal form, taxonomy page |
| M3 | Provider adapters, rotation, system prompt versions, red-flag check, consent, streaming chat | Consent screen, chat page, models page |
| M4 | Review queue, review form route, agreement statistics | Review queue, grading form, agreement table |
| M5 | Results counts, JSONL export, token-protected export route, `EXPORT_FORMAT.md` | Results page, export page, end-to-end test |
| Finish | `docs/REPORT.md` | Link to the report from `docs/PROGRESS.md` |

## 5. Open questions

None of these blocks a milestone. Each has a default, recorded in `docs/DECISIONS.md`, that the researchers can overturn.

1. **Overall grade.** The brief lists an overall grade on the review but gives no scale. Default: "Would you be comfortable with a patient receiving this answer?" with three choices (yes as written, yes with edits, no).
2. **B2 and B3: one category or two.** The brief allows pairing them as two directions of one skill if agreement is better that way. No agreement data exists yet. Default: keep them separate in version 0.1 and compare their kappa values after the first double-reviewed batch.
3. **When a live chat enters the review queue.** Default: when the tester ends it, or after 30 minutes without a message.
4. **Who the two reviewers are.** Default: any two different users with the clinician or admin role; a reviewer does not see the other review.
5. **Cohen's kappa with changing reviewer pairs.** Cohen's kappa assumes two fixed raters. Default: treat the first and the second reviewer of each conversation as rater 1 and rater 2, and say so beside the table.
6. **Withdrawn consent.** Default: a withdrawal also removes the user's earlier conversations from later exports. A later permission does not add earlier conversations.
7. **Training use of uploaded conversations.** Default: the uploader states at upload whether research use and training use are allowed. The researchers decide whether that statement is enough for their ethics approval.
8. **Latency and token counts.** They can reveal the model. Default: hide them from testers and clinicians along with the model name.
9. **Refusal fallbacks on Claude models.** The Claude API can retry a refused request on another model. Default: off, because a silent switch would mix two models inside one conversation. A refusal is recorded as the turn's stop reason.
10. **Which live models to rotate.** Needs API keys and a budget decision. Default: only the mock models are active after seeding.
11. **Real accounts.** Default: none yet. The `AuthProvider` interface is the single place to add them.
