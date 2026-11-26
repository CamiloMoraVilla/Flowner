"""Límite de intentos fallidos de inicio de sesión: por pareja (correo, dirección), por dirección
y un techo por correo entre todas las direcciones.

El intento se registra como fallido ANTES de verificar la contraseña y se corrige a correcto si
acierta. Así, las peticiones simultáneas ya ven los intentos en curso y no pueden probar muchas
contraseñas a la vez mientras Argon2 tarda en responder.

Por qué tres límites: si el bloqueo fuera solo por correo, cualquiera que conozca el correo de un
compañero lo dejaría fuera con cinco intentos a propósito. Con la pareja (correo, dirección) quien
se equivoca (o ataca) queda bloqueado él, no los demás; el límite por dirección frena a quien
prueba muchos correos desde un mismo sitio; y el techo por correo (30 por ventana, entre todas las
direcciones) frena un ataque repartido entre muchas direcciones. Quien tiene la contraseña
correcta y no está bloqueado como pareja ni por dirección entra mientras no se supere el techo.
"""

from datetime import timedelta

from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.orm import Session

from app import clock
from app.config import settings
from app.models import AuditLog, LoginAttempt
from app.services import audit

# Los intentos más viejos que esto se borran: no sirven para el límite y la tabla no debe crecer.
_RETENTION = timedelta(days=1)

SCOPE_PAIR = "pair"
SCOPE_IP = "ip"
SCOPE_EMAIL = "email"
BLOCKED_ACTION = "auth.login_blocked"


def _window_start():
    return clock.now() - timedelta(minutes=settings.login_window_minutes)


def _failures(db: Session, *who: ColumnElement[bool]) -> int:
    count = db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(*who, LoginAttempt.succeeded.is_(False), LoginAttempt.created_at >= _window_start())
    )
    return count or 0


def _ip_is(ip: str | None) -> ColumnElement[bool]:
    return LoginAttempt.ip.is_(None) if ip is None else LoginAttempt.ip == ip


def block_reason(db: Session, key: str, ip: str | None) -> str | None:
    """Por qué está bloqueado quien intenta entrar (`pair`, `ip` o `email`), o `None`.

    `pair`: demasiados fallos del mismo correo desde la misma dirección; `ip`: demasiados fallos
    desde la dirección (con cualquier correo); `email`: el techo de ese correo entre todas las
    direcciones.
    """
    if _failures(db, LoginAttempt.email == key, _ip_is(ip)) >= settings.login_max_attempts:
        return SCOPE_PAIR
    if (
        ip is not None
        and _failures(db, LoginAttempt.ip == ip) >= settings.login_max_attempts_per_ip
    ):
        return SCOPE_IP
    if _failures(db, LoginAttempt.email == key) >= settings.login_max_attempts_per_email:
        return SCOPE_EMAIL
    return None


def is_blocked(db: Session, key: str, ip: str | None) -> bool:
    """True si la clave (correo o usuario) desde esa dirección está bloqueada."""
    return block_reason(db, key, ip) is not None


def record_block(db: Session, key: str, ip: str | None, scope: str) -> bool:
    """Deja en la auditoría el PRIMER bloqueo de cada pareja (correo, dirección, motivo) en la
    ventana (`auth.login_blocked`; sin contraseñas). Los siguientes intentos bloqueados no
    repiten la fila. Quien llama hace el commit. Devuelve True si agregó la fila.
    """
    rows = db.scalars(
        select(AuditLog).where(
            AuditLog.action == BLOCKED_ACTION,
            AuditLog.created_at >= _window_start(),
            AuditLog.ip.is_(None) if ip is None else AuditLog.ip == ip,
        )
    )
    if any(row.detail.get("email") == key and row.detail.get("scope") == scope for row in rows):
        return False
    audit.record(db, BLOCKED_ACTION, detail={"email": key, "scope": scope}, ip=ip)
    return True


def start_attempt(db: Session, key: str, ip: str | None) -> LoginAttempt:
    """Registra el intento como fallido y lo confirma de inmediato; `succeed` lo corrige."""
    attempt = LoginAttempt(email=key, ip=ip, succeeded=False)
    db.add(attempt)
    db.commit()
    return attempt


def succeed(db: Session, attempt: LoginAttempt) -> None:
    attempt.succeeded = True  # quien llama confirma la transacción


def purge_old(db: Session) -> None:
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < clock.now() - _RETENTION))
