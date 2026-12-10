"""FastAPI dependencies for the signed-in user and for role checks."""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth.sessions import resolve_session
from app.config import Settings
from app.db import get_db
from app.enums import Role
from app.models import User


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


DbSession = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


def current_user(request: Request, db: DbSession, settings: AppSettings) -> User:
    user = resolve_session(db, request.cookies.get(settings.session_cookie_name))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(*roles: Role) -> Callable[[User], User]:
    allowed = {str(role) for role in roles}

    def dependency(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Your current role cannot use this page."
            )
        return user

    return dependency


AdminUser = Annotated[User, Depends(require_role(Role.ADMIN))]
LabelerUser = Annotated[User, Depends(require_role(Role.ADMIN, Role.CLINICIAN))]
