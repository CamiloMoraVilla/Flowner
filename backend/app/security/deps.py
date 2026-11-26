"""Dependencias de FastAPI: sesión, usuario actual, roles y token CSRF.

Toda ruta, salvo el login y `/health`, depende de `get_current_session` (directa o
indirectamente). La prueba `tests/test_permissions.py` lo comprueba recorriendo las rutas.
"""

from collections.abc import Callable
from typing import Literal

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User, UserSession
from app.security.sessions import CSRF_HEADER, cookie_name, csrf_matches, get_valid_session

Role = Literal["admin", "developer"]

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_current_session(
    request: Request,
    db: Session = Depends(get_db),
    # Se declara como parámetro para que la documentación interactiva (/docs) muestre el campo
    # y se pueda probar `POST` y `PATCH`; el valor sale de la respuesta del login o de /auth/me.
    csrf_token: str | None = Header(
        default=None,
        alias=CSRF_HEADER,
        description="Token CSRF de la sesión. Obligatorio en POST y PATCH.",
    ),
) -> tuple[UserSession, User]:
    """Exige una sesión válida (401) y, en métodos que modifican datos, el token CSRF (403)."""
    token = request.cookies.get(cookie_name())
    found = get_valid_session(db, token) if token else None
    if found is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Debes iniciar sesión.")

    row, _user = found
    if request.method not in _SAFE_METHODS and not csrf_matches(row, csrf_token):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Falta el token de seguridad o no es válido. Vuelve a entrar.",
        )
    return found


def current_user(found: tuple[UserSession, User] = Depends(get_current_session)) -> User:
    return found[1]


def require_roles(*roles: Role) -> Callable[..., User]:
    """Dependencia que deja pasar solo a quien tenga alguno de los roles indicados."""

    def dependency(user: User = Depends(current_user)) -> User:
        allowed = ("admin" in roles and user.is_admin) or (
            "developer" in roles and user.is_developer
        )
        if not allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No tienes permiso para esta acción.")
        return user

    return dependency


require_admin = require_roles("admin")
