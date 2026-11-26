"""Tipos de tarea Bot, Migración y Fix (antes Tarea y Fix).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-25

Hasta aquí `tasks.type` valía `task` o `fix`. Ahora vale `bot`, `migration` o `fix`: `bot` es el
antiguo `task` y `migration` es nuevo (se planifica por categoría igual que el Bot). Esta migración:

- ensancha `tasks.type` de 8 a 16 caracteres (`migration` tiene 9 y PostgreSQL lo rechazaría);
- convierte los `task` existentes en `bot`;
- reescribe `ck_tasks_type_valid` (`bot`, `migration`, `fix`) y `ck_tasks_type_fields` (`bot` y
  `migration` llevan categoría de 1 a 4 y no llevan días de Fix; `fix` lleva sus días y no lleva
  categoría);
- reescribe en `test_runs.previous_cycle` (instantánea JSON de la vuelta anterior de una prueba
  fallida) el `type` `task` como `bot`. Se hace desde Python, fila por fila, para que sirva igual en
  SQLite y en PostgreSQL.

En el modo sin conexión (`--sql`) esa reescritura sale como un `UPDATE` equivalente de PostgreSQL.

La bajada convierte `migration` y `bot` en `task` (una Migración conserva su categoría), restaura la
longitud y las restricciones anteriores y devuelve `bot` a `task` en `previous_cycle`. `audit_log`
no se toca (es de solo inserción y conserva los `task` históricos).

Está escrita a mano. Usa operaciones por lotes (`batch_alter_table`) porque SQLite no puede cambiar
restricciones con `ALTER TABLE`; en PostgreSQL se traducen a `ALTER TABLE` normales. Los `IS NOT
NULL` son explícitos: un CHECK cuyo resultado es NULL se acepta. Los datos se convierten ENTRE los
dos lotes: tras soltar las restricciones viejas y antes de crear las nuevas.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mismo tope que `MAX_FIX_DAYS` en `app/models/task.py`.
_MAX_FIX_DAYS = 3650

_TYPE_VALID = "type IN ('bot', 'migration', 'fix')"
_TYPE_VALID_V1 = "type IN ('task', 'fix')"
_FIX_FIELDS = (
    f"(type = 'fix' AND fix_days IS NOT NULL AND fix_days BETWEEN 1 AND {_MAX_FIX_DAYS} "
    "AND category IS NULL)"
)
_TYPE_FIELDS = (
    "(type IN ('bot', 'migration') AND category IS NOT NULL AND category BETWEEN 1 AND 4 "
    f"AND fix_days IS NULL) OR {_FIX_FIELDS}"
)
_TYPE_FIELDS_V1 = (
    "(type = 'task' AND category IS NOT NULL AND category BETWEEN 1 AND 4 "
    f"AND fix_days IS NULL) OR {_FIX_FIELDS}"
)

_test_runs = sa.table(
    "test_runs",
    sa.column("id", sa.Integer),
    sa.column("previous_cycle", sa.JSON(none_as_null=True)),
)


# Sentencias de PostgreSQL para el modo sin conexión (`--sql`), una por cambio de nombre. Son
# literales completos: nada se arma con datos externos.
_OFFLINE_REWRITE = {
    ("task", "bot"): (
        "UPDATE test_runs SET previous_cycle = "
        '(previous_cycle::jsonb || \'{"type": "bot"}\'::jsonb)::json '
        "WHERE previous_cycle->>'type' = 'task'"
    ),
    ("bot", "task"): (
        "UPDATE test_runs SET previous_cycle = "
        '(previous_cycle::jsonb || \'{"type": "task"}\'::jsonb)::json '
        "WHERE previous_cycle->>'type' = 'bot'"
    ),
    ("migration", "task"): (
        "UPDATE test_runs SET previous_cycle = "
        '(previous_cycle::jsonb || \'{"type": "task"}\'::jsonb)::json '
        "WHERE previous_cycle->>'type' = 'migration'"
    ),
}


def _rewrite_previous_cycle(old: str, new: str) -> None:
    """Cambia el `type` de las instantáneas `previous_cycle` que valen `old` por `new`."""
    if context.is_offline_mode():
        # Sin conexión no se pueden leer filas: se emite el SQL equivalente de PostgreSQL (la
        # única base que se migra generando el script; SQLite siempre se migra en línea).
        op.execute(_OFFLINE_REWRITE[(old, new)])
        return
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(_test_runs.c.id, _test_runs.c.previous_cycle).where(
            _test_runs.c.previous_cycle.is_not(None)
        )
    ).all()
    for row_id, cycle in rows:
        if isinstance(cycle, dict) and cycle.get("type") == old:
            bind.execute(
                sa.update(_test_runs)
                .where(_test_runs.c.id == row_id)
                .values(previous_cycle={**cycle, "type": new})
            )


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint(op.f("ck_tasks_type_fields"), type_="check")
        batch.drop_constraint(op.f("ck_tasks_type_valid"), type_="check")
        batch.alter_column(
            "type",
            existing_type=sa.String(length=8),
            type_=sa.String(length=16),
            existing_nullable=False,
        )

    op.execute("UPDATE tasks SET type = 'bot' WHERE type = 'task'")
    _rewrite_previous_cycle("task", "bot")

    with op.batch_alter_table("tasks") as batch:
        batch.create_check_constraint(op.f("ck_tasks_type_valid"), _TYPE_VALID)
        batch.create_check_constraint(op.f("ck_tasks_type_fields"), _TYPE_FIELDS)


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint(op.f("ck_tasks_type_fields"), type_="check")
        batch.drop_constraint(op.f("ck_tasks_type_valid"), type_="check")

    # La versión anterior solo conoce `task`: Bot y Migración vuelven a serlo (la categoría se
    # conserva; una Migración deja de distinguirse de un Bot).
    op.execute("UPDATE tasks SET type = 'task' WHERE type IN ('bot', 'migration')")
    _rewrite_previous_cycle("bot", "task")
    _rewrite_previous_cycle("migration", "task")

    with op.batch_alter_table("tasks") as batch:
        batch.alter_column(
            "type",
            existing_type=sa.String(length=16),
            type_=sa.String(length=8),
            existing_nullable=False,
        )
        batch.create_check_constraint(op.f("ck_tasks_type_valid"), _TYPE_VALID_V1)
        batch.create_check_constraint(op.f("ck_tasks_type_fields"), _TYPE_FIELDS_V1)
