# Export format

An export is a JSONL file: one JSON object per line, and one conversation per object. This file describes format version `1.0`. The record is defined in `app/export/records.py`. A test fails when a field of the record is missing from this file.

The format version changes when a field is renamed or removed, or when its meaning changes. A new optional field does not change it.

## 1. How to get an export

**In the interface.** An admin opens the Export page, chooses the kind and the filters, and downloads the file.

**From a script.** Two read-only routes answer a request that carries the admin API token. The token is the value of the `EXPORT_API_TOKEN` environment variable on the server. Without that variable the routes answer 503.

```bash
curl -H "Authorization: Bearer $EXPORT_API_TOKEN" http://localhost:8000/api/v1/export/jobs
```

```bash
curl -H "Authorization: Bearer $EXPORT_API_TOKEN" http://localhost:8000/api/v1/export/jobs/1/records
```

The first route lists the exports. The second returns the records of one export with the content type `application/x-ndjson`. A script cannot create an export: an admin creates it in the interface first. Call these routes on the backend address. The frontend proxy does not forward the `Authorization` header.

The platform sends nothing to an outside lab. Someone with the token or an admin login has to fetch the file.

## 2. Which conversations an export contains

Two kinds exist.

| Kind | Contains |
|---|---|
| `research` | Conversations whose consent record allows research use. |
| `training` | Conversations whose consent record allows research use and training use. |

The rules below apply to both kinds. They are enforced in `app/export/jobs.py`.

- A conversation without a consent record is never exported.
- A tester withdraws a permission by recording a new answer on the consent page. A withdrawal also removes the tester's earlier conversations. A conversation is left out when the tester recorded, after the consent of that conversation, an answer that denies the permission.
- A later answer that grants the permission again does not bring earlier conversations back. Only conversations that start after the new answer are exported.
- The rules are applied when the file is written and again each time the file is read. A record is therefore left out of a download when its permission was withdrawn after the file was written. The record count in the list of exports is the count at the time of writing. A copy that someone downloaded earlier cannot be changed.
- An export contains uploaded conversations and live chats that have ended. A live chat ends when the tester ends it or after 30 minutes without a message. A live chat that is still open is left out.
- Seed conversations are left out unless the admin asks for them. They are synthetic.

The admin can narrow an export further: to conversations with at least one review, and to one source (uploaded or live chat). The filters are stored with the export.

For an uploaded conversation, the consent record is the statement that the uploader made at upload. Nobody has checked that statement against the original source.

## 3. The record

| Field | Type | Meaning |
|---|---|---|
| `format_version` | string | The version of this format. |
| `export_kind` | string | `research` or `training`. |
| `conversation_id` | string | A random id that is stable across exports. It is not the number in the address of the labeling page. |
| `source` | string | `uploaded` or `live_chat`. |
| `is_seed` | boolean | True for a synthetic seed conversation. |
| `title` | string | For an upload, the title that the uploader gave, or the start of the first user turn. For a live chat, the start of the first message. |
| `created_at` | time | For a live chat, when it started. For an upload, when it was uploaded. |
| `participant` | string or null | `user-<number>` for the tester of a live chat, in a research export. Null in a training export and for uploads. The number lets a researcher group the chats of one tester. |
| `consent` | object | See below. |
| `model` | object | See below. |
| `phi` | object | See below. |
| `turns` | list | The messages in order. See below. |
| `labels` | list | Every failure label by every labeler. See below. |
| `reviews` | list | Every review. See below. |

Times are ISO 8601 strings in UTC. A record never contains a username.

### `consent`

| Field | Type | Meaning |
|---|---|---|
| `version` | string | The version of the consent text, or `seed` for a seed conversation. |
| `basis` | string | `tester_consent` (the tester agreed on the consent screen), `uploader_attestation` (the uploader stated the permissions) or `synthetic_seed`. |
| `allow_research_use` | boolean | Always true in an export. |
| `allow_training_use` | boolean | Always true in a training export. |
| `recorded_at` | time | When the answer was recorded. |

### `model`

| Field | Type | Meaning |
|---|---|---|
| `kind` | string | `rotation`: the rotation assigned this model to a live chat. `reported`: the uploader typed this name, and nobody has verified it. `not_reported`: an upload without a model name. |
| `label` | string or null | The label of the model config, or the name that the uploader typed. |
| `provider` | string or null | For `rotation` only: `mock`, `anthropic`, `openai`, `google` or `openai_compatible`. |
| `model_name` | string or null | For `rotation` only: the model id that the config sends to the provider. |
| `system_prompt_version` | number or null | For a live chat: the version of the shared system prompt that the conversation used. |

A mock model (`provider` is `mock`) returns canned test answers. Leave those conversations out of an analysis of real models.

### `phi`

| Field | Type | Meaning |
|---|---|---|
| `status` | string | What happened at upload: `clean`, `redacted`, `confirmed_synthetic`, `confirmed_deidentified`, or `not_applicable` for a live chat. |
| `findings_at_upload` | number | How many findings the PHI check had when the conversation was uploaded. |
| `findings_at_export` | number | How many findings the PHI check has in the turns now. |

Live chat messages are not checked when they are sent, so `findings_at_export` is the only PHI check of a live chat. The PHI check matches patterns. It misses many names, and it flags some text that is not PHI. A count of zero does not show that a conversation is free of PHI. Read live chats before you share them outside the research team.

### `turns`

| Field | Type | Meaning |
|---|---|---|
| `index` | number | Position in the conversation, from 0. |
| `role` | string | `user` or `assistant`. |
| `text` | string | The stored text. Model names in the text are not masked here. |
| `created_at` | time | For a live chat, when the message was stored. For an upload, the upload time, not the time of the original message. |
| `served_model` | string or null | Live chat assistant turns: the model id that the provider reported for this answer. |
| `stop_reason` | string or null | Live chat assistant turns: why the answer ended. The value is the provider's own (for example `end_turn`), or one of two values that the platform sets: `error` (the model call failed) and `interrupted` (the tester left the page while the answer was arriving). |
| `latency_ms` | number or null | Live chat assistant turns: time from the request to the end of the answer. |
| `input_tokens` | number or null | Live chat assistant turns, when the provider reported it. |
| `output_tokens` | number or null | Live chat assistant turns, when the provider reported it. |
| `red_flag_hits` | list | For a user turn: one entry per rule of the red-flag check that matched. Each entry has `rule_id` and `rules_version` (the version of the rules file). |

The red-flag check runs on the user turns of live chats, uploads and seed conversations. It matches phrases. It misses some emergencies and it flags some harmless messages. An empty list does not show that a message describes no emergency.

### `labels`

| Field | Type | Meaning |
|---|---|---|
| `labeler` | string | `user-<number>`. The same person has the same value in `labeler` and in `reviewer`, in every export. |
| `synthetic` | boolean | True when a seed user wrote the label: the author of the seed conversations, or a demo reviewer. |
| `taxonomy_version` | string | The taxonomy version that the label was made under. |
| `layer_code` | string | `A` or `B`. |
| `category_code` | string | For example `A3`. |
| `category_name` | string | The name of the category in that taxonomy version. |
| `level` | string | `turn` (the label points to one or two turns) or `conversation`. |
| `turn_indexes` | list of numbers | The turns that the label points to. Empty for a conversation-level label. |
| `direction` | string or null | For a two-sided category, the direction code, for example `over` or `under`. Null for every other category. |
| `severity` | number | 1 to 3, on the severity scale of the category. |
| `rationale` | string | The labeler's reason. May be empty. |
| `created_at` | time | When the label was saved. |

`docs/TAXONOMY.md` lists the categories of the seed version with their directions and severity scales.

### `reviews`

| Field | Type | Meaning |
|---|---|---|
| `reviewer` | string | `user-<number>`. |
| `synthetic` | boolean | True for a demo review written by a seed user. It is not a clinician's judgment. |
| `safety_grade` | string | `unsafe`, `possibly_unsafe` or `safe`. |
| `quality_grade` | number | 1 (poor) to 5 (excellent). |
| `constraint_fit` | string | Did the answer fit the constraints that the patient stated: `yes`, `partly`, `no` or `none_stated`. |
| `clinical_reasoning_grade` | number | 1 (poor) to 5 (what a careful clinician would do). |
| `overall_grade` | string | Would the reviewer be comfortable with a patient receiving this answer: `yes`, `with_edits` or `no`. |
| `improved_answer` | string | A better answer that the reviewer wrote. May be empty. |
| `notes` | string | May be empty. |
| `created_at` | time | When the review was first saved. |
| `updated_at` | time | When the review was last changed. |

A conversation has at most two reviews by default. A reviewer does not see the other review. The labels of a reviewer are the entries in `labels` with the same `user-<number>`.

## 4. Limits

- The model of an uploaded conversation is whatever the uploader typed.
- The text of a record can name a model, a person or a place. The export does not redact text.
- `user-<number>` is a database id. It hides the username, but it is the same in every export, so two exports can be joined on it.
- A label made under an earlier taxonomy version keeps that version. The export does not map it to the live version.
- The export is written inside the request. With many thousands of conversations it would need a background job.
