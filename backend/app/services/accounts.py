"""Reglas de negocio de acceso, usuarios y clientes. La API solo valida y delega aquí."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import ServiceError
from app.models import Client, User, UserSession
from app.schemas.password_policy import validate_password_strength
from app.security import sessions
from app.security.passwords import (
    hash_password,
    needs_rehash,
    validate_password_policy,
    verify_dummy,
    verify_password,
)
from app.services import audit, login_throttle

BAD_LOGIN = "Correo o contraseña incorrectos."


def normalize_email(email: str) -> str:
    return email.strip().lower()


# --- Inicio y cierre de sesión -----------------------------------------------------------------


def login(db: Session, email: str, password: str, ip: str | None) -> tuple[str, UserSession, User]:
    """Inicia sesión. Devuelve el token (solo para la cookie), la sesión y el usuario."""
    email = normalize_email(email)
    login_throttle.purge_old(db)
    sessions.purge_expired(db)

    reason = login_throttle.block_reason(db, email, ip)
    if reason is not None:
        if login_throttle.record_block(db, email, ip, reason):
            db.commit()
        raise ServiceError(
            429,
            "Demasiados intentos fallidos. Espera unos minutos e inténtalo de nuevo.",
            headers={"Retry-After": str(settings.login_window_minutes * 60)},
        )

    # El intento queda registrado (como fallido) antes de la verificación lenta de Argon2.
    attempt = login_throttle.start_attempt(db, email, ip)

    user = db.scalar(select(User).where(User.email == email))
    if user is not None and user.is_active:
        valid = verify_password(user.password_hash, password)
    else:
        # Mismo tiempo de respuesta si el correo no existe o la cuenta está desactivada.
        verify_dummy(password)
        valid = False

    if not valid or user is None:
        audit.record(
            db,
            "auth.login_failed",
            user_id=user.id if user else None,
            detail={"email": email},
            ip=ip,
        )
        db.commit()
        # Mismo mensaje para correo inexistente, cuenta desactivada y contraseña incorrecta.
        raise ServiceError(401, BAD_LOGIN)

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    login_throttle.succeed(db, attempt)
    token, row = sessions.create_session(db, user, ip)
    audit.record(db, "auth.login", user_id=user.id, entity_type="user", entity_id=user.id, ip=ip)
    db.commit()
    return token, row, user


def logout(db: Session, token: str | None, user: User, ip: str | None) -> None:
    if token:
        sessions.delete_session(db, token)
    audit.record(db, "auth.logout", user_id=user.id, entity_type="user", entity_id=user.id, ip=ip)
    db.commit()


def change_password(
    db: Session,
    user: User,
    session_row: UserSession,
    current_password: str,
    new_password: str,
    ip: str | None,
) -> None:
    """Cambia la contraseña propia. Cierra las demás sesiones del usuario."""
    # Clave propia (el id, no el correo): equivocarse aquí no debe bloquear el inicio de sesión.
    key = f"user:{user.id}"
    if login_throttle.is_blocked(db, key, ip):
        raise ServiceError(429, "Demasiados intentos fallidos. Espera unos minutos.")

    attempt = login_throttle.start_attempt(db, key, ip)
    if not verify_password(user.password_hash, current_password):
        audit.record(
            db,
            "auth.password_change_failed",
            user_id=user.id,
            entity_type="user",
            entity_id=user.id,
            ip=ip,
        )
        db.commit()
        raise ServiceError(400, "La contraseña actual no es correcta.")

    try:
        validate_password_policy(new_password)
        validate_password_strength(new_password, user.email)
    except ValueError as error:
        raise ServiceError(422, str(error)) from error

    login_throttle.succeed(db, attempt)
    user.password_hash = hash_password(new_password)
    sessions.delete_user_sessions(db, user.id, except_id=session_row.id)
    audit.record(
        db, "auth.password_changed", user_id=user.id, entity_type="user", entity_id=user.id, ip=ip
    )
    db.commit()


# --- Usuarios ----------------------------------------------------------------------------------


def _get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise ServiceError(404, "Usuario no encontrado.")
    return user


def _email_taken(db: Session, email: str, *, except_id: int | None = None) -> bool:
    stmt = select(func.count()).select_from(User).where(User.email == email)
    if except_id is not None:
        stmt = stmt.where(User.id != except_id)
    return bool(db.scalar(stmt))


def list_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(User.name, User.id)))


def create_user(
    db: Session,
    actor_id: int | None,
    *,
    name: str,
    email: str,
    password: str,
    is_admin: bool,
    is_developer: bool,
    ip: str | None,
    via: str = "api",
) -> User:
    email = normalize_email(email)
    try:
        validate_password_policy(password)
        validate_password_strength(password, email)
    except ValueError as error:
        raise ServiceError(422, str(error)) from error
    if not (is_admin or is_developer):
        raise ServiceError(422, "El usuario debe tener al menos un rol.")
    if _email_taken(db, email):
        raise ServiceError(409, "Ya existe un usuario con ese correo.")

    user = User(
        name=name.strip(),
        email=email,
        password_hash=hash_password(password),
        is_admin=is_admin,
        is_developer=is_developer,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise ServiceError(409, "Ya existe un usuario con ese correo.") from error
    audit.record(
        db,
        "user.created",
        user_id=actor_id,
        entity_type="user",
        entity_id=user.id,
        detail={
            "email": email,
            "is_admin": is_admin,
            "is_developer": is_developer,
            "via": via,
        },
        ip=ip,
    )
    db.commit()
    return user


def _other_active_admins(db: Session, user_id: int) -> int:
    # `FOR UPDATE` bloquea esas filas en PostgreSQL hasta el commit: dos administradores que se
    # quiten el rol a la vez no pueden dejar el sistema sin ninguno. SQLite lo ignora, pero
    # allí las escrituras ya son una a la vez.
    rows = db.scalars(
        select(User.id)
        .where(User.is_admin.is_(True), User.is_active.is_(True), User.id != user_id)
        .with_for_update()
    )
    return len(list(rows))


def update_user(
    db: Session, actor_id: int, user_id: int, changes: dict[str, Any], ip: str | None
) -> User:
    """Aplica solo los campos presentes en `changes`. Nunca se borran usuarios: se desactivan."""
    user = _get_user(db, user_id)
    before = {
        "name": user.name,
        "email": user.email,
        "is_admin": user.is_admin,
        "is_developer": user.is_developer,
        "is_active": user.is_active,
    }
    after = dict(before)
    for field in before:
        if field in changes and changes[field] is not None:
            after[field] = changes[field]
    after["email"] = normalize_email(after["email"])
    after["name"] = after["name"].strip()

    if not (after["is_admin"] or after["is_developer"]):
        raise ServiceError(422, "El usuario debe tener al menos un rol.")
    if after["email"] != before["email"] and _email_taken(db, after["email"], except_id=user.id):
        raise ServiceError(409, "Ya existe un usuario con ese correo.")

    was_active_admin = before["is_admin"] and before["is_active"]
    stays_active_admin = after["is_admin"] and after["is_active"]
    if was_active_admin and not stays_active_admin and _other_active_admins(db, user.id) == 0:
        raise ServiceError(409, "Debe quedar al menos un administrador activo.")

    password = changes.get("password")
    if password is not None:
        try:
            validate_password_policy(password)
            validate_password_strength(password, after["email"])
        except ValueError as error:
            raise ServiceError(422, str(error)) from error

    changed = {k: [before[k], after[k]] for k in before if before[k] != after[k]}
    fields = list(changed)
    for field, value in after.items():
        setattr(user, field, value)
    if password is not None:
        user.password_hash = hash_password(password)
        fields.append("password")  # solo se registra que cambió, nunca su valor

    # Quien pierde acceso o recibe una contraseña nueva debe volver a entrar.
    if password is not None or (before["is_active"] and not after["is_active"]):
        sessions.delete_user_sessions(db, user.id)

    try:
        audit.record(
            db,
            "user.updated",
            user_id=actor_id,
            entity_type="user",
            entity_id=user.id,
            detail={"fields": fields, "changes": changed},
            ip=ip,
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise ServiceError(409, "Ya existe un usuario con ese correo.") from error
    return user


# --- Clientes ----------------------------------------------------------------------------------


def list_clients(db: Session) -> list[Client]:
    return list(db.scalars(select(Client).order_by(Client.name, Client.id)))


def _client_name_taken(db: Session, name: str, *, except_id: int | None = None) -> bool:
    stmt = select(func.count()).select_from(Client).where(func.lower(Client.name) == name.lower())
    if except_id is not None:
        stmt = stmt.where(Client.id != except_id)
    return bool(db.scalar(stmt))


def create_client(db: Session, actor_id: int, name: str, ip: str | None) -> Client:
    name = name.strip()
    if _client_name_taken(db, name):
        raise ServiceError(409, "Ya existe un cliente con ese nombre.")
    client = Client(name=name)
    db.add(client)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise ServiceError(409, "Ya existe un cliente con ese nombre.") from error
    audit.record(
        db,
        "client.created",
        user_id=actor_id,
        entity_type="client",
        entity_id=client.id,
        detail={"name": name},
        ip=ip,
    )
    db.commit()
    return client


def update_client(
    db: Session, actor_id: int, client_id: int, changes: dict[str, Any], ip: str | None
) -> Client:
    client = db.get(Client, client_id)
    if client is None:
        raise ServiceError(404, "Cliente no encontrado.")

    before = {"name": client.name, "is_active": client.is_active}
    after = dict(before)
    for field in before:
        if field in changes and changes[field] is not None:
            after[field] = changes[field]
    after["name"] = after["name"].strip()

    if after["name"] != before["name"] and _client_name_taken(
        db, after["name"], except_id=client.id
    ):
        raise ServiceError(409, "Ya existe un cliente con ese nombre.")

    changed = {k: [before[k], after[k]] for k in before if before[k] != after[k]}
    for field, value in after.items():
        setattr(client, field, value)
    try:
        audit.record(
            db,
            "client.updated",
            user_id=actor_id,
            entity_type="client",
            entity_id=client.id,
            detail={"fields": list(changed), "changes": changed},
            ip=ip,
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise ServiceError(409, "Ya existe un cliente con ese nombre.") from error
    return client
