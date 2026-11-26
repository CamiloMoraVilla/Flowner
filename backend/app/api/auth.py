from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.common import client_ip
from app.config import settings
from app.db import get_db
from app.models import User, UserSession
from app.schemas.auth import ChangePasswordIn, LoginIn, SessionOut
from app.schemas.user import UserOut
from app.security.deps import get_current_session
from app.security.sessions import cookie_name
from app.services import accounts

router = APIRouter(prefix="/auth", tags=["auth"])


def _session_out(user: User, row: UserSession) -> SessionOut:
    return SessionOut(user=UserOut.model_validate(user), csrf_token=row.csrf_token)


@router.post("/login", response_model=SessionOut)
def login(
    body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)
) -> SessionOut:
    """Abre la sesión. Es la única ruta, junto con `/health`, que no exige sesión previa."""
    token, row, user = accounts.login(db, body.email, body.password, client_ip(request))
    response.set_cookie(
        cookie_name(),
        token,
        max_age=settings.session_absolute_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=settings.is_production,
        path="/",
    )
    return _session_out(user, row)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    found: tuple[UserSession, User] = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> None:
    accounts.logout(db, request.cookies.get(cookie_name()), found[1], client_ip(request))
    response.delete_cookie(
        cookie_name(),
        httponly=True,
        samesite="strict",
        secure=settings.is_production,
        path="/",
    )


@router.get("/me", response_model=SessionOut)
def me(found: tuple[UserSession, User] = Depends(get_current_session)) -> SessionOut:
    row, user = found
    return _session_out(user, row)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: ChangePasswordIn,
    request: Request,
    found: tuple[UserSession, User] = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> None:
    row, user = found
    accounts.change_password(
        db, user, row, body.current_password, body.new_password, client_ip(request)
    )
