from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from app.db import Base
from app.migrate import upgrade_to_head


def test_migrations_build_the_schema_that_the_models_describe(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    upgrade_to_head(url)
    engine = create_engine(url)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": False})
        differences = compare_metadata(context, Base.metadata)
    assert differences == [], "Models changed without a migration. Run `make migration m=...`."


def test_committed_contract_matches_the_app() -> None:
    from scripts.export_openapi import OUTPUT, render

    assert OUTPUT.read_text(encoding="utf-8") == render(), "Run `make openapi`."


def test_both_downloads_describe_the_serialized_record_per_line() -> None:
    import json

    from app.export.records import ExportRecord
    from scripts.export_openapi import render

    spec = json.loads(render())
    for suffix in ("/admin/exports/{job_id}/download", "/export/jobs/{job_id}/records"):
        response = spec["paths"]["/api/v1" + suffix]["get"]["responses"]["200"]
        assert set(response["content"]) == {"application/x-ndjson"}
        media = response["content"]["application/x-ndjson"]
        assert media["schema"]["type"] == "string"
        assert media["x-item-schema"] == {"$ref": "#/components/schemas/ExportRecord"}

    record = ExportRecord.model_json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    schemas = spec["components"]["schemas"]
    for name, definition in record.pop("$defs").items():
        assert schemas[name] == definition
    assert schemas["ExportRecord"] == record
    assert schemas["ExportRecord"]["properties"]["labels"]["items"]["$ref"].endswith("/ExportLabel")
