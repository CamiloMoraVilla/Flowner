"""Migración 0003 en PostgreSQL: sube y baja con datos, ensancha `result` y acepta `cancelled`.

La 0003 ensancha `test_runs.result` de 8 a 16 caracteres (`cancelled` tiene 9), acepta `cancelled`
en `ck_test_runs_result_valid` y lo trata como `passed` en `ck_test_runs_result_complete`. La bajada
BORRA las pruebas canceladas y conserva el resto.
"""

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError

from app.db import make_engine
from tests.conftest import alembic_config

_USERS = (
    "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, is_active, "
    "created_at) VALUES (1, 'Uno', 'uno@x.co', 'h', true, true, true, now())"
)
_TASK = (
    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, category, status, "
    "start_date, end_date, created_at) VALUES "
    "(:i, 'T', 1, 1, 1, 'task', 1, 'testing', '2026-11-02', '2026-11-04', now())"
)
# La misma fila con el tipo que vale desde la 0005 (Bot).
_TASK_HEAD = _TASK.replace("'task'", "'bot'")
_RUN = (
    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, registered_at, "
    "resolved_on, correction_days, previous_cycle) VALUES "
    "(:i, '2026-11-05', {values})"
)


def _seed_0002(engine):
    """Una prueba abierta (tarea 1), una aprobada (2) y una fallida (3), como las crea la 0002."""
    with engine.begin() as conn:
        conn.execute(text(_USERS))
        conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'Cliente')"))
        for task_id in (1, 2, 3):
            conn.execute(text(_TASK), {"i": task_id})
        for task_id, values in (
            (1, "NULL, NULL, NULL, NULL, NULL, NULL"),
            (2, "'passed', 1, now(), '2026-11-06', NULL, NULL"),
            (3, "'failed', 1, now(), '2026-11-06', 3, CAST('{\"type\": \"task\"}' AS json)"),
        ):
            conn.execute(text(_RUN.format(values=values)), {"i": task_id})  # noqa: S608


def _result_width(engine):
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_name = 'test_runs' AND column_name = 'result'"
            )
        ).scalar_one()


def _results(engine):
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT task_id, result FROM test_runs ORDER BY id")).all()
    return [tuple(row) for row in rows]


def test_0003_widens_the_result_column_and_accepts_cancelled(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0002")
    engine = make_engine(db_url)
    try:
        _seed_0002(engine)
        assert _result_width(engine) == 8
        # Antes de la 0003 «cancelled» no cabe en la columna (9 caracteres).
        with pytest.raises(DataError), engine.begin() as conn:
            conn.execute(
                text(_RUN.format(values="'cancelled', 1, now(), '2026-11-06', NULL, NULL")),  # noqa: S608
                {"i": 1},
            )

        command.upgrade(config, "0003")

        assert _result_width(engine) == 16
        assert _results(engine) == [(1, None), (2, "passed"), (3, "failed")]  # datos intactos
        with engine.begin() as conn:
            conn.execute(
                text(_RUN.format(values="'cancelled', 1, now(), '2026-11-06', NULL, NULL")),  # noqa: S608
                {"i": 2},
            )
        assert _results(engine)[-1] == (2, "cancelled")
        with engine.connect() as conn:
            constraints = dict(
                conn.execute(
                    text(
                        "SELECT conname, convalidated FROM pg_constraint "
                        "WHERE conrelid = 'test_runs'::regclass AND contype = 'c'"
                    )
                ).all()
            )
        assert constraints["ck_test_runs_result_valid"]
        assert constraints["ck_test_runs_result_complete"]
        assert constraints["ck_test_runs_resolved_after_entry"]
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "values",
    [
        # cancelada con días de corrección
        "'cancelled', 1, now(), '2026-11-06', 2, NULL",
        # cancelada con instantánea de la vuelta anterior
        "'cancelled', 1, now(), '2026-11-06', NULL, CAST('{}' AS json)",
        # cancelada sin quién la registró
        "'cancelled', NULL, now(), '2026-11-06', NULL, NULL",
        # cancelada sin cuándo se registró
        "'cancelled', 1, NULL, '2026-11-06', NULL, NULL",
        # cancelada sin fecha efectiva
        "'cancelled', 1, now(), NULL, NULL, NULL",
        # cancelada con fecha efectiva anterior al ingreso (2026-11-05)
        "'cancelled', 1, now(), '2026-11-01', NULL, NULL",
        # resultado que no existe
        "'aborted', 1, now(), '2026-11-06', NULL, NULL",
        # sigue valiendo: fallida sin días de corrección
        "'failed', 1, now(), '2026-11-06', NULL, NULL",
    ],
)
def test_0003_check_constraints_reject_inconsistent_rows(db_url, values):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text(_USERS))
            conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
            conn.execute(text(_TASK_HEAD), {"i": 1})
        with (
            pytest.raises(IntegrityError, match="check constraint|ck_test_runs"),
            engine.begin() as conn,
        ):
            conn.execute(text(_RUN.format(values=values)), {"i": 1})  # noqa: S608
    finally:
        engine.dispose()


def test_0003_a_cancelled_run_does_not_block_a_new_pending_one(db_url):
    """La prueba pendiente única solo mira `result IS NULL`: una cancelada no la bloquea."""
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text(_USERS))
            conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
            conn.execute(text(_TASK_HEAD), {"i": 1})
            for values in (
                "'cancelled', 1, now(), '2026-11-06', NULL, NULL",
                "'cancelled', 1, now(), '2026-11-07', NULL, NULL",
                "NULL, NULL, NULL, NULL, NULL, NULL",
            ):
                conn.execute(text(_RUN.format(values=values)), {"i": 1})  # noqa: S608
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text(_RUN.format(values="NULL, NULL, NULL, NULL, NULL, NULL")),  # noqa: S608
                {"i": 1},
            )
    finally:
        engine.dispose()


def test_0003_goes_down_deleting_the_cancelled_runs_and_up_again(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0002")
    engine = make_engine(db_url)
    try:
        _seed_0002(engine)
        command.upgrade(config, "0003")
        with engine.begin() as conn:
            for task_id in (2, 3):
                conn.execute(
                    text(_RUN.format(values="'cancelled', 1, now(), '2026-11-06', NULL, NULL")),  # noqa: S608
                    {"i": task_id},
                )
        assert [r for _, r in _results(engine)].count("cancelled") == 2

        command.downgrade(config, "0002")

        # Las canceladas se borran; la abierta, la aprobada y la fallida quedan como estaban.
        assert _results(engine) == [(1, None), (2, "passed"), (3, "failed")]
        assert _result_width(engine) == 8
        with pytest.raises((DataError, IntegrityError)), engine.begin() as conn:
            conn.execute(
                text(_RUN.format(values="'cancelled', 1, now(), '2026-11-06', NULL, NULL")),  # noqa: S608
                {"i": 2},
            )

        command.upgrade(config, "head")
        assert _result_width(engine) == 16
        assert _results(engine) == [(1, None), (2, "passed"), (3, "failed")]
    finally:
        engine.dispose()


def test_0003_goes_all_the_way_down_to_base_with_cancelled_runs(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text(_USERS))
            conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
            conn.execute(text(_TASK_HEAD), {"i": 1})
            conn.execute(
                text(_RUN.format(values="'cancelled', 1, now(), '2026-11-06', NULL, NULL")),  # noqa: S608
                {"i": 1},
            )
        command.downgrade(config, "base")
        command.upgrade(config, "head")
    finally:
        engine.dispose()
