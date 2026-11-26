"""Migración 0005: tipos de tarea Bot, Migración y Fix (antes Tarea y Fix).

Datos de las tres formas (Tarea con categoría, Fix con días y, tras subir, Migración), la
instantánea
`test_runs.previous_cycle`, subida, bajada y subida otra vez, en SQLite. La prueba equivalente en
PostgreSQL (restricciones reescritas por nombre, JSON real) está en `tests/pg/`.
"""

import json

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.db import make_engine
from tests.conftest import alembic_config

# Los datos se insertan con SQL de SQLite; en PostgreSQL: tests/pg.
pytestmark = pytest.mark.sqlite_only

_USER = (
    "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, is_active, "
    "created_at) VALUES (1, 'U', 'u@x.co', 'h', 1, 1, 1, '2026-11-01 10:00:00')"
)
_TASK = (
    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, category, "
    "fix_days, status, start_date, end_date, created_at) VALUES "
    "(:id, 'T', 1, 1, 1, :type, :category, :fix_days, 'in_progress', '2026-11-02', "
    "'2026-11-12', '2026-11-01 10:00:00')"
)
_FAILED_RUN = (
    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, registered_at, "
    "resolved_on, correction_days, previous_cycle) VALUES "
    "(:id, '2026-11-05', 'failed', 1, '2026-11-01 10:00:00', '2026-11-06', 2, :cycle)"
)
_PASSED_RUN = (
    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, registered_at, "
    "resolved_on) VALUES (:id, '2026-11-05', 'passed', 1, '2026-11-01 10:00:00', '2026-11-06')"
)


def _prepare(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_USER))
        conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))


def _insert_task(engine, task_id, kind, category, fix_days) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(_TASK),
            {"id": task_id, "type": kind, "category": category, "fix_days": fix_days},
        )


def _cycle(kind, category, fix_days) -> str:
    return json.dumps({"type": kind, "category": category, "fix_days": fix_days, "pauses": []})


def _insert_failed_run(engine, task_id, cycle) -> None:
    with engine.begin() as conn:
        conn.execute(text(_FAILED_RUN), {"id": task_id, "cycle": cycle})


def _types(engine) -> dict[int, tuple]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, type, category, fix_days FROM tasks")).all()
    return {row[0]: tuple(row[1:]) for row in rows}


def _cycles(engine) -> dict[int, str | None]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT task_id, previous_cycle FROM test_runs")).all()
    return {row[0]: (json.loads(row[1])["type"] if row[1] is not None else None) for row in rows}


def test_0005_converts_task_to_bot_and_keeps_fix_and_the_previous_cycles(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0004")
    engine = make_engine(db_url)
    try:
        _prepare(engine)
        _insert_task(engine, 1, "task", 2, None)
        _insert_task(engine, 2, "fix", None, 3)
        _insert_task(engine, 3, "task", 4, None)
        _insert_failed_run(engine, 1, _cycle("task", 2, None))
        _insert_failed_run(engine, 2, _cycle("fix", None, 3))
        with engine.begin() as conn:  # una aprobada: sin vuelta anterior (NULL)
            conn.execute(text(_PASSED_RUN), {"id": 3})

        command.upgrade(config, "0005")

        assert _types(engine) == {1: ("bot", 2, None), 2: ("fix", None, 3), 3: ("bot", 4, None)}
        assert _cycles(engine) == {1: "bot", 2: "fix", 3: None}
    finally:
        engine.dispose()


def test_0005_widens_the_column_and_rewrites_the_checks(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        columns = {c["name"]: c for c in inspect(engine).get_columns("tasks")}
        assert getattr(columns["type"]["type"], "length", None) == 16
        checks = {c["name"]: c["sqltext"] for c in inspect(engine).get_check_constraints("tasks")}
        assert "'migration'" in checks["ck_tasks_type_valid"]
        assert "'task'" not in checks["ck_tasks_type_valid"]
        assert "'migration'" in checks["ck_tasks_type_fields"]
        _prepare(engine)
        _insert_task(engine, 1, "bot", 1, None)
        _insert_task(engine, 2, "migration", 3, None)
        _insert_task(engine, 3, "fix", None, 2)
        for kind, category, fix_days in (
            ("task", 1, None),  # el valor antiguo ya no existe
            ("migration", None, None),  # sin categoría
            ("migration", 5, None),  # categoría fuera de rango
            ("migration", 2, 3),  # con días de Fix
            ("bot", None, 3),  # Bot con días de Fix y sin categoría
            ("fix", 2, 3),  # Fix con categoría
            ("fix", None, None),  # Fix sin días
            ("Migration", 2, None),  # mayúsculas
        ):
            with pytest.raises(IntegrityError):
                _insert_task(engine, 99, kind, category, fix_days)
    finally:
        engine.dispose()


def test_0005_downgrade_turns_bot_and_migration_back_into_task_and_goes_up_again(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        _prepare(engine)
        _insert_task(engine, 1, "bot", 2, None)
        _insert_task(engine, 2, "migration", 3, None)
        _insert_task(engine, 3, "fix", None, 4)
        _insert_failed_run(engine, 1, _cycle("bot", 2, None))
        _insert_failed_run(engine, 2, _cycle("migration", 3, None))
        _insert_failed_run(engine, 3, _cycle("fix", None, 4))

        command.downgrade(config, "0004")

        # Una Migración conserva su categoría y pasa a ser `task`.
        assert _types(engine) == {1: ("task", 2, None), 2: ("task", 3, None), 3: ("fix", None, 4)}
        assert _cycles(engine) == {1: "task", 2: "task", 3: "fix"}
        columns = {c["name"]: c for c in inspect(engine).get_columns("tasks")}
        assert getattr(columns["type"]["type"], "length", None) == 8
        # Las restricciones anteriores vuelven: `bot` y `migration` ya no valen.
        for kind in ("bot", "migration"):
            with pytest.raises(IntegrityError):
                _insert_task(engine, 99, kind, 1, None)
        _insert_task(engine, 4, "task", 1, None)

        command.upgrade(config, "head")

        assert _types(engine) == {
            1: ("bot", 2, None),
            2: ("bot", 3, None),
            3: ("fix", None, 4),
            4: ("bot", 1, None),
        }
        assert _cycles(engine) == {1: "bot", 2: "bot", 3: "fix"}
        _insert_task(engine, 5, "migration", 4, None)
    finally:
        engine.dispose()


def test_0005_goes_all_the_way_down_to_base_and_up_again(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        _prepare(engine)
        _insert_task(engine, 1, "migration", 1, None)
    finally:
        engine.dispose()
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_0005_postgresql_sql_widens_and_rewrites_the_checks(db_url, capsys):
    """Genera el SQL para PostgreSQL sin conectarse: restricciones nuevas por nombre."""
    config = alembic_config("postgresql+psycopg://user:secret@localhost/flowner")
    command.upgrade(config, "0004:0005", sql=True)
    sql = capsys.readouterr().out
    assert "ALTER COLUMN type TYPE VARCHAR(16)" in sql
    assert "DROP CONSTRAINT ck_tasks_type_valid" in sql
    assert "DROP CONSTRAINT ck_tasks_type_fields" in sql
    assert "type IN ('bot', 'migration', 'fix')" in sql
    assert "type IN ('bot', 'migration') AND category IS NOT NULL" in sql
    assert "UPDATE tasks SET type = 'bot' WHERE type = 'task'" in sql
    assert "previous_cycle->>'type' = 'task'" in sql
