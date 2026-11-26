"""Migración 0002 en PostgreSQL: sube y baja con datos reales y no depende de la zona horaria.

La 0002 completa los resultados de pruebas de la versión anterior con una fecha efectiva
(`resolved_on`) calculada desde `registered_at`; en PostgreSQL el paso de `timestamptz` a fecha
depende de la zona de la sesión, y la migración la fija en UTC. Aquí se corre con sesiones en
zonas distintas (variable `PGTZ`, que lee libpq) para comprobarlo.
"""

from datetime import date

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.db import make_engine
from tests.conftest import alembic_config

NEW_COLUMNS = {"resolved_on", "correction_days", "previous_cycle"}


def seed_0001(engine):
    """Datos como los que habría con el esquema 0001: una prueba abierta, una aprobada y dos
    fallidas (una registrada antes del ingreso, para probar el mínimo con `GREATEST`).
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, "
                "is_active, created_at) VALUES "
                "(1, 'Uno', 'uno@x.co', 'h', true, true, true, now()), "
                "(2, 'Dos', 'dos@x.co', 'h', false, true, true, now())"
            )
        )
        conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'Cliente')"))
        for task_id in (1, 2, 3, 4):
            conn.execute(
                text(
                    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, "
                    "category, status, start_date, end_date, created_at) VALUES "
                    "(:i, 'T', 1, 2, 1, 'task', 1, 'testing', '2026-11-02', '2026-11-04', now())"
                ),
                {"i": task_id},
            )
        conn.execute(
            text(
                "INSERT INTO test_runs (id, task_id, entered_on, result, registered_by_id, "
                "registered_at) VALUES "
                "(1, 1, '2026-11-05', NULL, NULL, NULL), "
                # 23:30 en Bogotá del 17 = 04:30 UTC del 18: con la zona de Bogotá un `::date`
                # sin AT TIME ZONE daría el 17.
                "(2, 2, '2026-11-05', 'passed', 1, '2026-11-17 23:30:00-05'), "
                # Registrada antes del ingreso: la fecha efectiva no baja del ingreso.
                "(3, 3, '2026-11-20', 'failed', 1, '2026-11-17 10:00:00+00'), "
                "(4, 4, '2026-11-05', 'failed', 1, '2026-11-10 12:00:00+00')"
            )
        )


def resolved(engine):
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, resolved_on, correction_days, previous_cycle::text "
                "FROM test_runs ORDER BY id"
            )
        ).all()
    return {row[0]: tuple(row[1:]) for row in rows}


@pytest.mark.parametrize("session_zone", ["America/Bogota", "Pacific/Auckland", "UTC"])
def test_0002_upgrades_old_rows_independently_of_the_session_time_zone(
    db_url, monkeypatch, session_zone
):
    monkeypatch.setenv("PGTZ", session_zone)
    config = alembic_config(db_url)
    command.upgrade(config, "0001")
    engine = make_engine(db_url)
    try:
        seed_0001(engine)
        command.upgrade(config, "0002")
        assert resolved(engine) == {
            1: (None, None, None),
            2: (date(2026, 11, 18), None, None),
            3: (date(2026, 11, 20), 1, "{}"),
            4: (date(2026, 11, 10), 1, "{}"),
        }
        # Los CHECK nuevos quedan activos y validados.
        with engine.connect() as conn:
            constraints = dict(
                conn.execute(
                    text(
                        "SELECT conname, convalidated FROM pg_constraint "
                        "WHERE conrelid = 'test_runs'::regclass AND contype = 'c'"
                    )
                ).all()
            )
        assert constraints["ck_test_runs_result_complete"]
        assert constraints["ck_test_runs_resolved_after_entry"]
        assert constraints["ck_test_runs_result_valid"]
    finally:
        engine.dispose()


def test_0002_goes_down_with_data_and_up_again(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0001")
    engine = make_engine(db_url)
    try:
        seed_0001(engine)
        command.upgrade(config, "0002")
        # Una prueba fallida de la versión nueva con una instantánea real.
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, "
                    "fix_days, status, start_date, created_at) VALUES "
                    "(5, 'F', 1, 2, 1, 'fix', 2, 'testing', '2026-11-02', now())"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO test_runs (id, task_id, entered_on, result, registered_by_id, "
                    "registered_at, resolved_on, correction_days, previous_cycle) VALUES "
                    "(10, 5, '2026-11-05', 'failed', 1, now(), '2026-11-06', 3, "
                    'CAST(\'{"type": "bot", "pauses": []}\' AS json))'
                )
            )
        command.downgrade(config, "0001")
        columns = {c["name"] for c in inspect(engine).get_columns("test_runs")}
        assert NEW_COLUMNS.isdisjoint(columns)
        with engine.connect() as conn:
            # Todas las filas siguen ahí y conservan lo que 0001 guardaba.
            assert conn.execute(text("SELECT count(*) FROM test_runs")).scalar_one() == 5
            assert conn.execute(
                text("SELECT result, registered_at FROM test_runs WHERE id = 2")
            ).one() == (
                "passed",
                conn.execute(text("SELECT TIMESTAMPTZ '2026-11-18 04:30+00'")).scalar_one(),
            )
        # En 0001 una prueba con resultado sin días de corrección es válida.
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO test_runs (id, task_id, entered_on, result, registered_by_id, "
                    "registered_at) VALUES (11, 2, '2026-12-01', 'failed', 1, now())"
                )
            )
        command.upgrade(config, "head")
        assert NEW_COLUMNS <= {c["name"] for c in inspect(engine).get_columns("test_runs")}
        values = resolved(engine)
        assert len(values) == 6
        assert all(v[0] is not None for i, v in values.items() if i != 1)
        indexes = {i["name"] for i in inspect(engine).get_indexes("test_runs")}
        assert "uq_test_runs_one_open_per_task" in indexes
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "values",
    [
        # fallida sin días de corrección
        "'failed', 1, now(), '2026-11-06', NULL, NULL",
        # fallida con días fuera de rango
        "'failed', 1, now(), '2026-11-06', 0, CAST('{}' AS json)",
        # aprobada con días de corrección
        "'passed', 1, now(), '2026-11-06', 2, NULL",
        # aprobada con instantánea
        "'passed', 1, now(), '2026-11-06', NULL, CAST('{}' AS json)",
        # resultado sin fecha efectiva
        "'passed', 1, now(), NULL, NULL, NULL",
        # fecha efectiva anterior al ingreso (2026-11-05)
        "'passed', 1, now(), '2026-11-01', NULL, NULL",
        # fecha efectiva sin resultado
        "NULL, NULL, NULL, '2026-11-06', NULL, NULL",
    ],
)
def test_0002_check_constraints_reject_inconsistent_rows(db_url, values):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, "
                    "is_active, created_at) VALUES (1, 'U', 'u@x.co', 'h', true, true, true, now())"
                )
            )
            conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
            conn.execute(
                text(
                    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, "
                    "category, status, start_date, created_at) VALUES "
                    "(1, 'T', 1, 1, 1, 'bot', 1, 'testing', '2026-11-02', now())"
                )
            )
        with (
            pytest.raises(IntegrityError, match="check constraint|ck_test_runs"),
            engine.begin() as conn,
        ):
            conn.execute(
                text(
                    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, "  # noqa: S608
                    "registered_at, resolved_on, correction_days, previous_cycle) "
                    f"VALUES (1, '2026-11-05', {values})"
                )
            )
    finally:
        engine.dispose()
