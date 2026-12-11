# Real Answer AI: backend

Real Answer AI is a research platform for studying how AI chatbots answer health questions. It is a research tool, not a clinical service. In its live chat, every model answers under one name, Adda.

This repo is the backend: the data model, login, the failure taxonomy, the model provider adapters, the safety layer, the PHI check, the agreement statistics, the exports and the API contract. The frontend is in the `ai4dappl` repo.

## Run it

Python 3.12 and [uv](https://docs.astral.sh/uv/) are required.

```bash
make install
```

```bash
make dev
```

`make dev` applies the migrations, loads the taxonomy and 24 synthetic conversations, and serves the API on http://localhost:8000. It needs no API keys, because a mock provider answers chat messages. The API documentation is at http://localhost:8000/api/v1/docs.

To run the frontend with it, see `docs/LOCAL_DEV.md`.

## Where to read next

- `AGENTS.md`: the ground rules, commands and directory map. Read it before changing anything.
- `docs/PLAN.md`: the data model, the endpoints and the open questions.
- `docs/TAXONOMY.md`: the failure taxonomy, generated from `taxonomy/v0.1.yaml`.
- `docs/DECISIONS.md`: decisions and their reasons.
- `docs/PROGRESS.md`: what is built, what is tested and what is left.
