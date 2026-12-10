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
