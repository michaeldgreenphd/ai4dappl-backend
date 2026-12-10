.PHONY: install dev serve test lint format openapi taxonomy-doc migration migrate seed seed-demo reset-db scan

install:
	uv sync

# Migrate, seed and serve with reload. Needs no API keys: the mock provider answers.
dev: migrate seed
	uv run python -m app serve --reload

serve:
	uv run python -m app serve

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy app scripts

format:
	uv run ruff check --fix .
	uv run ruff format .

# Regenerate the API contract. The frontend generates its client from this file.
openapi:
	uv run python scripts/export_openapi.py

taxonomy-doc:
	uv run python scripts/build_taxonomy_doc.py

migration:
	uv run alembic revision --autogenerate -m "$(m)"

migrate:
	uv run python -m app migrate

seed:
	uv run python -m app seed

# Seed plus synthetic reviews from two seed clinicians, so that the results and
# agreement pages have something to show in a demo.
seed-demo:
	uv run python -m app seed --demo-reviews

reset-db:
	rm -f var/afp.db
	rm -rf var/exports
	$(MAKE) migrate seed

scan:
	uv run python scripts/check_secrets_phi.py
