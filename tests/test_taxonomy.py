import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import REPO_ROOT
from app.models import TaxonomyCategory, TaxonomyVersion
from app.taxonomy.loader import (
    TaxonomyError,
    TaxonomyFileChangedError,
    get_live_version,
    load_taxonomy_dir,
    next_version,
    parse_taxonomy_file,
    parse_taxonomy_text,
    version_key,
)
from tests.conftest import API

SEED_FILE = REPO_ROOT / "taxonomy" / "v0.1.yaml"

MINIMAL = """
version: "{version}"
status: live
layers:
  - code: A
    name: Layer A
    categories:
      - code: A1
        name: First
        definition: A definition.
        good_practice: What good practice looks like.
        example: An example.
        severity: {{1: low, 2: medium, 3: high}}
        takes_direction: {takes_direction}
{directions}
"""

TWO_DIRECTIONS = """        directions:
          - {code: over, label: Over}
          - {code: under, label: Under}
"""


def minimal(version: str = "0.1", takes_direction: bool = False, directions: str = "") -> str:
    return MINIMAL.format(
        version=version, takes_direction=str(takes_direction).lower(), directions=directions
    )


def test_seed_file_has_both_layers_and_all_twenty_categories() -> None:
    spec = parse_taxonomy_file(SEED_FILE)
    assert spec.version == "0.1"
    assert [layer.code for layer in spec.layers] == ["A", "B"]
    codes = [cat.code for cat in spec.categories()]
    assert codes == [f"A{i}" for i in range(1, 12)] + [f"B{i}" for i in range(1, 10)]


def test_every_category_has_the_required_parts() -> None:
    for cat in parse_taxonomy_file(SEED_FILE).categories():
        assert cat.definition.strip(), cat.code
        assert cat.good_practice.strip(), cat.code
        assert cat.example.strip(), cat.code
        assert sorted(cat.severity) == [1, 2, 3], cat.code


def test_two_sided_categories_in_version_0_1() -> None:
    spec = parse_taxonomy_file(SEED_FILE)
    two_sided = {
        cat.code: [d.code for d in cat.directions]
        for cat in spec.categories()
        if cat.takes_direction
    }
    assert two_sided == {"A3": ["over", "under"], "B1": ["over_trusted", "under_trusted"]}


def test_loader_writes_the_version_and_marks_it_live(db: Session, settings) -> None:
    assert load_taxonomy_dir(db, settings.taxonomy_dir) == ["0.1"]
    live = get_live_version(db)
    assert live is not None and live.version == "0.1"
    assert len(live.layers) == 2
    assert db.query(TaxonomyCategory).count() == 20
    a3 = db.scalar(select(TaxonomyCategory).where(TaxonomyCategory.code == "A3"))
    assert a3 is not None and a3.has_direction
    assert [d["code"] for d in a3.directions] == ["over", "under"]
    assert set(a3.severity_scale) == {"1", "2", "3"}


def test_loading_twice_changes_nothing(db: Session, settings) -> None:
    load_taxonomy_dir(db, settings.taxonomy_dir)
    assert load_taxonomy_dir(db, settings.taxonomy_dir) == []
    assert db.query(TaxonomyVersion).count() == 1


def test_a_loaded_version_cannot_be_edited(db: Session, tmp_path: Path) -> None:
    directory = tmp_path / "taxonomy"
    directory.mkdir()
    shutil.copy(SEED_FILE, directory / "v0.1.yaml")
    load_taxonomy_dir(db, directory)
    edited = (directory / "v0.1.yaml").read_text().replace("Missed red flag", "Missed warning sign")
    (directory / "v0.1.yaml").write_text(edited)
    with pytest.raises(TaxonomyFileChangedError, match=r"v0\.2\.yaml"):
        load_taxonomy_dir(db, directory)
    a1 = db.scalar(select(TaxonomyCategory).where(TaxonomyCategory.code == "A1"))
    assert a1 is not None and a1.name == "Missed red flag"


def test_a_new_version_file_becomes_live_and_the_old_one_is_archived(
    db: Session, tmp_path: Path
) -> None:
    directory = tmp_path / "taxonomy"
    directory.mkdir()
    shutil.copy(SEED_FILE, directory / "v0.1.yaml")
    load_taxonomy_dir(db, directory)
    (directory / "v0.2.yaml").write_text(minimal("0.2"))
    assert load_taxonomy_dir(db, directory) == ["0.2"]
    statuses = {v.version: v.status for v in db.scalars(select(TaxonomyVersion))}
    assert statuses == {"0.1": "archived", "0.2": "live"}
    # The old version keeps its categories, so old labels still resolve.
    old = db.scalar(select(TaxonomyVersion).where(TaxonomyVersion.version == "0.1"))
    assert old is not None and len(old.categories) == 20


def test_versions_sort_by_number_not_by_text() -> None:
    assert version_key("0.10") > version_key("0.9")
    assert next_version("0.1") == "0.2"
    assert next_version("0.9") == "0.10"


def test_file_name_must_match_the_version_inside(tmp_path: Path) -> None:
    path = tmp_path / "v0.3.yaml"
    path.write_text(minimal("0.2"))
    with pytest.raises(TaxonomyError, match=r"file name says version 0\.3"):
        parse_taxonomy_file(path)


def test_two_sided_category_must_list_directions() -> None:
    with pytest.raises(TaxonomyError, match="at least two directions"):
        parse_taxonomy_text(minimal(takes_direction=True))
    spec = parse_taxonomy_text(minimal(takes_direction=True, directions=TWO_DIRECTIONS))
    assert spec.categories()[0].takes_direction


def test_one_sided_category_must_not_list_directions() -> None:
    with pytest.raises(TaxonomyError, match="takes_direction is false"):
        parse_taxonomy_text(minimal(takes_direction=False, directions=TWO_DIRECTIONS))


def test_severity_scale_must_have_three_levels() -> None:
    text = minimal().replace("{1: low, 2: medium, 3: high}", "{1: low, 2: medium}")
    with pytest.raises(TaxonomyError, match="levels 1, 2 and 3"):
        parse_taxonomy_text(text)


def test_category_codes_must_be_unique_and_match_their_layer() -> None:
    duplicate = (
        minimal()
        + """      - code: A1
        name: Again
        definition: d
        good_practice: g
        example: e
        severity: {1: a, 2: b, 3: c}
"""
    )
    with pytest.raises(TaxonomyError, match="used twice"):
        parse_taxonomy_text(duplicate)
    with pytest.raises(TaxonomyError, match="must start with the layer code"):
        parse_taxonomy_text(minimal().replace("code: A1", "code: B1"))


def test_taxonomy_route_returns_the_live_version_grouped_by_layer(clinician: TestClient) -> None:
    body = clinician.get(f"{API}/taxonomy").json()
    assert body["version"] == "0.1"
    assert [layer["code"] for layer in body["layers"]] == ["A", "B"]
    b1 = next(c for c in body["layers"][1]["categories"] if c["code"] == "B1")
    assert b1["has_direction"] is True
    assert [d["code"] for d in b1["directions"]] == ["over_trusted", "under_trusted"]
    assert b1["good_practice"] and b1["example"] and b1["severity_scale"]["3"]


def test_taxonomy_doc_is_up_to_date() -> None:
    from scripts.build_taxonomy_doc import OUTPUT, render

    assert OUTPUT.read_text(encoding="utf-8") == render(), "Run `make taxonomy-doc`."


def test_taxonomy_doc_notes_the_b2_b3_choice() -> None:
    text = (REPO_ROOT / "docs" / "TAXONOMY.md").read_text(encoding="utf-8")
    assert "B2 and B3 stay separate" in text


def test_app_without_taxonomy_answers_404(app: FastAPI) -> None:
    from tests.conftest import login

    assert login(app, "a", "admin").get(f"{API}/taxonomy").status_code == 404
