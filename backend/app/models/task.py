from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, SmallInteger, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app import clock
from app.db import Base, UTCDateTime

# Valores guardados en la base (en inglés); la interfaz los muestra en español:
# scheduled = Programada, in_progress = En desarrollo, paused = Pausada,
# testing = En pruebas, closed = Cerrada.
TASK_TYPES = ("bot", "migration", "fix")
# Tipos que se planifican por categoría (3, 6, 9 y 12 días hábiles); el Fix lleva sus días a mano.
CATEGORY_TYPES = ("bot", "migration")
TASK_STATUSES = ("scheduled", "in_progress", "paused", "testing", "closed")
TASK_PRIORITIES = ("low", "medium", "high")
# passed = aprobada, failed = fallida, cancelled = cancelada (el líder sacó la tarea de pruebas o la
# cerró a mano sin resultado: no lleva días de corrección ni vuelta anterior).
TEST_RESULTS = ("passed", "failed", "cancelled")
# Cómo terminó una tarea Cerrada: delivered = entregada (aprobada en pruebas o cerrada sin pruebas),
# cancelled = cancelada (no cuenta como entregada en ningún total).
CLOSED_OUTCOMES = ("delivered", "cancelled")

# Tope de días de un Fix, igual al de `services/workdays.py`.
MAX_FIX_DAYS = 3650


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Task(Base):
    """Tarea de desarrollo de un bot, de un cliente y de un responsable."""

    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(_in("type", TASK_TYPES), name="type_valid"),
        CheckConstraint(_in("status", TASK_STATUSES), name="status_valid"),
        CheckConstraint(_in("priority", TASK_PRIORITIES), name="priority_valid"),
        # Un Bot o una Migración exigen categoría de 1 a 4; un Fix exige sus días hábiles y no usa
        # categoría.
        # Los `IS NOT NULL` son necesarios: en SQL un CHECK que da NULL se acepta.
        CheckConstraint(
            "(type IN ('bot', 'migration') AND category IS NOT NULL AND category BETWEEN 1 AND 4 "
            "AND fix_days IS NULL) OR "
            f"(type = 'fix' AND fix_days IS NOT NULL AND fix_days BETWEEN 1 AND {MAX_FIX_DAYS} "
            "AND category IS NULL)",
            name="type_fields",
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="end_after_start"),
        CheckConstraint(
            "closed_outcome IS NULL OR " + _in("closed_outcome", CLOSED_OUTCOMES),
            name="closed_outcome_valid",
        ),
        # Una tarea Cerrada lleva siempre su fecha y su resultado de cierre; las demás, ninguno.
        # Los `IS NOT NULL` son necesarios: un CHECK que da NULL se acepta.
        CheckConstraint(
            "(status = 'closed' AND closed_on IS NOT NULL AND closed_outcome IS NOT NULL) OR "
            "(status <> 'closed' AND closed_on IS NULL AND closed_outcome IS NULL)",
            name="closed_complete",
        ),
        Index("ix_tasks_assignee_id_start_date", "assignee_id", "start_date"),
        Index("ix_tasks_status", "status"),
        Index(
            "ix_tasks_closed_on",
            "closed_on",
            sqlite_where=text("status = 'closed'"),
            postgresql_where=text("status = 'closed'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, server_default="")
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"))
    assignee_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    type: Mapped[str] = mapped_column(String(16))
    category: Mapped[int | None] = mapped_column(SmallInteger)
    fix_days: Mapped[int | None] = mapped_column(SmallInteger)
    priority: Mapped[str] = mapped_column(String(8), server_default="medium")
    status: Mapped[str] = mapped_column(String(16), server_default="scheduled")
    start_date: Mapped[date]
    # La calcula el backend; queda vacía mientras haya una pausa abierta.
    end_date: Mapped[date | None]
    # Solo en tareas Cerradas: día del cierre (fecha efectiva del resultado de la prueba o del
    # cambio de estado) y cómo terminó. Reabrir la tarea los borra.
    closed_on: Mapped[date | None]
    closed_outcome: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=clock.default_now)


class Pause(Base):
    """Tramo en que una tarea estuvo pausada. Sin `resumed_on` sigue pausada."""

    __tablename__ = "pauses"
    __table_args__ = (
        CheckConstraint("resumed_on IS NULL OR resumed_on > paused_on", name="resume_after_pause"),
        # Una sola pausa abierta por tarea.
        Index(
            "uq_pauses_one_open_per_task",
            "task_id",
            unique=True,
            sqlite_where=text("resumed_on IS NULL"),
            postgresql_where=text("resumed_on IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    paused_on: Mapped[date]
    resumed_on: Mapped[date | None]


class TestRun(Base):
    """Paso de una tarea por pruebas. Sin resultado sigue esperando la prueba."""

    __tablename__ = "test_runs"
    __test__ = False  # pytest no debe tomar esta clase como una clase de pruebas
    __table_args__ = (
        CheckConstraint("result IS NULL OR " + _in("result", TEST_RESULTS), name="result_valid"),
        # El resultado y todo lo que lo acompaña van juntos o ninguno. Una prueba fallida lleva sus
        # días de corrección y la instantánea de la vuelta anterior; una aprobada o una cancelada no
        # llevan ni lo uno ni lo otro. Los `IS NOT NULL` son necesarios: un CHECK que da NULL se
        # acepta.
        CheckConstraint(
            "(result IS NULL AND registered_by_id IS NULL AND registered_at IS NULL "
            "AND resolved_on IS NULL AND correction_days IS NULL AND previous_cycle IS NULL) OR "
            "(result IS NOT NULL AND registered_by_id IS NOT NULL AND registered_at IS NOT NULL "
            "AND resolved_on IS NOT NULL AND "
            "((result = 'failed' AND correction_days IS NOT NULL "
            f"AND correction_days BETWEEN 1 AND {MAX_FIX_DAYS} AND previous_cycle IS NOT NULL) OR "
            "(result = 'passed' AND correction_days IS NULL AND previous_cycle IS NULL) OR "
            "(result = 'cancelled' AND correction_days IS NULL AND previous_cycle IS NULL)))",
            name="result_complete",
        ),
        CheckConstraint(
            "resolved_on IS NULL OR resolved_on >= entered_on", name="resolved_after_entry"
        ),
        Index(
            "uq_test_runs_one_open_per_task",
            "task_id",
            unique=True,
            sqlite_where=text("result IS NULL"),
            postgresql_where=text("result IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    entered_on: Mapped[date]
    result: Mapped[str | None] = mapped_column(String(16))
    registered_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    registered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Fecha efectiva del resultado (puede ser pasada, nunca futura).
    resolved_on: Mapped[date | None]
    # Solo en pruebas fallidas: días de corrección de la nueva vuelta y la instantánea de la
    # vuelta anterior (tipo, categoría, fechas y pausas). `none_as_null`: sin valor es SQL NULL.
    correction_days: Mapped[int | None] = mapped_column(SmallInteger)
    previous_cycle: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))


class Comment(Base):
    """Comentario de una persona en una tarea."""

    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=clock.default_now)
