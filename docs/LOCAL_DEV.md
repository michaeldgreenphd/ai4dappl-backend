# Local development

Both repos run on one machine with no API keys. Check them out side by side:

```
some-folder/
  ai4dappl-backend/   this repo
  ai4dappl/           the frontend
```

## 1. Start the backend

In `ai4dappl-backend`:

```bash
make install
```

```bash
make dev
```

The backend applies the migrations, seeds the database and serves on http://localhost:8000. The database is the file `var/afp.db`.

## 2. Start the frontend

In `ai4dappl`, in a second terminal:

```bash
npm install
```

```bash
npm run dev
```

The frontend serves on http://localhost:3000. It reads the backend address from `BACKEND_URL` and uses `http://localhost:8000` when the variable is not set.

## 3. Sign in

Open http://localhost:3000. In development the backend runs in open login mode: any non-empty username and password signs in, and the first login creates the user. Pick a role below the button (Admin is the default). You can switch role later from the account menu.

## Useful commands (backend)

| Task | Command |
|---|---|
| Start again from an empty database | `make reset-db` |
| Add synthetic reviews for a demo of the results and agreement pages | `make seed-demo` |
| Run the tests | `make test` |
| Regenerate `openapi.json` after an API change | `make openapi` |

After `make openapi`, run `npm run generate:api` in the frontend so that its client matches.

## Settings

Settings come from environment variables or from a `.env` file in the repo root. `.env.example` lists them. None is needed for local development.

## Exports

Sign in as Admin and open Export to create and download a JSONL file. The files are stored in `var/exports`. `docs/EXPORT_FORMAT.md` describes the format.

A script can read exports without a login when the backend has a token. Put `EXPORT_API_TOKEN=<a long random value>` in `.env`, restart the backend, and send the token to the backend address:

```bash
curl -H "Authorization: Bearer $EXPORT_API_TOKEN" http://localhost:8000/api/v1/export/jobs
```

Without the variable these routes answer 503.

## Using a live model

Live models are off after seeding. To try one:

1. Put the key in `.env`, for example `ANTHROPIC_API_KEY=...`. Never commit `.env`.
2. Sign in as Admin, open Models, and make the model active.

Live calls cost money. The ground rules require the researchers' approval before spending more than $2.
