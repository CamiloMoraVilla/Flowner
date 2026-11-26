from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app import clock
from app.db import Base, UTCDateTime


class AuditLog(Base):
    """Registro de auditoría. Solo se inserta: la base rechaza editar o borrar filas.

    La protección son disparadores (triggers) creados en la migración inicial; ver
    `alembic/versions`. Atención: en SQLite, una migración futura que modifique esta tabla la
    recrea y pierde los disparadores; esa migración debe volver a crearlos.
    `tests/test_models.py` (auditoría de solo inserción) falla si eso ocurre.
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_created_at", "created_at"),
        Index("ix_audit_log_action", "action"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Vacío cuando quien actúa no se identificó (por ejemplo, un inicio de sesión fallido).
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    action: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[int | None]
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ip: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=clock.default_now)
