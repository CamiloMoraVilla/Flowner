"""Resultado de prueba «cancelada» (cambio manual de estado del líder).

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-20

El líder puede sacar una tarea de pruebas o cerrarla a mano; la prueba abierta queda con el
resultado `cancelled`. Esta migración:

- ensancha `test_runs.result` de 8 a 16 caracteres (`cancelled` tiene 9 y PostgreSQL lo rechazaría);
- acepta `cancelled` en `ck_test_runs_result_valid`;
- hace que `ck_test_runs_result_complete` trate `cancelled` como `passed`: lleva quién lo
  registró, cuándo y su fecha efectiva, y no lleva días de corrección ni vuelta anterior.

La bajada BORRA las pruebas `cancelled` (la versión anterior no sabe representarlas: no son ni
aprobadas ni fallidas). La tarea no cambia; solo se pierde esa fila del historial de pruebas (la
auditoría `task.status_changed` conserva el hecho). Después de bajar, una tarea que había salido de
pruebas por cancelación queda sin esa prueba y puede volver a pasar por ellas con normalidad.

Está escrita a mano. Usa operaciones por lotes (`batch_alter_table`) porque SQLite no puede
cambiar restricciones con `ALTER TABLE`; en PostgreSQL se traducen a `ALTER TABLE` normales.
Los `IS NOT NULL` son explícitos: un CHECK cuyo resultado es NULL se acepta.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mismo tope que `MAX_FIX_DAYS` en `app/models/task.py`.
_MAX_CORRECTION_DAYS = 3650

_RESULT_VALID = "result IS NULL OR result IN ('passed', 'failed', 'cancelled')"
_RESULT_VALID_V2 = "result IS NULL OR result IN ('passed', 'failed')"

_PENDING = (
    "(result IS NULL AND registered_by_id IS NULL AND registered_at IS NULL "
    "AND resolved_on IS NULL AND correction_days IS NULL AND previous_cycle IS NULL) OR "
    "(result IS NOT NULL AND registered_by_id IS NOT NULL AND registered_at IS NOT NULL "
    "AND resolved_on IS NOT NULL AND "
)
_FAILED = (
    "(result = 'failed' AND correction_days IS NOT NULL "
    f"AND correction_days BETWEEN 1 AND {_MAX_CORRECTION_DAYS} AND previous_cycle IS NOT NULL)"
)
_PASSED = "(result = 'passed' AND correction_days IS NULL AND previous_cycle IS NULL)"
_CANCELLED = "(result = 'cancelled' AND correction_days IS NULL AND previous_cycle IS NULL)"

_RESULT_COMPLETE = f"{_PENDING}({_FAILED} OR {_PASSED} OR {_CANCELLED}))"
_RESULT_COMPLETE_V2 = f"{_PENDING}({_FAILED} OR {_PASSED}))"


def upgrade() -> None:
    with op.batch_alter_table("test_runs") as batch:
        batch.drop_constraint(op.f("ck_test_runs_result_complete"), type_="check")
        batch.drop_constraint(op.f("ck_test_runs_result_valid"), type_="check")
        batch.alter_column(
            "result",
            existing_type=sa.String(length=8),
            type_=sa.String(length=16),
            existing_nullable=True,
        )
        batch.create_check_constraint(op.f("ck_test_runs_result_valid"), _RESULT_VALID)
        batch.create_check_constraint(op.f("ck_test_runs_result_complete"), _RESULT_COMPLETE)


def downgrade() -> None:
    # La versión anterior no admite `cancelled`: esas filas se borran antes de volver a limitar.
    op.execute("DELETE FROM test_runs WHERE result = 'cancelled'")
    with op.batch_alter_table("test_runs") as batch:
        batch.drop_constraint(op.f("ck_test_runs_result_complete"), type_="check")
        batch.drop_constraint(op.f("ck_test_runs_result_valid"), type_="check")
        batch.alter_column(
            "result",
            existing_type=sa.String(length=16),
            type_=sa.String(length=8),
            existing_nullable=True,
        )
        batch.create_check_constraint(op.f("ck_test_runs_result_valid"), _RESULT_VALID_V2)
        batch.create_check_constraint(op.f("ck_test_runs_result_complete"), _RESULT_COMPLETE_V2)
