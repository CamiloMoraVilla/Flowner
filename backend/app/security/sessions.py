"""Sesiones en base de datos. El token solo viaja en la cookie; en la base queda su hash."""

import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import clock
from app.config import settings
from app.models import User, UserSession

# En producción la cookie lleva el prefijo `__Host-`: el navegador solo la acepta si es `Secure`,
# con `Path=/` y sin `Domain`, así que ni un subdominio ni una conexión sin cifrar pueden fijarla.
DEV_COOKIE_NAME = "flowner_session"
HOST_COOKIE_NAME = "__Host-flowner_session"
CSRF_HEADER = "X-CSRF-Token"

# La última actividad se actualiza como máximo una vez por minuto, para no escribir siempre.
_TOUCH_INTERVAL = timedelta(minutes=1)


def cookie_name() -> str:
    """Nombre de la cookie de sesión. Es el único lugar donde se decide."""
    return HOST_COOKIE_NAME if settings.is_production else DEV_COOKIE_NAME


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User, ip: str | None) -> tuple[str, UserSession]:
    """Abre una sesión nueva. Devuelve el token (solo para la cookie) y la fila guardada."""
    # Tope de sesiones abiertas por usuario: al llegar al máximo se borra la menos reciente (por
    # última actividad y, en empate, por id), en la misma transacción que abre la nueva.
    open_ids = list(
        db.scalars(
            select(UserSession.id)
            .where(UserSession.user_id == user.id)
            .order_by(UserSession.last_seen_at, UserSession.id)
        )
    )
    excess = len(open_ids) - max(settings.max_sessions_per_user, 1) + 1
    if excess > 0:
        db.execute(delete(UserSession).where(UserSession.id.in_(open_ids[:excess])))

    token = secrets.token_urlsafe(32)
    now = clock.now()
    row = UserSession(
        user_id=user.id,
        token_hash=_hash_token(token),
        csrf_token=secrets.token_urlsafe(32),
        created_at=now,
        last_seen_at=now,
        ip=ip,
    )
    db.add(row)
    db.flush()
    return token, row


def get_valid_session(db: Session, token: str) -> tuple[UserSession, User] | None:
    """Devuelve la sesión y su usuario si el token es válido; si venció o no existe, `None`.

    Una sesión vencida o de un usuario desactivado se borra.
    """
    row = db.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(token)))
    if row is None:
        return None

    now = clock.now()
    idle_limit = timedelta(minutes=settings.session_idle_minutes)
    absolute_limit = timedelta(hours=settings.session_absolute_hours)
    user = db.get(User, row.user_id)
    if (
        user is None
        or not user.is_active
        or now - row.last_seen_at > idle_limit
        or now - row.created_at > absolute_limit
    ):
        db.delete(row)
        db.commit()
        return None

    if now - row.last_seen_at > _TOUCH_INTERVAL:
        row.last_seen_at = now
        db.commit()
    return row, user


def purge_expired(db: Session) -> None:
    """Borra las sesiones vencidas que nadie volvió a presentar, para que la tabla no crezca."""
    now = clock.now()
    db.execute(
        delete(UserSession).where(
            (UserSession.last_seen_at < now - timedelta(minutes=settings.session_idle_minutes))
            | (UserSession.created_at < now - timedelta(hours=settings.session_absolute_hours))
        )
    )


def delete_session(db: Session, token: str) -> None:
    db.execute(delete(UserSession).where(UserSession.token_hash == _hash_token(token)))


def delete_user_sessions(db: Session, user_id: int, *, except_id: int | None = None) -> None:
    """Cierra las sesiones de un usuario (al desactivarlo o cambiar su contraseña).

    Con `except_id` conserva esa sesión, la de quien acaba de cambiar su propia contraseña.
    """
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if except_id is not None:
        stmt = stmt.where(UserSession.id != except_id)
    db.execute(stmt)


def csrf_matches(row: UserSession, supplied: str | None) -> bool:
    """Compara el token CSRF recibido con el de la sesión, en tiempo constante."""
    if not supplied:
        return False
    return secrets.compare_digest(row.csrf_token.encode(), supplied.encode())
