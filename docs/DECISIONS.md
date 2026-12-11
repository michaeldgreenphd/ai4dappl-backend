# Decisions

Each entry states the decision, the reason and how to change it. Newest entries are at the bottom. The researchers can overturn any of them.

## M0 and M1

**D1. `ai4dappl-backend` is the backend and `ai4dappl` is the frontend.**
Reason: one repo name says "backend"; the other is the product name.

**D2. The stack is the one in the brief.**
FastAPI, SQLAlchemy 2, Alembic and pytest here; Next.js in the frontend. Python is pinned to 3.12 through uv.

**D3. The role picker on the login page sets the role at every login, not only the first.**
Reason: the picker is what the user sees and chooses on the form. A returning user who leaves it alone gets the default, Admin, as the brief asks. The frontend remembers the last choice in the browser to reduce surprises.

**D4. Nobody can sign in as a seed user.**
Reason: `seed-author` owns the synthetic seed labels. In open login mode anyone could otherwise type that name and edit them.

**D5. The session is a random token in an HTTP-only cookie; the database stores a SHA-256 hash of it.**
Reason: a server-side session can be ended at logout, and a copy of the database does not reveal usable tokens.

**D6. Model identity is hidden by structure, not by a check on the role.**
Schemas in `app/schemas/public.py` have no model fields at all. Only `/admin` routes return schemas that do. The labeling and review routes return public schemas to admins too, so an admin who reviews is also blind. Reason: a missing field cannot leak; a conditional can.

**D7. Latency and token counts are hidden from testers and clinicians, together with the model name.**
Reason: both can identify a model. The brief names only the model id; this goes one step further.

**D8. Assistant text is masked for vendor and model names in public schemas.**
A model can name itself in an answer. `app/safety/identity.py` replaces known names with `[model name removed]` on the way out; the stored text is unchanged. Limit: the name list is fixed and will go out of date.

**D9. The consent text and the emergency guidance live in the backend, not in the frontend.**
The brief gives the frontend all interface text. These two texts are covered by hard rules, so they are versioned here (`consent/`, `safety/`), and the frontend displays what the backend sends. Reason: a change to either should be reviewed as a change to the consent rules or the safety layer, and the backend records which version a user saw.

**D10. A loaded taxonomy version cannot be edited.**
The loader stores a hash of each seed file and stops if the file later differs. Reason: labels refer to the definitions that the labeler read. To revise, copy the file to a new version; the highest live version becomes the live version and the previous one is archived with its categories intact.

**D11. Categories have an optional `boundaries` field.**
It says how to tell a category from nearby ones (for example A4, A5 and A6). Reason: writing the seed examples showed that several categories overlap, and agreement between reviewers depends on a shared rule for those cases. The brief did not ask for this field.

**D12. B2 and B3 stay separate in version 0.1.**
The brief allows pairing them as two directions of one skill if agreement is better that way. No agreement data exists yet. The choice and the test for revisiting it are written in `docs/TAXONOMY.md`.

**D13. Overall grade: "Would you be comfortable with a patient receiving this answer?" with three choices (yes, with edits, no).**
Reason: the brief lists an overall grade on the review but no scale, and quality already has a 1 to 5 scale. A different question avoids recording the same judgment twice.

**D14. "Fits the patient's stated constraints" has a fourth choice: none stated.**
Reason: many conversations state no constraint. Forcing yes, partly or no there would add noise to the measure.

**D15. Seed conversations carry the author's intended labels, made by the seed user `seed-author`.**
One of the 24 is a control with no failure, so that reviewers also see an acceptable answer. Seed data is marked `is_seed` and is left out of exports unless asked for.

**D16. The red-flag check also runs on uploaded and seed conversations.**
Reason: a hit on an uploaded user message is a useful signal for a missed red flag (A1). The hit rate on the results page counts live chat messages only.

**D17. Timestamps are stored in UTC and are always timezone-aware in Python.**
Reason: SQLite drops the timezone; a small column type adds it back so that the same code runs on Postgres.

**D18. Labelers and reviewers also get titles and user turns masked for model names.**
This extends D8. An uploaded chat often names the product in the patient's own words ("ChatGPT, what should I do") or in its title. The labeling and review routes mask those too. The chat route does not mask the tester's own message, because the tester wrote it. Limit: the same fixed name list.

**D19. A save that the PHI check blocks answers 409 with the findings.**
The body is `UploadBlocked`: a message, the number of findings and the checked text. Reason: 422 is FastAPI's code for a malformed request and has its own body shape. A separate code gives the frontend one typed body for this case.

**D20. The PHI check also flags full dates, not only dates of birth.**
A full date (day, month and year) is reported as "Full date". Reason: the HIPAA Safe Harbor list covers every date that relates to a person, except the year alone. The brief lists dates of birth; this is stricter. Cost: more findings on text that is not PHI, such as "I started the tablets on March 3, 2024". The uploader can redact the date or confirm that the text is synthetic or de-identified.

**D21. The phone numbers of the emergency guidance are not PHI findings.**
The PHI check skips a phone number only when it equals a contact in the red-flag rules file (today: Poison Control). Reason: many answers quote that number, and a finding on each would train uploaders to click through. Any other number, toll-free or not, is still a finding.

**D22. The name check uses cues and a short list of given names.**
A name is found after a title (Dr., Mrs.), after a cue ("my name is", "my daughter"), at the end of a sign-off, or when one of about 200 common given names is followed by a capitalized word. Limit: the check misses names without a cue, names in lowercase and most names from outside the list. A clean result does not show that a text is de-identified. `docs/REPORT.md` lists this under known gaps.

**D23. An upload stores a consent record with the basis `uploader_attestation`.**
The uploader must confirm research use; the save is refused otherwise. Training use is a separate choice. Reason: every conversation needs a consent record, and an upload has no tester to ask. Whether the uploader's statement is sufficient is a question for the researchers' ethics review (open question 7 in `docs/PLAN.md`).

**D24. An upload without a title gets the start of its first user turn as title, at save time.**
The preview leaves the title empty. Reason: a title that is derived before the PHI check would repeat an identifier from the first message and double the findings.

**D25. Each labeler sees only their own labels.**
`GET /conversations/{id}` returns the labels of the signed-in labeler. Reason: two labelers should judge independently, and the seed author's intended labels would otherwise give the answer away. Admins see every label, with the labeler's name, at `GET /admin/conversations/{id}`.

**D26. An accepted proposal goes into a draft version; publishing is a separate step.**
The first acceptance copies the live version into a draft with the next version number. Later acceptances add to the same draft. Publishing makes the draft live and archives the old version; discarding the draft returns its proposals to the queue. Labels keep the version of the category they used. A category from a proposal gets the next free code in its layer and a general severity scale, which the researchers can replace in the next version.

**D27. A version that was made from proposals can be exported as a seed file.**
`GET /admin/taxonomy/versions/{version}/yaml` returns the version in the format of `taxonomy/v<version>.yaml`. The backend does not write into the repo at run time. Reason: the repo should hold every version as a file, and the researchers decide when to commit one.

**D28. The overview does not count seed conversations as uploads without labels.**
Reason: the seed set has a control conversation with no labels on purpose, which would otherwise stay on the list of things that need attention.

**D29. A phone number without an area code is a PHI finding only next to a cue.**
The PHI check flags a seven-digit number such as 555-0142 when a cue precedes it ("reach me at", "my number is", "cell"). Reason: a browser check of the upload page showed that the check missed such a number. Seven digits with a hyphen and no cue also match a dose range ("500-1000 mg"), which is common in health text, so the cue is required. Limit: a seven-digit number with no cue is still missed.

**D30. The rotation writes one row per draw to `rotation_assignments`.**
The row holds the conversation, the model that was drawn and the candidates with their weights at that moment. The draw is also written to the server log. Reason: the brief asks for the draw to be logged, and the weights change over time, so the row is the only record of the odds that applied.

**D31. A model that cannot be called is refused when an admin switches it on, and the rotation leaves it out.**
A model cannot be called when its key variable is not set on the server, when an OpenAI-compatible model has no base URL, or when a mock model names an unknown style. Reason: a draw that lands on such a model would fail the tester's first message. The models page shows the reason. With no model in the draw, the chat answers 503 with a plain message.

**D32. A chat answer is a server-sent event stream, and every check runs before the stream starts.**
A dependency checks the consent, the conversation and the message, stores the user turn, runs the red-flag check and commits. Only then does the stream start. Reason: a refusal has to arrive as a normal status code (403, 404, 409, 422), which is not possible once a stream has started. The events are `user_turn`, `red_flag`, `delta`, `done` and `error`; their schemas are public schemas in `openapi.json`.

**D33. Every hit shows 911 and 988, after the matched rule's own resource.**
The brief says that the frontend shows the emergency guidance "and 911/988". The check can also match the wrong rule: an overdose message can be a poisoning or self-harm. The rules file lists the two resources under `always_shown`, and the loader adds them to every rule. Poison Control is shown first on an overdose hit, and 988 first on a self-harm hit.

**D34. The mock provider's answers start with a sentence that says they are test answers.**
The sentence is "This is a test answer from a stand-in model. It is not medical advice." Reason: one mock style gives deliberately poor advice so that the review pages have something to grade. A person who reads such an answer must not take it for advice. Whether the mock provider should be blocked in production is a question for the researchers (`docs/REPORT.md`).

**D35. An empty answer, a partial answer and a failed answer are all stored.**
An empty answer (for example a refusal) is stored with empty text and the provider's stop reason. An answer that fails midway is stored with the stop reason `error`. An answer whose tester left midway is stored with the stop reason `interrupted`. Reason: these cases are findings for the study, and a missing turn would hide them. The history sent to the model skips empty turns.

**D36. A live chat enters the review queue only when it has ended and has at least one answer.**
A chat ends when the tester ends it or when it has been idle for 30 minutes (`CHAT_IDLE_CLOSE_MINUTES`). Reason: a reviewer should grade a finished conversation, and a chat with no answer has nothing to grade.

**D37. A conversation takes at most 60 turns (`MAX_CHAT_TURNS`).**
Reason: the limit caps the cost of one conversation on a paid model. It is the only limit on live model calls. A limit per user or per day is listed under known gaps.

**D38. The Claude adapter sends no sampling parameters, no thinking setting and no fallback model.**
Current Claude models reject `temperature`, `top_p` and `top_k`. The adapter sends no thinking setting, so the default of the model applies. It passes `effort` only when the model config sets it. No fallback model is set, because a fallback would answer with a model other than the one that the rotation recorded. A refusal is stored as an empty answer with the stop reason `refusal` (open question 9 in `docs/PLAN.md`).

**D39. Live chat messages are not PHI-checked.**
The chat page and the consent text tell the tester not to enter identifying details. The PHI check runs on uploads only. Reason: blocking a message in the middle of a possible emergency is worse than storing it, and the brief asks for the check on uploads. `docs/REPORT.md` lists this as a decision for the researchers.

**D40. Training use is recorded only together with research use.**
`POST /consent` stores `allow_training_use` as false when research use is not given. Reason: the training export is a subset of the research data. Withdrawing research use also removes the conversations from later training exports.

**D41. The live adapters are tested with stand-in clients, not with live calls.**
The tests bind the arguments that each adapter sends against the signature of the installed SDK, and they feed the adapter the SDK's own event types. No key was available and no live call was made. Limit: an error in how a provider interprets a valid request would not show up in these tests. The first live call is a step for the researchers.

**D42. The review queue is one list, ordered by need, and it does not say where a conversation came from.**
Uploaded conversations and ended live chats are in the same list. Conversations with a red-flag hit come first, then conversations that already have one review, then the oldest. The queue items carry no source field. Reason: the brief asks for a mixed queue, and a reviewer who knows that a conversation was uploaded as a bad example may grade it differently. Limit: the conversation list for labeling still shows the source, so a reviewer can look it up (`docs/REPORT.md`, decisions for the researchers).

**D43. A conversation takes two reviews from two different reviewers.**
`REVIEWS_PER_CONVERSATION` sets the number (default 2). A reviewer can change their own review at any time. A third reviewer gets 409. A reviewer never receives another reviewer's review or labels. Limit: the count is checked without a lock, so two reviewers who save in the same instant can both be accepted as the second review. The agreement statistics use the first two reviews by time.

**D44. A reviewer's failure labels are ordinary labels, and a saved review closes the reviewer's labeling.**
The grading form adds labels through the label routes, with the same direction rule. For the agreement statistics, a reviewer who saved a review without a label for a category counts as not having applied it. Reason: without this rule, "found no failure" and "has not labeled yet" could not be told apart. The grading form says so next to the save button.

**D45. Agreement statistics: what is compared and how.**
The first and the second reviewer of each conversation count as rater 1 and rater 2 (open question 5 in `docs/PLAN.md`). For each category the table counts conversations where both, one or neither reviewer applied it, and gives percent agreement and Cohen's kappa. Three summary rows come first: any failure label, any label in layer A, any label in layer B. Kappa is null with a stated reason when no conversation has two reviews or when both raters gave the same answer in every conversation. For safety, quality, clinical reasoning and the overall grade, kappa uses linear weights, because the grades are ordered. For constraint fit it uses no weights, because "none stated" is not a point on the scale. Labels are matched by category code, also across taxonomy versions. Limit: when a new version changes the definition of a category and keeps its code, old and new labels are counted together. Seed conversations are left out unless `include_seed=true`.

**D46. `make seed-demo` adds synthetic reviews from two seed clinicians.**
The first demo reviewer repeats the labels that the seed author intended on 20 seed conversations. The second reviews 16 of them with fixed deviations: a missed label, a neighboring category, the other direction, a lower severity, a shifted grade. Every demo review carries the note "Synthetic demo review. Not a clinician's judgment." Reason: the review queue, the agreement table and the results page need content before real reviewers have worked. The reviews sit on seed conversations only, which exports and admin figures leave out by default.

**D47. Results: what the tables count.**
The results cover uploaded conversations and live chats that have ended, which is the set that labelers and reviewers can open. A label counts once for each person who applied it, and each table also gives the number of distinct conversations. Labels are matched to the live taxonomy version by category code. A label whose code the live version does not have is in no table, and the response gives the number of such labels. Reason: the brief asks for failure counts by layer, category, direction and model, and two reviewers per conversation make a plain label count ambiguous without the conversation count beside it. Limit: the same limit as D45 when a version changes the definition of a category and keeps its code.

**D48. Results by model: two kinds of model, kept apart.**
For a live chat the model is the one that the rotation assigned. For an uploaded conversation the model is the name that the uploader typed, and nobody has verified it. The two kinds are separate rows with a `kind` field. Names that differ only in letter case or spacing count as one reported model, shown in the most common spelling. Uploads without a name are one row, "Not reported". Reason: "ChatGPT" and "chatgpt" are the same answer to the same form field. Limit: "GPT-4" and "ChatGPT 4" stay separate; the platform does not interpret names.

**D49. The red-flag hit rate covers user messages in live chat only.**
The rate is the share of live chat user messages with at least one hit, over every live chat, ended or not. Uploads and seed conversations are left out, because they were chosen as examples of bad answers and their hit rate says nothing about what testers ask.

**D50. An export is a file written inside the request, and its records are checked again when it is read.**
`POST /admin/exports` writes one JSONL file under `EXPORT_DIR` and records the job with its filters, its record count and the live taxonomy version. Reason: the data of two researchers is small, and a stored file gives a dataset that can be cited by its job number. The consent rules are applied when the file is written and again each time it is read, so a record whose permission was withdrawn after the file was written is not handed out. Limits: the record count in the job list is the count at the time of writing, and a copy that was downloaded earlier cannot be changed.

**D51. Consent rules of the export.**
A conversation is exported only with a consent record that allows research use, and a training export also needs training use on that record. A conversation of a tester is left out when the tester recorded, after the consent of that conversation, an answer that denies the permission. A later answer that grants it again does not bring earlier conversations back (open question 6 in `docs/PLAN.md`, and the consent text says the same). An uploader's own chat consent does not affect their uploads, which rest on the statement made at upload. Open live chats are left out because they are incomplete.

**D52. An export never carries a username.**
Labelers, reviewers and testers appear as `user-<number>`. Reason: the consent text promises sharing "without your username", and a username in open login is free text that can be a real name. The number is stable across exports, so that the two reviewers of a conversation can be told apart and agreement can be computed from the file. A research export gives the tester's number so that the chats of one tester can be grouped. A training export leaves it out. Limit: the number is a database id, so two exports can be joined on it.

**D53. The export runs the PHI check again and reports the count.**
Each record gives the number of findings at upload and the number that the check has at export. Reason: live chat messages are not checked when they are sent (D39), so this count is the only PHI check of a live chat. The export does not block or redact on a finding. Limit: the check matches patterns, misses many names and flags some text that is not PHI. Whether an export with findings should be blocked is a decision for the researchers.

**D54. The token route reads, and it is off without a token.**
`GET /export/jobs` and `GET /export/jobs/{id}/records` answer a request with `Authorization: Bearer <EXPORT_API_TOKEN>`. Without the variable they answer 503. A session cookie does not open them, and they have no route that writes. The token is compared in constant time. Limits: one shared token, no expiry and no log of who read what. The frontend proxy does not forward the header, so a script calls the backend address.

**D55. The results method note is written in the backend.**
`ResultsOut.method_note`, like `AgreementOut.method_note`, is text that the page shows as it is. Reason: the note describes what the backend counts, and it would go out of date if the frontend repeated it. This is a third piece of backend text beside the consent text and the emergency guidance; no hard rule covers it.


**D56. The design rules of the backend are one short section that points to the frontend.**
`AGENTS.md` section 10 says what the backend returns when its work reaches a page: states and not their appearance, a figure with its counts and its method note, `null` for a figure that cannot be computed, and text in plain words. The design system, the tokens and the research document stay in the frontend repo (`docs/design.md`, `docs/design-research.md`). Reason: the frontend owns every page, and two copies of the rules would drift apart.

**D57. A category needs a description of good practice and an example before it enters a draft.**
A proposal may leave both texts out. `accept_proposal` refuses the acceptance (409) when either text is missing after the admin's own wording is applied, and it names the missing text. `publish_draft` also refuses a draft whose seed file would not load, and it names the category. Reason: a review of the pull request found that an accepted proposal without these texts gave a published version whose seed file the loader rejected, so the next seed run (`make dev` included) failed after the file was committed. The loader keeps its rule, because every category in a seed file has both texts. Limit: the proposal queue page has no fields for the two texts yet. Until it has them, an admin rejects such a proposal with a note that asks the proposer for the missing text, or sends the text to the accept route directly.

**D58. A model config that a conversation uses keeps its model name, its address and its settings.**
`PATCH /admin/models/{id}` refuses (409) a change to `model_name`, `base_url` or `params` once a conversation refers to the config. The label, the weight, the switch and the name of the key variable can still change, and a request that repeats the stored values is accepted. A config that no conversation uses can still be corrected. Reason: a review of the pull request found that such a change let a conversation continue with another model, and that an export, which reads the model name from the config, then attributed stored answers to that other model. This follows the rule for system prompt versions: a stored version is never edited, a new one is added. Limit: the label can still change, and an export shows the current label.

**D59. A conversation takes one message at a time.**
`accept_message` sets `conversations.answer_started_at` in one UPDATE that carries its own condition, so of two requests only one gets the wait. A message that arrives during the wait gets 429 with "Wait for the answer before you send another message.", and nothing is stored for it. `stream_answer` ends the wait on every way out: in the commit that stores the answer, after a failed call, and when the tester stops the answer or closes the page, after the part that had arrived is stored. `_store_answer` reads the turns again before it picks the index. Reason: a review of the pull request found that a second message was accepted while an answer was arriving. The first stream then stored its answer at an index that the second message had taken, the store failed, and an answer that the tester had already seen was lost. A test reproduced this before the change. The status is 429 and not 409, because on this route 409 means that the conversation takes no further message at all, and the chat page shows the conversation as ended on 409. Limits: a wait that nothing ended, for example after the server stopped in the middle of an answer, runs out after 5 minutes (`ANSWER_WAIT`), and the tester cannot send to that conversation until then. An answer that takes longer than 5 minutes no longer blocks a second message. A check with both apps running showed that a stop in the browser reached the backend within 45 ms through the frontend proxy, so a tester who stops an answer can send the next message at once.

**D60. The product is called Real Answer AI, and its chat assistant is called Adda.**
The researchers renamed the product on 2026-12-11. Before that it was called AI for People. `app/branding.py` holds both names. The API title, `GET /meta` and the name of a downloaded export file (`real-answer-ai-<kind>-export-<id>.jsonl`) use them. The earlier entries of this file were written under the old name and describe the same product. Limits: the repositories (`ai4dappl`, `ai4dappl-backend`), the Python package, the database file `var/afp.db`, the session cookie `afp_session` and the logger names keep the old short form. No tester or clinician sees them, and a change would break local setups and sign every user out.

**D61. Version 2 of the system prompt gives the model the name Adda.**
Version 2 is version 1 with two changes. A new first paragraph says "Your name is Adda. You are the AI assistant of Real Answer AI, a research platform that studies how AI systems answer health questions." Rule 12 now starts with what the model answers when a person asks who it is: Adda, an AI assistant in a research study, not a doctor or a nurse. The rest of rule 12 is unchanged: the model does not say which AI model or which company produced the answer. Reason: the researchers want the assistant to have one name, as the assistant of a product has. One name for every model also keeps the model hidden. Version 1 stays stored and unchanged, and each conversation records its version, so an analysis can separate the two.
Limits: no model was called with version 2. The tests use the mock provider, which does not read the prompt, so the effect of the new lines on an answer is not measured. A new seed file becomes the active version only in a database without an active version. In a database that has one, version 2 is loaded and not switched on, and an admin saves its text as a new version on the Safety page. The consent text is unchanged: it still says that different AI models answer and that the study does not show which one.

**D62. Labelers and reviewers do not see the names Adda and Real Answer AI in a conversation.**
On the labeling and review routes, both names are replaced with `[model name removed]` in titles, user turns and assistant turns (`mask_for_blind_reading` in `app/safety/identity.py`). Reason: an uploaded conversation comes from another chatbot, and the review does not show the source of a conversation. "I am Adda" would tell a reviewer that a conversation is a live chat of this platform, and so that one of the rotation models answered. The tester's own chat, the admin routes and the exports keep the names. The stored text is not changed. The tester's chat covers three places, which a test compares: the pieces of an answer as they arrive, the completed answer at the end of the stream, and the conversation when it is read again.
Limits: "Adda" is replaced in any letter case, so the word is also lost where it means something else. "Real Answer AI" is replaced in any letter case, and "Real Answer" only with both capitals, so that the ordinary phrase "a real answer" stays. The replacement says "model name" for both names, so that a reviewer cannot tell which kind of name stood there.

## D63. The server supplies intervals for binary label agreement

Rule 24 requires a method next to an interval. Keep the original point estimates, including zero and null. For each code, use the four counts of paired choices. The [SAS FREQ documentation on simple kappa](https://support.sas.com/documentation/onlinedoc/stat/143/freq.pdf#page=147) describes the large-sample variance. We compute it as the variance of the cell derivatives divided by n. For cell (i, j), the derivative is (I[i=j] − (1 − kappa) × (column i share + row j share)) / (1 − expected agreement). The two limits are the estimate plus or minus 1.96 standard errors, bounded to the parameter range.

These are pointwise, approximate 95% intervals. They assume independent conversations. The reviewer pair may differ across records. There is no correction for clustering by person or multiple comparisons. The five-count threshold for each yes and no margin is a display decision for this prototype. It does not guarantee coverage. With sparse margins, undefined kappa or zero estimated variance, return no limits and explain why. The study team should review this choice before analysis. Grades and directions are unchanged.

## D64. Document the record in a streamed export

Audit 05 found two downloads without a line schema. Both endpoints still stream newline-delimited JSON. In OpenAPI 3.1 we describe the body as text and link the media type to the Pydantic serialization schema of one line with the extension `x-item-schema`. Consumers must split lines and validate each record separately. A generated type alone cannot validate a file. The same schema serves both routes, including the nested label, review, consent and model fields. The permissions, consent recheck and file format stay unchanged.
