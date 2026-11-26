"""Migración 0005 en PostgreSQL: tipos Bot, Migración y Fix.

Las comprobaciones comunes (SQLite) están en `tests/test_h10_migration.py`; aquí lo que solo se ve
en PostgreSQL: restricciones reescritas por nombre y validadas, `VARCHAR(16)` y el JSON real de
`previous_cycle`, en subida y bajada.
"""

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError

from app.db import make_engine
from tests.conftest import alembic_config

_USER = (
    "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, is_active, "
    "created_at) VALUES (1, 'U', 'u@x.co', 'h', true, true, true, now())"
)
_TASK = (
    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, category, "
    "fix_days, status, start_date, end_date, created_at) VALUES "
    "(:id, 'T', 1, 1, 1, :type, :category, :fix_days, 'in_progress', '2026-11-02', "
    "'2026-11-12', now())"
)
_FAILED_RUN = (
    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, registered_at, "
    "resolved_on, correction_days, previous_cycle) VALUES "
    "(:id, '2026-11-05', 'failed', 1, now(), '2026-11-06', 2, CAST(:cycle AS json))"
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


def _insert_failed_run(engine, task_id, kind) -> None:
    cycle = f'{{"type": "{kind}", "category": 2, "pauses": []}}'
    with engine.begin() as conn:
        conn.execute(text(_FAILED_RUN), {"id": task_id, "cycle": cycle})


def _types(engine) -> dict[int, tuple]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, type, category, fix_days FROM tasks")).all()
    return {row[0]: tuple(row[1:]) for row in rows}


def _cycle_types(engine) -> dict[int, str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT task_id, previous_cycle->>'type' FROM test_runs ORDER BY task_id")
        ).all()
    return dict(rows)


def _tasks_checks(engine) -> dict[str, tuple[bool, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conname, convalidated, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'tasks'::regclass AND contype = 'c'"
            )
        ).all()
    return {name: (validated, definition) for name, validated, definition in rows}


def _type_width(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_name = 'tasks' AND column_name = 'type'"
            )
        ).scalar_one()


def test_0005_converts_the_data_and_rewrites_the_named_checks(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0004")
    engine = make_engine(db_url)
    try:
        assert _type_width(engine) == 8
        _prepare(engine)
        _insert_task(engine, 1, "task", 2, None)
        _insert_task(engine, 2, "fix", None, 3)
        _insert_failed_run(engine, 1, "task")
        _insert_failed_run(engine, 2, "fix")

        command.upgrade(config, "0005")

        assert _types(engine) == {1: ("bot", 2, None), 2: ("fix", None, 3)}
        assert _cycle_types(engine) == {1: "bot", 2: "fix"}
        assert _type_width(engine) == 16
        checks = _tasks_checks(engine)
        for name in ("ck_tasks_type_valid", "ck_tasks_type_fields"):
            assert checks[name][0] is True, name
        assert "migration" in checks["ck_tasks_type_valid"][1]
        assert "'task'" not in checks["ck_tasks_type_valid"][1]
        assert "migration" in checks["ck_tasks_type_fields"][1]

        _insert_task(engine, 3, "migration", 4, None)
        for kind, category, fix_days in (
            ("task", 1, None),
            ("migration", None, None),
            ("migration", 5, None),
            ("migration", 2, 3),
            ("bot", None, 3),
            ("fix", 2, 3),
        ):
            with pytest.raises(IntegrityError, match="ck_tasks_type"):
                _insert_task(engine, 99, kind, category, fix_days)
    finally:
        engine.dispose()


def test_0005_downgrade_and_upgrade_again_on_postgresql(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        _prepare(engine)
        _insert_task(engine, 1, "bot", 2, None)
        _insert_task(engine, 2, "migration", 3, None)
        _insert_task(engine, 3, "fix", None, 4)
        for task_id, kind in ((1, "bot"), (2, "migration"), (3, "fix")):
            _insert_failed_run(engine, task_id, kind)

        command.downgrade(config, "0004")

        assert _types(engine) == {1: ("task", 2, None), 2: ("task", 3, None), 3: ("fix", None, 4)}
        assert _cycle_types(engine) == {1: "task", 2: "task", 3: "fix"}
        assert _type_width(engine) == 8
        checks = _tasks_checks(engine)
        assert checks["ck_tasks_type_valid"][0] and checks["ck_tasks_type_fields"][0]
        assert "migration" not in checks["ck_tasks_type_valid"][1]
        with pytest.raises(IntegrityError, match="ck_tasks_type"):
            _insert_task(engine, 99, "bot", 1, None)
        with pytest.raises(DataError):  # `migration` (9) ya no cabe en VARCHAR(8)
            _insert_task(engine, 99, "migration", 1, None)

        command.upgrade(config, "head")

        assert _types(engine) == {1: ("bot", 2, None), 2: ("bot", 3, None), 3: ("fix", None, 4)}
        assert _cycle_types(engine) == {1: "bot", 2: "bot", 3: "fix"}
        _insert_task(engine, 4, "migration", 1, None)
    finally:
        engine.dispose()


def test_0005_goes_all_the_way_down_to_base_on_postgresql(db_url):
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
