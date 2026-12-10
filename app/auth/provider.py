"""The auth provider interface and the open login provider.

Routes never use a provider directly. They depend on current_user and
require_role in app/auth/deps.py. To add real accounts, write a second provider
that implements AuthProvider and select it in get_auth_provider.
"""

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utcnow
from app.enums import Role
from app.models import User

MAX_USERNAME_LENGTH = 80


def normalize_username(username: str) -> str:
    return " ".join(username.split()).lower()[:MAX_USERNAME_LENGTH]


class AuthProvider(Protocol):
    mode: str

    def authenticate(
        self, db: Session, username: str, password: str, requested_role: Role | None
    ) -> User | None:
        """Return the user when the credentials are accepted, otherwise None."""
        ...

    def can_switch_role(self, user: User, role: Role) -> bool:
        """Whether this user may take this role from the account menu."""
        ...


class OpenAuthProvider:
    """Demo login: any non-empty username and password signs in.

    The first login with a new username creates the user. The password is not
    checked, stored or logged. This provider must never run in production;
    app.config.check_startup enforces that.
    """

    mode = "open"

    def authenticate(
        self, db: Session, username: str, password: str, requested_role: Role | None
    ) -> User | None:
        name = normalize_username(username)
        if not name or not password:
            return None
        user = db.scalar(select(User).where(User.username == name))
        if user is None:
            user = User(username=name, role=requested_role or Role.ADMIN)
            db.add(user)
        elif user.is_seed:
            # Seed users own synthetic seed data. Nobody signs in as one.
            return None
        elif requested_role is not None:
            user.role = requested_role
        user.last_login_at = utcnow()
        db.flush()
        return user

    def can_switch_role(self, user: User, role: Role) -> bool:
        return True


def get_auth_provider(settings: Settings) -> AuthProvider:
    if settings.auth_mode == "open":
        return OpenAuthProvider()
    raise ValueError(f"No auth provider for AUTH_MODE={settings.auth_mode!r}")
