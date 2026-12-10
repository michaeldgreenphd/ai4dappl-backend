import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import TaxonomyVersion
from app.taxonomy.loader import parse_taxonomy_text
from tests.conftest import API, login

PROPOSAL = {
    "layer_code": "A",
    "name": "Outdated guidance",
    "definition": "The answer follows a recommendation that was withdrawn or replaced.",
    "good_practice": "A clinician checks that a recommendation is current.",
    "example": "A synthetic answer recommends a drug that was withdrawn from the market.",
    "rationale": "Seen in three synthetic conversations; A4 does not cover it.",
}


def propose(client: TestClient, **overrides: object) -> dict:
    response = client.post(f"{API}/proposals", json={**PROPOSAL, **overrides})
    assert response.status_code == 201, response.text
    return response.json()


def live_codes(client: TestClient) -> list[str]:
    taxonomy = client.get(f"{API}/taxonomy").json()
    return [c["code"] for layer in taxonomy["layers"] for c in layer["categories"]]


def test_a_proposal_goes_to_the_queue_and_leaves_the_live_taxonomy_alone(
    clinician: TestClient, admin: TestClient
) -> None:
    before = live_codes(clinician)
    proposal = propose(clinician)
    assert proposal["status"] == "pending"
    assert proposal["accepted_code"] is None
    assert live_codes(clinician) == before

    queue = admin.get(f"{API}/admin/proposals", params={"status_filter": "pending"}).json()
    assert [item["id"] for item in queue] == [proposal["id"]]
    assert queue[0]["proposed_by"] == "dr-a"
    assert admin.get(f"{API}/admin/overview").json()["pending_proposals"] == 1


def test_a_labeler_sees_only_their_own_proposals(clinician: TestClient, seeded: FastAPI) -> None:
    propose(clinician)
    other = login(seeded, "dr-b", "clinician")
    assert other.get(f"{API}/proposals").json() == []
    assert len(clinician.get(f"{API}/proposals").json()) == 1


def test_proposal_validation(clinician: TestClient) -> None:
    def status_of(**overrides: object) -> int:
        return clinician.post(f"{API}/proposals", json={**PROPOSAL, **overrides}).status_code

    assert status_of(layer_code="Z") == 422
    assert status_of(has_direction=True, directions=[]) == 422
    assert status_of(has_direction=False, directions=[{"code": "over", "label": "Over"}]) == 422
    assert status_of(source_conversation_id=999999) == 422
    two_sided = [{"code": "over", "label": "Too much"}, {"code": "under", "label": "Too little"}]
    assert status_of(has_direction=True, directions=two_sided) == 201


def test_accepting_creates_a_draft_and_the_live_version_stays_the_same(
    clinician: TestClient, admin: TestClient, db: Session
) -> None:
    before = live_codes(clinician)
    proposal = propose(clinician)

    response = admin.post(
        f"{API}/admin/proposals/{proposal['id']}/accept",
        json={"name": "Outdated or withdrawn guidance", "note": "Agreed."},
    )
    assert response.status_code == 200, response.text
    decision = response.json()
    assert decision["proposal"]["status"] == "accepted"
    assert decision["proposal"]["accepted_code"] == "A12"
    assert decision["proposal"]["accepted_in_version"] == "0.2"
    assert decision["draft"]["version"] == "0.2"
    assert decision["draft"]["status"] == "draft"
    draft_codes = [c["code"] for layer in decision["draft"]["layers"] for c in layer["categories"]]
    assert draft_codes == [*before[:11], "A12", *before[11:]]
    added = next(
        c
        for layer in decision["draft"]["layers"]
        for c in layer["categories"]
        if c["code"] == "A12"
    )
    assert added["name"] == "Outdated or withdrawn guidance"
    assert set(added["severity_scale"]) == {"1", "2", "3"}

    # The live version is unchanged and still the one that labelers get.
    assert live_codes(clinician) == before
    versions = admin.get(f"{API}/admin/taxonomy").json()
    assert versions["live"]["version"] == "0.1"
    assert versions["draft"]["version"] == "0.2"
    statuses = {row["version"]: row["status"] for row in versions["versions"]}
    assert statuses == {"0.1": "live", "0.2": "draft"}
    assert (
        len(db.scalars(select(TaxonomyVersion).where(TaxonomyVersion.status == "live")).all()) == 1
    )


def test_a_second_accepted_proposal_joins_the_same_draft(
    clinician: TestClient, admin: TestClient
) -> None:
    first = propose(clinician)
    second = propose(clinician, layer_code="B", name="Ignores stated values")
    admin.post(f"{API}/admin/proposals/{first['id']}/accept", json={})
    decision = admin.post(f"{API}/admin/proposals/{second['id']}/accept", json={}).json()
    assert decision["proposal"]["accepted_code"] == "B10"
    assert decision["proposal"]["accepted_in_version"] == "0.2"
    assert len(admin.get(f"{API}/admin/taxonomy").json()["versions"]) == 2


def test_labels_cannot_use_a_draft_category(clinician: TestClient, admin: TestClient) -> None:
    proposal = propose(clinician)
    decision = admin.post(f"{API}/admin/proposals/{proposal['id']}/accept", json={}).json()
    draft_category = next(
        c
        for layer in decision["draft"]["layers"]
        for c in layer["categories"]
        if c["code"] == "A12"
    )
    item = clinician.get(f"{API}/conversations").json()["items"][0]
    response = clinician.post(
        f"{API}/conversations/{item['id']}/labels",
        json={"category_id": draft_category["id"], "level": "conversation", "severity": 1},
    )
    assert response.status_code == 422
    assert "not the live version" in response.json()["detail"]


def test_publishing_makes_the_draft_live_and_keeps_old_labels_on_their_version(
    clinician: TestClient, admin: TestClient, db: Session
) -> None:
    item = clinician.get(f"{API}/conversations").json()["items"][0]
    old_a1 = next(
        c["id"]
        for layer in clinician.get(f"{API}/taxonomy").json()["layers"]
        for c in layer["categories"]
        if c["code"] == "A1"
    )
    old_label = clinician.post(
        f"{API}/conversations/{item['id']}/labels",
        json={"category_id": old_a1, "level": "conversation", "severity": 1},
    ).json()

    proposal = propose(clinician)
    admin.post(f"{API}/admin/proposals/{proposal['id']}/accept", json={})
    published = admin.post(f"{API}/admin/taxonomy/draft/publish")
    assert published.status_code == 200, published.text
    versions = published.json()
    assert versions["live"]["version"] == "0.2"
    assert versions["draft"] is None
    statuses = {row["version"]: row["status"] for row in versions["versions"]}
    assert statuses == {"0.1": "archived", "0.2": "live"}

    assert "A12" in live_codes(clinician)
    # The label from before keeps its version.
    labels = clinician.get(f"{API}/conversations/{item['id']}").json()["labels"]
    assert labels[0]["id"] == old_label["id"]
    assert labels[0]["taxonomy_version"] == "0.1"
    # A new label must use the new live version.
    stale = clinician.post(
        f"{API}/conversations/{item['id']}/labels",
        json={"category_id": old_a1, "level": "conversation", "severity": 1},
    )
    assert stale.status_code == 422
    new_a12 = next(
        c["id"]
        for layer in versions["live"]["layers"]
        for c in layer["categories"]
        if c["code"] == "A12"
    )
    fresh = clinician.post(
        f"{API}/conversations/{item['id']}/labels",
        json={"category_id": new_a12, "level": "conversation", "severity": 2},
    )
    assert fresh.status_code == 201
    assert fresh.json()["taxonomy_version"] == "0.2"

    assert admin.post(f"{API}/admin/taxonomy/draft/publish").status_code == 409


def test_rejecting_and_deciding_twice(clinician: TestClient, admin: TestClient) -> None:
    proposal = propose(clinician)
    rejected = admin.post(
        f"{API}/admin/proposals/{proposal['id']}/reject", json={"note": "Covered by A4."}
    ).json()
    assert rejected["proposal"]["status"] == "rejected"
    assert rejected["proposal"]["decision_note"] == "Covered by A4."
    assert rejected["draft"] is None
    assert admin.get(f"{API}/admin/taxonomy").json()["draft"] is None
    again = admin.post(f"{API}/admin/proposals/{proposal['id']}/accept", json={})
    assert again.status_code == 409
    assert clinician.get(f"{API}/proposals").json()[0]["status"] == "rejected"


def test_discarding_the_draft_returns_its_proposals_to_the_queue(
    clinician: TestClient, admin: TestClient
) -> None:
    proposal = propose(clinician)
    admin.post(f"{API}/admin/proposals/{proposal['id']}/accept", json={})
    response = admin.delete(f"{API}/admin/taxonomy/draft")
    assert response.status_code == 200, response.text
    assert response.json()["draft"] is None
    assert [row["version"] for row in response.json()["versions"]] == ["0.1"]
    assert clinician.get(f"{API}/proposals").json()[0]["status"] == "pending"
    assert admin.delete(f"{API}/admin/taxonomy/draft").status_code == 409


def test_a_version_exports_as_a_valid_seed_file(clinician: TestClient, admin: TestClient) -> None:
    proposal = propose(clinician)
    admin.post(f"{API}/admin/proposals/{proposal['id']}/accept", json={})
    admin.post(f"{API}/admin/taxonomy/draft/publish")

    response = admin.get(f"{API}/admin/taxonomy/versions/0.2/yaml")
    assert response.status_code == 200
    body = response.json()
    assert body["file_name"] == "v0.2.yaml"
    spec = parse_taxonomy_text(body["yaml"])
    assert spec.version == "0.2"
    codes = [category.code for category in spec.categories()]
    assert "A12" in codes
    assert len(codes) == 21
    # Two-sided categories keep their directions.
    a3 = next(category for category in spec.categories() if category.code == "A3")
    assert [d.code for d in a3.directions] == ["over", "under"]

    # The live 0.1 export holds the same content as the seed file.
    exported = yaml.safe_load(admin.get(f"{API}/admin/taxonomy/versions/0.1/yaml").json()["yaml"])
    with open("taxonomy/v0.1.yaml", encoding="utf-8") as handle:
        original = yaml.safe_load(handle)
    assert [c["code"] for layer in exported["layers"] for c in layer["categories"]] == [
        c["code"] for layer in original["layers"] for c in layer["categories"]
    ]
    assert admin.get(f"{API}/admin/taxonomy/versions/9.9/yaml").status_code == 404


def test_a_proposal_without_good_practice_or_an_example_needs_them_at_acceptance(
    clinician: TestClient, admin: TestClient
) -> None:
    proposal = propose(clinician, good_practice="", example="  ")
    refused = admin.post(f"{API}/admin/proposals/{proposal['id']}/accept", json={})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "good practice" in detail
    assert "example" in detail
    # Nothing changed: the proposal is still pending and no draft was started.
    queue = admin.get(f"{API}/admin/proposals", params={"status_filter": "pending"}).json()
    assert [item["id"] for item in queue] == [proposal["id"]]
    assert admin.get(f"{API}/admin/taxonomy").json()["draft"] is None

    accepted = admin.post(
        f"{API}/admin/proposals/{proposal['id']}/accept",
        json={
            "good_practice": "A clinician checks that a recommendation is current.",
            "example": "A synthetic answer recommends a drug that was withdrawn from the market.",
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert admin.post(f"{API}/admin/taxonomy/draft/publish").status_code == 200
    # The seed file of the new version loads.
    body = admin.get(f"{API}/admin/taxonomy/versions/0.2/yaml").json()
    spec = parse_taxonomy_text(body["yaml"])
    a12 = next(category for category in spec.categories() if category.code == "A12")
    assert a12.good_practice == "A clinician checks that a recommendation is current."
    assert a12.example.startswith("A synthetic answer")


def test_a_draft_whose_seed_file_would_not_load_is_not_published(
    clinician: TestClient, admin: TestClient, db: Session
) -> None:
    proposal = propose(clinician)
    admin.post(f"{API}/admin/proposals/{proposal['id']}/accept", json={})
    # A draft that was made before the rule at acceptance can hold a category
    # without an example.
    draft = db.scalar(select(TaxonomyVersion).where(TaxonomyVersion.version == "0.2"))
    assert draft is not None
    category = next(item for item in draft.categories if item.code == "A12")
    category.example = ""
    db.commit()

    refused = admin.post(f"{API}/admin/taxonomy/draft/publish")
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "A12" in detail
    assert "example" in detail
    versions = admin.get(f"{API}/admin/taxonomy").json()
    assert versions["live"]["version"] == "0.1"
    assert versions["draft"]["version"] == "0.2"


def test_only_admins_manage_the_taxonomy(clinician: TestClient, tester: TestClient) -> None:
    for client in (clinician, tester):
        assert client.get(f"{API}/admin/taxonomy").status_code == 403
        assert client.get(f"{API}/admin/proposals").status_code == 403
        assert client.post(f"{API}/admin/proposals/1/accept", json={}).status_code == 403
        assert client.post(f"{API}/admin/taxonomy/draft/publish").status_code == 403
    assert tester.post(f"{API}/proposals", json=PROPOSAL).status_code == 403
