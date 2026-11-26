"""Registro de auditoría. Solo inserta; la base de datos rechaza editar o borrar filas."""

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog

# Si el nombre de una clave del detalle sugiere un secreto, se rechaza: la auditoría no guarda
# contraseñas, tokens ni hashes.
_FORBIDDEN_KEY_PARTS = ("password", "token", "secret", "hash")


def _check_detail(value: Any) -> None:
    if isinstance(value, dict):
        for key, inner in value.items():
            if any(part in str(key).lower() for part in _FORBIDDEN_KEY_PARTS):
                raise ValueError(f"El detalle de auditoría no puede incluir la clave {key!r}")
            _check_detail(inner)
    elif isinstance(value, list | tuple):
        for inner in value:
            _check_detail(inner)


def record(
    db: Session,
    action: str,
    *,
    user_id: int | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    detail: dict[str, Any] | None = None,
    ip: str | None = None,
) -> AuditLog:
    """Agrega una fila a la auditoría en la transacción actual; quien llama hace el commit."""
    detail = detail or {}
    _check_detail(detail)
    row = AuditLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        detail=detail,
        ip=ip,
    )
    db.add(row)
    return row
