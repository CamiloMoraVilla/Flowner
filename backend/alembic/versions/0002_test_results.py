"""Resultado de las pruebas: fecha efectiva, días de corrección y vuelta anterior.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-18

Agrega a `test_runs` tres columnas y cambia las restricciones: un resultado lleva siempre quién lo
registró, cuándo y su fecha efectiva; una prueba fallida lleva además los días de corrección y la
instantánea de la vuelta anterior, y una aprobada no lleva ninguno de los dos.

Está escrita a mano. Usa operaciones por lotes (`batch_alter_table`) porque SQLite no puede
cambiar restricciones con `ALTER TABLE`; en PostgreSQL se traducen a `ALTER TABLE` normales.
Los `IS NOT NULL` son explícitos: un CHECK cuyo resultado es NULL se acepta.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mismo tope que `MAX_FIX_DAYS` en `app/models/task.py`.
_MAX_CORRECTION_DAYS = 3650

_RESULT_COMPLETE = (
    "(result IS NULL AND registered_by_id IS NULL AND registered_at IS NULL "
    "AND resolved_on IS NULL AND correction_days IS NULL AND previous_cycle IS NULL) OR "
    "(result IS NOT NULL AND registered_by_id IS NOT NULL AND registered_at IS NOT NULL "
    "AND resolved_on IS NOT NULL AND "
    "((result = 'failed' AND correction_days IS NOT NULL "
    f"AND correction_days BETWEEN 1 AND {_MAX_CORRECTION_DAYS} AND previous_cycle IS NOT NULL) OR "
    "(result = 'passed' AND correction_days IS NULL AND previous_cycle IS NULL)))"
)
_RESULT_COMPLETE_V1 = (
    "(result IS NULL AND registered_by_id IS NULL AND registered_at IS NULL) OR "
    "(result IS NOT NULL AND registered_by_id IS NOT NULL AND registered_at IS NOT NULL)"
)
_RESOLVED_AFTER_ENTRY = "resolved_on IS NULL OR resolved_on >= entered_on"


def upgrade() -> None:
    with op.batch_alter_table("test_runs") as batch:
        batch.add_column(sa.Column("resolved_on", sa.Date(), nullable=True))
        batch.add_column(sa.Column("correction_days", sa.SmallInteger(), nullable=True))
        batch.add_column(sa.Column("previous_cycle", sa.JSON(none_as_null=True), nullable=True))
        batch.drop_constraint(op.f("ck_test_runs_result_complete"), type_="check")

    # Las pruebas con resultado de la versión anterior no tienen fecha efectiva ni (si fallaron)
    # días de corrección: se completan con lo más cercano que se sabe (la fecha en que se
    # registró, sin bajar del ingreso) para que cumplan las reglas nuevas.
    op.execute(
        "UPDATE test_runs SET resolved_on = CASE WHEN date(registered_at) >= entered_on "
        "THEN date(registered_at) ELSE entered_on END "
        "WHERE result IS NOT NULL"
        if op.get_context().dialect.name == "sqlite"
        # En PostgreSQL `::date` sobre un timestamptz usa la zona de la sesión; se fija UTC para
        # que el resultado no dependa de ella (en SQLite `date()` ya es UTC). Los valores que se
        # inventan para filas heredadas son una aproximación: no había datos reales todavía.
        else "UPDATE test_runs SET resolved_on = "
        "GREATEST((registered_at AT TIME ZONE 'UTC')::date, entered_on) "
        "WHERE result IS NOT NULL"
    )
    op.execute(
        "UPDATE test_runs SET correction_days = 1, previous_cycle = '{}' WHERE result = 'failed'"
    )

    with op.batch_alter_table("test_runs") as batch:
        batch.create_check_constraint(op.f("ck_test_runs_result_complete"), _RESULT_COMPLETE)
        batch.create_check_constraint(
            op.f("ck_test_runs_resolved_after_entry"), _RESOLVED_AFTER_ENTRY
        )


def downgrade() -> None:
    with op.batch_alter_table("test_runs") as batch:
        batch.drop_constraint(op.f("ck_test_runs_resolved_after_entry"), type_="check")
        batch.drop_constraint(op.f("ck_test_runs_result_complete"), type_="check")
        batch.create_check_constraint(op.f("ck_test_runs_result_complete"), _RESULT_COMPLETE_V1)
        batch.drop_column("previous_cycle")
        batch.drop_column("correction_days")
        batch.drop_column("resolved_on")
