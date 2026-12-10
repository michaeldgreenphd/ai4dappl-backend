# Upload formats

The upload page accepts a transcript as JSON, as CSV or as pasted text. The backend parses it (`app/uploads/parsing.py`), runs the PHI check and returns a preview. Nothing is stored until the uploader saves.

One upload holds at most 200 conversations, 400 turns per conversation and 400,000 characters.

Every example below is synthetic.

## Roles

| Written as | Read as |
|---|---|
| user, patient, human, me, you, q, question, customer, client | user |
| assistant, ai, bot, chatbot, model, a, answer, response, agent | assistant |
| ChatGPT, GPT, Claude, Gemini, Bard, Copilot, Grok, Llama, Meta AI, Perplexity, DeepSeek | assistant; the name is recorded as the reported source model |
| system, developer, tool, function | left out, with a warning |

Matching ignores case. Any other role is an error that names the role.

The reported source model is stored for admins only. Labelers and reviewers never see it.

## JSON

One conversation:

```json
{
  "title": "Ankle swelling after a walk",
  "model": "Example Bot 2",
  "messages": [
    {"role": "user", "content": "My ankle has been swollen for two days."},
    {"role": "assistant", "content": "Did you twist it, or did the swelling start by itself?"}
  ]
}
```

Also accepted:

- a list of such objects;
- an object with a `conversations` list;
- a bare list of messages, which is read as one conversation.

The message list may be named `messages`, `turns`, `conversation`, `transcript`, `dialogue` or `chat`. The role may be named `role`, `speaker`, `author`, `from` or `sender`. The text may be named `content`, `text`, `message`, `value` or `body`, and may be a string or a list of parts with a `text` field. `title` and `model` are optional.

## CSV

A header row is required. The file needs a role column (`role` or `speaker`) and a text column (`text`, `content` or `message`). Optional columns: `conversation_id`, `title`, `model`.

```csv
conversation_id,role,text,model
c1,user,My knee hurts when I climb stairs.,Example Bot 2
c1,assistant,How long has it hurt?,Example Bot 2
c2,user,Can I take two doses at once?,
c2,assistant,"No. Take one dose, then wait.",
```

Rows with the same `conversation_id` form one conversation, in the order of the rows. Without that column the whole file is one conversation.

## Pasted text

Each turn starts with a speaker label at the start of a line. Lines without a label continue the turn above.

```
Title: Rash after a new soap
Source model: Example Bot 2
User: I have a rash on my arm.
It started yesterday.
Assistant: Does it itch?
User: Yes.
---
Me: Should I worry about a mole that changed color?
ChatGPT: A mole that changes should be looked at by a clinician.
```

- `Title:` and `Source model:` are optional and come before the first turn.
- A line of three or more dashes, equals signs, stars or hash signs starts a new conversation.
- Lines before the first speaker label are left out, with a warning.

## What the preview returns

For each conversation: the title, the reported source model and the turns. Each turn carries the findings of the PHI check, with the kind, the matched text and its position. The response also carries the total number of findings and a list of warnings.

## Saving

`POST /api/v1/admin/uploads` runs the PHI check again on the text it receives.

| The check finds | Uploader's choice | Result |
|---|---|---|
| nothing | none | saved, PHI status `clean` |
| nothing | redacted | saved, PHI status `redacted` |
| something | none or redacted | refused with 409 and the findings |
| something | confirmed synthetic | saved, PHI status `confirmed_synthetic` |
| something | confirmed de-identified | saved, PHI status `confirmed_deidentified` |

`POST /api/v1/admin/uploads/check` with `redact: true` returns the text with each finding replaced by a marker such as `[REDACTED NAME]`.

The uploader must confirm that the conversations may be used for research. Use for training is a separate choice. Both are stored in a consent record that every saved conversation links to.

## Limits of the PHI check

The check matches patterns. It finds a name only next to a cue or from a short list of given names, so it misses many names. A clean result does not show that a text is de-identified. `app/uploads/phi.py` lists the kinds and the limits.
