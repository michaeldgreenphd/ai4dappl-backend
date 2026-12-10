from fastapi import APIRouter, HTTPException, Request, Response, status

from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.auth.provider import AuthProvider
from app.auth.sessions import create_session, delete_session
from app.schemas.public import LoginIn, RoleIn, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=UserOut, summary="Sign in")
def login(
    body: LoginIn, request: Request, response: Response, db: DbSession, settings: AppSettings
) -> UserOut:
    """In open login mode any non-empty username and password signs in, and the
    first login with a new username creates the user."""
    provider: AuthProvider = request.app.state.auth_provider
    user = provider.authenticate(db, body.username, body.password, body.role)
    if user is None:
        db.rollback()
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Enter a username and a password to sign in."
        )
    token = create_session(db, user, settings)
    db.commit()
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )
    return UserOut.model_validate(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Sign out")
def logout(request: Request, response: Response, db: DbSession, settings: AppSettings) -> None:
    delete_session(db, request.cookies.get(settings.session_cookie_name))
    db.commit()
    response.delete_cookie(settings.session_cookie_name, path="/")


@router.get("/me", response_model=UserOut, summary="The signed-in user")
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.post("/role", response_model=UserOut, summary="Switch role from the account menu")
def switch_role(body: RoleIn, request: Request, user: CurrentUser, db: DbSession) -> UserOut:
    provider: AuthProvider = request.app.state.auth_provider
    if not provider.can_switch_role(user, body.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot switch to this role.")
    user.role = body.role
    db.commit()
    return UserOut.model_validate(user)
