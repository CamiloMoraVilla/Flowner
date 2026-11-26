"""Cierre de las tareas: fecha (`closed_on`) y resultado (`closed_outcome`).

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-24

El dashboard y la lista de tareas cerradas necesitan saber CUÁNDO se cerró cada tarea y CÓMO: entregada
(`delivered`, aprobada en pruebas o cerrada sin pruebas) o cancelada (`cancelled`, que no cuenta como
entregada). Esta migración:

- agrega `tasks.closed_on` (DATE) y `tasks.closed_outcome` (VARCHAR 16), ambas nulas;
- rellena lo ya cerrado ANTES de crear la restricción: con una prueba aprobada, `delivered` y la
  fecha de la última prueba aprobada (`max(resolved_on)`); sin ella, `delivered` y
  `coalesce(end_date, start_date)`;
- crea `ck_tasks_closed_outcome_valid` y `ck_tasks_closed_complete` (una tarea Cerrada lleva los dos
  campos y las demás ninguno; los `IS NOT NULL` son explícitos porque un CHECK cuyo resultado es
  NULL se acepta);
- crea el índice parcial `ix_tasks_closed_on` (solo filas cerradas).

La bajada quita el índice, las restricciones y las dos columnas (el cierre se pierde; la auditoría
conserva el hecho).

Está escrita a mano. Usa operaciones por lotes (`batch_alter_table`) porque SQLite no puede cambiar
restricciones con `ALTER TABLE`; en PostgreSQL se traducen a `ALTER TABLE` normales. Los
disparadores de `audit_log` no se tocan: están en otra tabla.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OUTCOME_VALID = "closed_outcome IS NULL OR closed_outcome IN ('delivered', 'cancelled')"
_CLOSED_COMPLETE = (
    "(status = 'closed' AND closed_on IS NOT NULL AND closed_outcome IS NOT NULL) OR "
    "(status <> 'closed' AND closed_on IS NULL AND closed_outcome IS NULL)"
)

# Lo ya cerrado antes de esta migración se considera entregado. La fecha es la de la última
# prueba aprobada y, si no hay (se cerró a mano sin pruebas), la de fin o, en su defecto, la de
# inicio.
_BACKFILL = (
    "UPDATE tasks SET closed_outcome = 'delivered', closed_on = COALESCE("
    "(SELECT MAX(test_runs.resolved_on) FROM test_runs "
    "WHERE test_runs.task_id = tasks.id AND test_runs.result = 'passed'), "
    "tasks.end_date, tasks.start_date) "
    "WHERE status = 'closed'"
)


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("closed_on", sa.Date(), nullable=True))
        batch.add_column(sa.Column("closed_outcome", sa.String(length=16), nullable=True))

    op.execute(_BACKFILL)

    with op.batch_alter_table("tasks") as batch:
        batch.create_check_constraint(op.f("ck_tasks_closed_outcome_valid"), _OUTCOME_VALID)
        batch.create_check_constraint(op.f("ck_tasks_closed_complete"), _CLOSED_COMPLETE)

    op.create_index(
        "ix_tasks_closed_on",
        "tasks",
        ["closed_on"],
        sqlite_where=sa.text("status = 'closed'"),
        postgresql_where=sa.text("status = 'closed'"),
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_closed_on", table_name="tasks")
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint(op.f("ck_tasks_closed_complete"), type_="check")
        batch.drop_constraint(op.f("ck_tasks_closed_outcome_valid"), type_="check")
        batch.drop_column("closed_outcome")
        batch.drop_column("closed_on")
