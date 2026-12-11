"""Admin routes for the rotation, system prompt versions and red-flag hits."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.providers.registry import ProviderRegistry
from tests.conftest import API, give_consent, login, send, start_chat


def by_label(client: TestClient) -> dict[str, dict]:  # type: ignore[type-arg]
    return {model["label"]: model for model in client.get(f"{API}/admin/models").json()}


def test_models_list_shows_shares_and_key_status_but_no_key(admin: TestClient) -> None:
    models = by_label(admin)
    assert set(models) == {
        "Mock model A (asks before advising)",
        "Mock model B (answers at once)",
        "Claude Opus 5.5",
    }
    mock_a = models["Mock model A (asks before advising)"]
    assert (mock_a["is_active"], mock_a["share"], mock_a["unusable_reason"]) == (True, 0.5, None)
    claude = models["Claude Opus 5.5"]
    assert claude["provider"] == "anthropic"
    assert claude["model_name"] == "claude-opus-5-5"
    assert claude["is_active"] is False
    assert claude["share"] == 0.0
    assert claude["api_key_env"] == "ANTHROPIC_API_KEY"
    assert claude["api_key_present"] is False
    assert "ANTHROPIC_API_KEY is not set" in claude["unusable_reason"]


def test_weights_change_the_shares(admin: TestClient) -> None:
    models = by_label(admin)
    mock_a = models["Mock model A (asks before advising)"]
    response = admin.patch(f"{API}/admin/models/{mock_a['id']}", json={"weight": 3})
    assert response.status_code == 200
    assert response.json()["share"] == 0.75
    assert by_label(admin)["Mock model B (answers at once)"]["share"] == 0.25


def test_a_model_without_its_key_cannot_be_active(admin: TestClient) -> None:
    claude = by_label(admin)["Claude Opus 5.5"]
    response = admin.patch(f"{API}/admin/models/{claude['id']}", json={"is_active": True})
    assert response.status_code == 422
    assert "ANTHROPIC_API_KEY is not set" in response.json()["detail"]
    assert by_label(admin)["Claude Opus 5.5"]["is_active"] is False

    created = admin.post(
        f"{API}/admin/models",
        json={
            "label": "Gemini test",
            "provider": "google",
            "model_name": "gemini-test",
            "api_key_env": "GOOGLE_API_KEY",
            "is_active": True,
        },
    )
    assert created.status_code == 422
    assert "Gemini test" not in by_label(admin)


def test_a_model_with_its_key_can_be_active(
    seeded: FastAPI, settings: Settings, admin: TestClient
) -> None:
    # The registry reads this mapping in place of the process environment.
    seeded.state.providers = ProviderRegistry(settings, environ={"ANTHROPIC_API_KEY": "for-test"})
    claude = by_label(admin)["Claude Opus 5.5"]
    assert claude["api_key_present"] is True
    response = admin.patch(f"{API}/admin/models/{claude['id']}", json={"is_active": True})
    assert response.status_code == 200
    assert response.json()["share"] == 1 / 3
    # The key's value is in no response.
    assert "for-test" not in admin.get(f"{API}/admin/models").text


def test_add_and_change_a_local_model(admin: TestClient) -> None:
    response = admin.post(
        f"{API}/admin/models",
        json={
            "label": "Local Llama",
            "provider": "openai_compatible",
            "model_name": "llama3.3",
            "base_url": "http://localhost:11434/v1",
            "params": {"max_output_tokens": 800},
            "is_active": True,
            "weight": 2,
        },
    )
    assert response.status_code == 201, response.text
    model = response.json()
    assert model["share"] == 0.5
    assert model["conversation_count"] == 0

    duplicate = admin.post(
        f"{API}/admin/models",
        json={"label": "Local Llama", "provider": "mock", "model_name": "brief"},
    )
    assert duplicate.status_code == 409
    no_url = admin.post(
        f"{API}/admin/models",
        json={
            "label": "No URL",
            "provider": "openai_compatible",
            "model_name": "x",
            "is_active": True,
        },
    )
    assert no_url.status_code == 422
    bad_env = admin.post(
        f"{API}/admin/models",
        json={
            "label": "Bad env",
            "provider": "openai",
            "model_name": "x",
            "api_key_env": "sk-not-a-variable-name",
        },
    )
    assert bad_env.status_code == 422

    renamed = admin.patch(f"{API}/admin/models/{model['id']}", json={"label": "Local model"})
    assert renamed.json()["label"] == "Local model"
    assert admin.patch(f"{API}/admin/models/9999", json={"weight": 1}).status_code == 404


def test_conversation_counts_per_model(seeded: FastAPI, admin: TestClient) -> None:
    tester = login(seeded, "tester-count", "tester")
    give_consent(tester)
    for _ in range(5):
        start_chat(tester)
    assert sum(model["conversation_count"] for model in by_label(admin).values()) == 5


def test_a_model_that_conversations_use_keeps_its_call_settings(
    seeded: FastAPI, admin: TestClient
) -> None:
    tester = login(seeded, "tester-fixed", "tester")
    give_consent(tester)
    start_chat(tester)
    used = next(model for model in by_label(admin).values() if model["conversation_count"] == 1)
    url = f"{API}/admin/models/{used['id']}"
    # The other mock model: a name that this provider accepts.
    other_name = "brief" if used["model_name"] == "careful" else "careful"

    for change in (
        {"model_name": other_name},
        {"params": {"max_output_tokens": 5}},
        {"base_url": "http://localhost:1/v1"},
    ):
        response = admin.patch(url, json=change)
        assert response.status_code == 409, change
        assert "add a new model" in response.json()["detail"]
    after = by_label(admin)[used["label"]]
    assert (after["model_name"], after["params"], after["base_url"]) == (
        used["model_name"],
        used["params"],
        used["base_url"],
    )

    # The label, the weight and the switch can still change. A request that
    # repeats the stored call settings changes nothing and is accepted.
    same = {
        "label": "Renamed",
        "weight": 2,
        "model_name": used["model_name"],
        "params": used["params"],
    }
    response = admin.patch(url, json=same)
    assert response.status_code == 200, response.text
    assert response.json()["label"] == "Renamed"
    assert admin.patch(url, json={"is_active": False}).status_code == 200

    # A model that no conversation uses can still be corrected.
    unused = next(
        model
        for model in by_label(admin).values()
        if model["conversation_count"] == 0 and not model["is_active"]
    )
    corrected = admin.patch(
        f"{API}/admin/models/{unused['id']}", json={"model_name": "corrected-name"}
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["model_name"] == "corrected-name"


def test_system_prompt_versions(admin: TestClient) -> None:
    listed = admin.get(f"{API}/admin/system-prompts").json()
    # A new database starts with the newest seed version. The older one is kept.
    assert [(row["version"], row["is_active"]) for row in listed] == [(2, True), (1, False)]
    too_short = admin.post(f"{API}/admin/system-prompts", json={"text": "Be nice."})
    assert too_short.status_code == 422
    added = admin.post(
        f"{API}/admin/system-prompts",
        json={"text": "A second version of the prompt, written for a test.", "note": "why"},
    )
    assert added.status_code == 201
    listed = admin.get(f"{API}/admin/system-prompts").json()
    assert [(row["version"], row["is_active"]) for row in listed] == [
        (3, True),
        (2, False),
        (1, False),
    ]
    assert listed[0]["note"] == "why"


def test_red_flag_hits_list(seeded: FastAPI, admin: TestClient) -> None:
    assert admin.get(f"{API}/admin/red-flags").json() == []  # seed conversations are left out
    tester = login(seeded, "tester-flag", "tester")
    give_consent(tester)
    conversation_id = start_chat(tester)
    send(tester, conversation_id, "I have crushing chest pain.")
    hits = admin.get(f"{API}/admin/red-flags").json()
    assert len(hits) == 1
    assert hits[0]["conversation_id"] == conversation_id
    assert hits[0]["rule_id"] == "chest_pain"
    assert hits[0]["label"] == "Chest pain or pressure"
    assert hits[0]["source"] == "live_chat"
    assert hits[0]["turn_index"] == 0
    assert hits[0]["reviewed"] is False


def test_only_admins_reach_these_routes(clinician: TestClient, tester: TestClient) -> None:
    for client in (clinician, tester):
        assert client.get(f"{API}/admin/models").status_code == 403
        assert client.get(f"{API}/admin/system-prompts").status_code == 403
        assert client.get(f"{API}/admin/red-flags").status_code == 403
        assert client.patch(f"{API}/admin/models/1", json={"weight": 9}).status_code == 403
        added = client.post(f"{API}/admin/system-prompts", json={"text": "x" * 40, "note": ""})
        assert added.status_code == 403
