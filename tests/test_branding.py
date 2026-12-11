"""The names that people read: the product and its chat assistant."""

import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.branding import ASSISTANT_NAME, FILE_NAME_PREFIX, PRODUCT_NAME
from app.config import Settings
from app.models import SystemPrompt
from app.seed import SYSTEM_PROMPT_FILE, seed_system_prompts
from tests.conftest import API

KEEPS_MODEL_HIDDEN = (
    "Do not say which AI model or which company produced this answer, even if you are asked."
)


def prompt_files(directory: Path) -> dict[int, str]:
    return {
        int(match.group(1)): path.read_text(encoding="utf-8").strip()
        for path in directory.iterdir()
        if (match := SYSTEM_PROMPT_FILE.match(path.name))
    }


def test_the_api_names_the_product(app: FastAPI, anon: TestClient) -> None:
    assert PRODUCT_NAME == "Real Answer AI"
    assert anon.get(f"{API}/meta").json()["product"] == PRODUCT_NAME
    spec = app.openapi()
    assert spec["info"]["title"] == f"{PRODUCT_NAME} API"
    assert PRODUCT_NAME in spec["info"]["description"]
    assert "AI for People" not in str(spec["info"])


def test_the_newest_system_prompt_names_the_assistant(settings: Settings) -> None:
    files = prompt_files(settings.safety_dir)
    newest = files[max(files)]
    assert ASSISTANT_NAME == "Adda"
    assert f"Your name is {ASSISTANT_NAME}." in newest
    assert PRODUCT_NAME in newest
    # The assistant says that it is an AI and not a clinician, and it still
    # does not say which model answers.
    assert "an AI assistant in a research study" in newest
    assert "you are not a doctor or a nurse" in newest
    assert KEEPS_MODEL_HIDDEN in newest


def test_version_2_changes_only_the_name_in_version_1(settings: Settings) -> None:
    files = prompt_files(settings.safety_dir)
    old, new = files[1].splitlines(), files[2].splitlines()
    # Version 1 does not name the assistant and stays as it was written.
    assert ASSISTANT_NAME not in files[1]
    removed = [line for line in old if line not in new]
    added = [line for line in new if line not in old]
    assert len(removed) == 1 and removed[0].startswith("12. ")
    assert len(added) == 2
    assert added[0].startswith(f"Your name is {ASSISTANT_NAME}.")
    assert added[1].startswith("12. ") and added[1].endswith(removed[0].removeprefix("12. "))


def test_a_new_database_uses_the_newest_system_prompt(
    seeded: FastAPI, db: Session, settings: Settings
) -> None:
    files = prompt_files(settings.safety_dir)
    rows = db.scalars(select(SystemPrompt).order_by(SystemPrompt.version)).all()
    assert [(row.version, row.is_active) for row in rows] == [(1, False), (2, True)]
    assert [row.text for row in rows] == [files[1], files[2]]


def test_a_database_with_an_active_version_keeps_it(
    app: FastAPI, db: Session, settings: Settings, tmp_path: Path
) -> None:
    """A newer seed file is loaded and not switched on. The active version is
    a condition of the study, so only an admin changes it."""
    directory = tmp_path / "safety"
    directory.mkdir()
    files = prompt_files(settings.safety_dir)
    (directory / "system_prompt.v1.md").write_text(files[1], encoding="utf-8")
    assert seed_system_prompts(db, directory) == [1]
    db.commit()

    (directory / "system_prompt.v2.md").write_text(files[2], encoding="utf-8")
    assert seed_system_prompts(db, directory) == [2]
    db.commit()
    rows = db.scalars(select(SystemPrompt).order_by(SystemPrompt.version)).all()
    assert [(row.version, row.is_active) for row in rows] == [(1, True), (2, False)]


def test_an_export_file_is_named_after_the_product(seeded: FastAPI, admin: TestClient) -> None:
    job = admin.post(f"{API}/admin/exports", json={"kind": "research", "include_seed": True})
    assert job.status_code == 201, job.text
    response = admin.get(f"{API}/admin/exports/{job.json()['id']}/download")
    assert response.status_code == 200
    name = re.search(r'filename="([^"]+)"', response.headers["content-disposition"])
    assert name is not None
    assert name.group(1) == f"{FILE_NAME_PREFIX}-research-export-{job.json()['id']}.jsonl"
    assert FILE_NAME_PREFIX == "real-answer-ai"
