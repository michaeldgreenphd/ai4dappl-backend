import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuthSession, User
from tests.conftest import API, login


@pytest.mark.parametrize(
    ("username", "password"),
    [("maria", "x"), ("  Dr. Okafor  ", "correct horse"), ("tester-17", "0"), ("ünï", "pässwörd")],
)
def test_open_login_accepts_any_non_empty_credentials(
    anon: TestClient, username: str, password: str
) -> None:
    response = anon.post(f"{API}/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    assert response.json()["username"] == " ".join(username.split()).lower()


@pytest.mark.parametrize(
    ("username", "password"), [("", "x"), ("   ", "x"), ("maria", ""), ("", "")]
)
def test_open_login_rejects_empty_username_or_password(
    anon: TestClient, username: str, password: str
) -> None:
    response = anon.post(f"{API}/auth/login", json={"username": username, "password": password})
    assert response.status_code == 401
    assert "set-cookie" not in response.headers


def test_first_login_creates_the_user_as_admin_by_default(anon: TestClient, db: Session) -> None:
    assert db.scalar(select(User).where(User.username == "new-person")) is None
    response = anon.post(f"{API}/auth/login", json={"username": "new-person", "password": "pw"})
    assert response.json()["role"] == "admin"
    assert db.scalar(select(User).where(User.username == "new-person")) is not None


def test_role_picker_sets_the_role(app: FastAPI) -> None:
    assert login(app, "c1", "clinician").get(f"{API}/auth/me").json()["role"] == "clinician"
    assert login(app, "t1", "tester").get(f"{API}/auth/me").json()["role"] == "tester"


def test_second_login_reuses_the_user(app: FastAPI, db: Session) -> None:
    first = login(app, "same-person", "tester").get(f"{API}/auth/me").json()
    second = login(app, "Same-Person", "clinician").get(f"{API}/auth/me").json()
    assert first["id"] == second["id"]
    assert second["role"] == "clinician"


def test_password_is_not_stored(app: FastAPI, db: Session) -> None:
    login(app, "someone", "admin")
    user = db.scalar(select(User).where(User.username == "someone"))
    assert user is not None
    assert not hasattr(user, "password")
    assert "any-password" not in repr(vars(user))


def test_session_cookie_is_http_only_and_token_is_stored_hashed(
    anon: TestClient, db: Session
) -> None:
    response = anon.post(f"{API}/auth/login", json={"username": "maria", "password": "x"})
    cookie = response.headers["set-cookie"]
    assert "afp_session=" in cookie
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()
    token = response.cookies["afp_session"]
    stored = db.scalars(select(AuthSession)).all()
    assert len(stored) == 1
    assert stored[0].token_hash != token
    assert len(stored[0].token_hash) == 64


def test_me_requires_a_session(anon: TestClient) -> None:
    assert anon.get(f"{API}/auth/me").status_code == 401


def test_logout_ends_the_session(app: FastAPI) -> None:
    client = login(app, "maria")
    assert client.get(f"{API}/auth/me").status_code == 200
    assert client.post(f"{API}/auth/logout").status_code == 204
    assert client.get(f"{API}/auth/me").status_code == 401


def test_role_can_be_switched_from_the_account_menu(app: FastAPI) -> None:
    client = login(app, "maria", "admin")
    response = client.post(f"{API}/auth/role", json={"role": "tester"})
    assert response.status_code == 200
    assert client.get(f"{API}/auth/me").json()["role"] == "tester"
    assert client.post(f"{API}/auth/role", json={"role": "owner"}).status_code == 422


def test_role_checks_are_enforced(app: FastAPI) -> None:
    tester = login(app, "t", "tester")
    assert tester.get(f"{API}/admin/overview").status_code == 403
    assert tester.get(f"{API}/taxonomy").status_code == 403
    clinician = login(app, "c", "clinician")
    assert clinician.get(f"{API}/admin/overview").status_code == 403
    assert login(app, "a", "admin").get(f"{API}/admin/overview").status_code == 200


def test_nobody_signs_in_as_a_seed_user(seeded: FastAPI) -> None:
    response = TestClient(seeded).post(
        f"{API}/auth/login", json={"username": "seed-author", "password": "x"}
    )
    assert response.status_code == 401


def test_meta_reports_open_login(anon: TestClient) -> None:
    body = anon.get(f"{API}/meta").json()
    assert body["auth_mode"] == "open"
    assert body["open_login"] is True
    assert body["environment"] == "test"
