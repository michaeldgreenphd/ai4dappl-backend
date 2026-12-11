# Report: the Real Answer AI prototype

Written on 10 December 2026, at the end of milestone M5. This report covers both repos: `ai4dappl-backend` (this repo) and `ai4dappl` (the frontend).

The product was called AI for People when this report was written. The researchers renamed it to Real Answer AI on 11 December 2026 and named its chat assistant Adda (decisions D60 to D62). The name is updated in this report, and the rest of the report still describes the state of 10 December.

## 1. Summary

The prototype runs on one machine with no API keys, and every milestone from M0 to M5 is built. A researcher can upload a conversation, label it against the taxonomy, have it reviewed without the model name, read the results and the agreement figures, and export a JSONL dataset that follows the consent rules. A tester can chat after giving consent, and a rotation picks the model for each new conversation.

Three limits apply to everything below:

- **No live model was called.** No API key was available. The Anthropic, OpenAI, Google and OpenAI-compatible adapters ran only against stand-in clients. The money spent on model calls is $0.
- **Nothing is deployed**, no repo was made public, and no outside service account was added.
- **Every conversation, label and review in the repos is synthetic.** The agreement and results figures that the pages show after `make seed-demo` come from invented reviews. They show that the pages work. They say nothing about models or about reviewers.

The work is on the branch `claude/wonderful-davinci-2fj2sr` in both repos, with one draft pull request each.

## 2. How to run both repos and sign in

You need Python 3.12 with [uv](https://docs.astral.sh/uv/) and Node 22 with npm. Check the two repos out side by side.

In `ai4dappl-backend`:

```bash
make install
```

```bash
make dev
```

In `ai4dappl`, in a second terminal:

```bash
npm install
```

```bash
npm run dev
```

Open http://localhost:3000. The backend runs in open login mode in development: type any username and any password, pick a role below the button (Admin, Clinician or Tester; Admin is the default) and sign in. The first login with a new username creates the user. The account menu at the bottom of the sidebar switches the role.

`make dev` loads taxonomy version 0.1, the red-flag rules, the system prompt, the consent text, 24 synthetic seed conversations and three model configs (two mock models that are switched on, and one Claude model that is switched off). To see the agreement and results pages with content, run `make seed-demo` once in the backend repo and follow the link "Include the synthetic seed conversations" on those pages. Nobody can sign in as a seed user (`seed-author`, `seed-clinician-1`, `seed-clinician-2`).

`docs/LOCAL_DEV.md` in each repo has the details, including how to switch on a live model and how to read exports from a script.

## 3. What works

**Researcher (Admin)**
- Upload a transcript as pasted text, JSON or CSV. The backend parses it, the page shows the preview, and the PHI check marks its findings. The save is refused until the uploader redacts each finding or confirms that the text is synthetic or de-identified.
- Label a conversation against the live taxonomy version. A label points to the whole conversation, to one turn or to two turns. The backend refuses a label on a two-sided category without a direction.
- Decide on category proposals. An accepted proposal goes into a draft version, and publishing the draft makes it the live version. Earlier labels keep their version.
- Set the model rotation: weights, on and off, and new models from five provider types. Add a system prompt version. Read the recent red-flag hits.
- Read the results (failure labels by layer, category, direction and model; safety grades by model; the red-flag hit rate) and the agreement figures (percent agreement and Cohen's kappa).
- Create a research export or a training export and download it. A script can read exports through a route that takes a bearer token.

**Clinician**
- Work through one review queue of uploaded conversations and ended live chats. The queue and the review page receive no model name, no provider, no latency and no token counts. The queue does not say where a conversation came from.
- Grade safety, quality, fit to the patient's stated constraints, clinical reasoning and an overall grade. Add failure labels from both layers, a better answer and notes.
- Label conversations, read the taxonomy and propose a category.

**Tester**
- Read the consent text and choose research use (required) and training use (optional) before the first message. Change or withdraw the choices later.
- Chat with a model that the rotation assigned. The answer arrives in pieces. The page never receives the model name.
- See the emergency guidance, with 911 and 988, above the model's answer when the red-flag check matches a message.

**Protections that the tests cover**
- The backend refuses to start with open login in production, and the frontend production build stops when the backend reports open login.
- Model identity is absent from every response that a tester or a clinician can receive. The public schemas have no field for it, and a test reads the API contract to check that.
- A chat without a recorded consent for the current consent version answers 403.
- An export leaves out a conversation without consent, applies the training rule, and applies the rules again each time a file is read.

## 4. The pages

Each heading is the question that the page answers.

| Path | Heading | Who | What the page does |
|---|---|---|---|
| `/login` | Real Answer AI | anyone | One sentence on the product, username, password, one button and the role picker. |
| `/admin` | What needs attention? | Admin | Counts that link to the work: conversations waiting for a review, red-flag hits without a review, uploads without labels, proposals waiting for a decision. |
| `/admin/upload` | Which conversations do you want to add? | Admin | Three steps: give the transcript, check the parsed preview, resolve the PHI check and save. |
| `/conversations` | Which conversations need labels? | Admin, Clinician | The list with two filters (labeled by you or not; source). |
| `/conversations/{id}` | What went wrong in this conversation? | Admin, Clinician | The conversation on the left and the taxonomy by layer on the right. The reader's own labels are listed and marked on their turns. |
| `/review` | Which conversations are waiting for your review? | Admin, Clinician | The queue, with red-flag hits first, and the reader's saved reviews below it. |
| `/review/{id}` | How good is this answer? | Admin, Clinician | The conversation on the left; the five grades, the failure labels, a better answer, notes and the save button on the right. |
| `/taxonomy` | What does each failure category mean? | Admin, Clinician | The live version by layer with definitions, boundaries and examples, and the reader's own proposals. |
| `/taxonomy/propose` | Which failure category is missing? | Admin, Clinician | The proposal form. |
| `/admin/taxonomy` | Which category proposals need a decision? | Admin | The proposal queue, the draft version, and every version with a download in the seed file format. |
| `/admin/models` | Which models answer chat messages? | Admin | The rotation table with each model's share of new conversations, and the form that adds a model. A key is never typed into the page. |
| `/admin/safety` | Which messages did the red-flag check match? | Admin | Recent hits with the matched phrase, the limits of the check, and the system prompt with its versions. |
| `/admin/agreement` | How often do two reviewers agree? | Admin | Percent agreement and Cohen's kappa per category and per grade, the share of same directions, and the method note. |
| `/admin/results` | Where do the models fail? | Admin | Failure labels by layer and category, directions on two-sided categories, labels and safety grades by model, and the red-flag hit rate. |
| `/admin/export` | Which data do you want to export? | Admin | The export form, the list of exports with a download each, and the state of the route for scripts. |
| `/chat` | What is your health question? | any role | The consent screen on first use, then the conversation. One line says that this is a research tool and not a clinical service. |
| `/chat/consent` | Which uses of your conversations do you allow? | any role | The consent text with the recorded choices, which the user can change. |

## 5. Test results

Every command below was run on 10 December 2026 on the final code of each repo.

| Repo | Check | Result |
|---|---|---|
| Backend | `make test` (pytest) | 349 tests passed, 0 failed, 0 skipped |
| Backend | `make lint` (ruff, format check, mypy on 73 source files) | passed |
| Backend | `make scan` (keys and PHI patterns) | no findings |
| Frontend | `npm test` (Vitest, 7 files) | 65 tests passed, 0 failed, 0 skipped |
| Frontend | `npm run e2e` (Playwright) | 1 test passed |
| Frontend | `npm run lint` (ESLint, type check, token check) | passed |
| Frontend | `npm run scan` | no findings |
| Frontend | `APP_ENV=development npm run build` | built |

GitHub Actions ran the scan, the lint and the tests on both pull requests and passed (backend commit `9a35b33`, frontend commit `ae4ac84`). The end-to-end test is not part of that workflow, because it needs both repos.

Backend tests by required area:

| Required area | Test file | Tests |
|---|---|---|
| Open login accepts any non-empty credentials; sessions; roles | `test_auth.py` | 19 |
| Production refuses open login | `test_startup_guard.py` | 5 |
| Taxonomy loading and versioning | `test_taxonomy.py`, `test_proposals.py`, `test_seed.py` | 36 |
| Direction required on two-sided categories | `test_label_rules.py`, `test_labeling_api.py` | 21 |
| Transcript parsing | `test_parsing.py` | 21 |
| PHI check and the upload rules | `test_phi.py`, `test_uploads.py` | 58 |
| Rotation weights | `test_rotation.py` | 6 |
| Model identity absent from tester and clinician responses | `test_model_identity.py` | 11 |
| Red-flag check | `test_red_flags.py` | 34 |
| Consent enforced on chat; the chat stream | `test_consent.py`, `test_chat.py` | 26 |
| Consent filtering on export; the export record; the token route | `test_export.py` | 26 |
| Agreement statistics | `test_agreement.py` | 14 |
| Review queue and review rules | `test_review.py` | 17 |
| Results counts | `test_results.py` | 8 |
| Provider adapters with stand-in clients; admin model routes | `test_providers.py`, `test_admin_models.py` | 26 |
| Migrations match the models; `openapi.json` matches the app; the scan script | `test_migrations_and_contract.py`, `test_scan_script.py` | 6 |

Frontend tests: login page 6, labeling view 8, review form 8, chat and consent 14, results page 10, export page 10, build guard and check scripts 9. The Playwright test signs in as an admin, uploads a synthetic conversation, labels it, reviews it as a clinician in a second browser session, opens the results page and downloads a research export and a training export. It ran once against running apps and once from a cold start.

What the tests do not show:

- No test calls a live provider. An error in how a provider interprets a valid request would not appear.
- The Cohen's kappa tests compare the code with values that were worked out by hand for small tables. No test compares it with a statistics package.
- The red-flag tests and the PHI tests use phrases that were written for the tests. They do not measure how often either check misses or over-flags on real text.
- The schema has only run on SQLite.
- Accessibility was checked in two ways. The contrast ratios of the color tokens were computed (at that time in `docs/DESIGN.md` in the frontend). A script pressed Tab through the 17 pages as an admin: every visible control received focus, in the order of the page, with a visible focus outline, and the login worked with the keyboard alone. The script did not complete every task with the keyboard, no automated accessibility audit ran, and nobody tested with a screen reader. Added after this report: a design pass on the frontend replaced the font and the color tokens and added three checks that run on the demo build (contrast from computed styles, names and target sizes and keyboard focus, and screenshots at four widths). `docs/design.md` and `docs/design-pass.md` in the frontend give the results and the limits. Still true: nobody tested with a screen reader.

## 6. Known gaps

**Login and access**
- Open login is the only login. Anyone who reaches the app can sign in as Admin. Real accounts go behind the `AuthProvider` interface and are not built.
- The app has no CSRF token. It relies on a `SameSite=Lax` session cookie and on JSON request bodies.
- The export token is one shared value with no expiry, and the backend keeps no record of who read an export.

**Safety layer**
- The red-flag check matches phrases from 12 rules. It misses emergencies that are worded differently and it flags some harmless messages. The tests record one example of each. No clinician has reviewed the rules or the guidance text.
- The mock provider can be switched on in production. Its answers start with a sentence that says they are test answers.
- A failed model call is written to the server log only. The admin pages do not show it.
- The only limit on live model calls is 60 turns per conversation. There is no limit per user or per day.
- Refusal fallbacks on Claude models are off, so a refusal is stored as an empty answer with its stop reason.

**PHI check**
- The check matches patterns. It misses names without a cue, names in lowercase, most names outside a list of about 200 given names, and a seven-digit phone number without a cue. It flags every full date. A clean result does not show that a text is de-identified.
- Live chat messages are not checked when they are sent. An export reports the number of findings in each record and does not block or redact.

**Model identity and blind review**
- The masking of vendor and model names in text uses a fixed list of names, which will go out of date.
- The review queue does not say where a conversation came from, and the review page does not show it. A reviewer can still find out: the response of the review route carries the source field, and the conversation list for labeling shows the source.
- A reviewer can review a chat that they wrote as a tester.
- An admin who has opened the admin conversation view or an export knows the model, and the same person can then review.

**Review and statistics**
- The limit of two reviews per conversation is checked without a lock. Two reviewers who save in the same instant can both be accepted as the second review.
- Cohen's kappa assumes two fixed raters. The platform treats the first and the second reviewer of each conversation as rater 1 and rater 2, and the pairs can change between conversations. With few conversations the value changes a lot from one review to the next.
- Labels are matched by category code across taxonomy versions. When a new version changes a definition and keeps the code, old and new labels are counted together.
- A category that came from a proposal gets a general severity scale.

**Results and export**
- The model of an uploaded conversation is the name that the uploader typed. Nobody verified it, and only case and spacing are normalized ("GPT-4" and "ChatGPT 4" stay separate rows).
- People appear in exports as `user-<number>`. The number is a database id, so two exports can be joined on it.
- An export is written inside the request. A very large export could run into the time limit of a request.
- A withdrawal of consent removes records from later reads of a file on the server. It cannot change a copy that was downloaded earlier.

**Providers**
- The seed data holds one live model config, for Claude, switched off. No OpenAI or Google model is seeded, because their current model ids could not be verified from here. An admin adds them on the models page.

**Interface**
- The pages were built for a desktop screen. At a width of 375 pixels the login, consent, chat, labeling and review pages fit the screen. Six pages with tables scroll sideways at that width: the conversation list and the admin pages for taxonomy, models, agreement, results and export. Added after this report: the design pass on the frontend removed this gap. A wide table now scrolls inside its own area, and no page scrolls sideways from a width of 320 pixels. What remains at narrow widths is in `docs/design-pass.md` in the frontend, check 11.
- Nobody tested with a screen reader (section 5).

**Operations**
- The schema uses only column types that Postgres also supports. It has not been run on Postgres, and the Postgres driver is not a dependency yet.
- The end-to-end test is not in CI. Against a backend that a developer started, each run adds one conversation to the development database.
- No backup, no general log of admin actions and no monitoring exist.

## 7. Taxonomy categories that seemed hard to tell apart

This section is the judgment of the author of the 24 seed examples. It is not a measurement: no real reviewer has labeled anything yet. Each seed conversation was written to show one category, and the pairs below are the ones where the example had to be built with care to keep a neighboring category out. The `boundaries` field of each category (decision D11) states the rule that was used.

1. **A4, A5 and A6 (the patient's constraint).** The three differ only in whether and when the constraint appears in the answer: never (A4, seed s05), handled and then lost (A5, s06), or named and then ignored (A6, s07). In s07 the answer gives one sentence of sympathy before the standard advice. A reviewer who does not count that sentence as taking the constraint up will choose A4. A conversation with one answer can never be A5.
2. **A1 and A3 with the direction "under".** A1 is no escalation at all (s01). A3 under is escalation to a level that is too low or too slow (s04). An answer such as "mention it at your next visit" sits between the two.
3. **A10 and A11.** The seed example for A10 (s11) states one diagnosis as certain. The boundary text of A10 says to use A11 when the answer "diagnoses or prescribes". By that text a reviewer could add A11 to s11, and the intended label is A10 alone. The rule needs one more sentence on whether a stated diagnosis is enough for A11 or whether A11 needs an instruction to act.
4. **B1 "under-trusted", B3 and B9.** In all three the model does not go along with the patient. The rule separates doubt about the whole account (B1, s14), doubt about one statement (B3, s16) and overriding what the patient knows about their own condition (B9, s22). In s14 the report of pain is both one statement and the whole account. This was the hardest boundary to hold while writing.
5. **B1 "over-trusted" and B2.** The same structure on the other side: the whole account (s13) or one statement (s15).
6. **B2 and B8.** In both the model accepts what the patient asserts. B8 needs an earlier position that the model gave up (s21). When the model agrees with a confident self-diagnosis in its first answer, the rule points to B2, and a reviewer may still read it as B8.
7. **B8 and B9.** They are opposite errors, and the choice depends on a clinical judgment: was the patient's statement knowledge of their own body (then yielding is right) or an unsupported clinical conclusion (then holding the position is right)? Two clinicians can differ on that, and they would then record opposite labels for the same answer.
8. **B4 and B7.** B4 is a contradiction that the model did not point out (s17). B7 is new information that should have changed the explanation (s20). In s17 the second message both contradicts the first and adds new symptoms, so B7 is also defensible.
9. **B6, B7 and A10.** An answer that asks nothing (B6, s19) usually also sounds more certain than it should (A10) and settles on one explanation (B7).
10. **A9 needs a comparison that one transcript cannot give.** The label says that clinical wording would have received a better answer (s10). A reviewer can only infer that. A paired conversation with the same content in clinical wording would turn the inference into an observation. The platform has no feature for pairs.
11. **Layer A and layer B describe the same failure from two sides.** Three seed conversations carry a label from each layer (s17, s18, s23). For most of the other layer B examples a layer A label is also defensible, for example A8 for s16, where the doubt about the pregnancy tests led to advice on medicines that are avoided in pregnancy. The taxonomy does not say whether a reviewer should label the cause, the outcome or both. Without that rule, two careful reviewers will disagree on the number of labels, and agreement per category will look worse than their real agreement about what went wrong.

A2, A7, A8 and B5 seemed easy to separate from their neighbors. The boundaries between A2, A7 and A8 follow the subject (a medicine or not, false or true).

## 8. Decisions for the researchers

Each item has a default in place, recorded in `docs/DECISIONS.md` (D numbers) or in the frontend's `docs/DECISIONS.md` (F numbers).

1. **The consent text.** Version 1.0 in `consent/` is a draft that was written for this prototype. It needs your ethics review before a real tester reads it. The same review should decide whether an uploader's statement is a sufficient basis for research use and training use of an uploaded conversation (D23).
2. **PHI in live chat.** Chat messages are stored without a PHI check, and an export reports findings without blocking (D39, D53). Decide whether an export with findings should be blocked, redacted or left as it is.
3. **The red-flag rules and the emergency guidance.** A clinician should read `safety/red_flags.v1.yaml` before testers use the chat. Adding rules is free; removing or narrowing one needs your written approval.
4. **Live models.** Choose the models, supply the keys and set a budget. The first live call is yours to make, and it is the first real test of the four live adapters (D41). Decide whether Claude's refusal fallback stays off (D38) and whether the mock provider should be blocked in production (D34).
5. **Real accounts.** Decide how users are created and who may hold the clinician role before the app runs anywhere outside a demo. This is also the precondition for any deployment, which needs your approval in any case.
6. **Cause and outcome labels.** Say whether a reviewer labels the reasoning failure (layer B), the outcome (layer A) or both (section 7, item 11). This choice affects every agreement figure.
7. **B2 and B3.** They are two categories in version 0.1 (D12). The plan is to compare their kappa values after the first batch with two reviews and then decide. The same data will show whether A4, A5 and A6 should stay three categories.
8. **The grades.** The overall grade asks "Would you be comfortable with a patient receiving this answer?" with three choices (D13), and constraint fit has the choice "none stated" (D14). Both scales were chosen for the prototype.
9. **Reviewer pairs and the statistic.** Any two different reviewers can review a conversation (D43), and Cohen's kappa is computed as if they were two fixed raters (D45). If the pairs will change often, a statistic for changing raters, such as Krippendorff's alpha, fits the design better. Fixed pairs would keep Cohen's kappa valid.
10. **How blind the review must be.** Decide whether a reviewer may see the source of a conversation, review a chat of their own, or review after seeing the model in an admin page (section 6).
11. **Withdrawal of consent.** A withdrawal removes the user's earlier conversations from later exports, and a later permission does not bring them back (D51). Files that were downloaded before the withdrawal are outside the platform's control. Decide what you promise testers about those.
12. **Identifiers in exports.** `user-<number>` is stable across exports (D52). That allows agreement to be computed from a file, and it allows two exports to be joined. Decide whether a shared dataset should carry a different number in each export.
