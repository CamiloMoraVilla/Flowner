"""Migración 0004: `tasks.closed_on` y `tasks.closed_outcome`, su relleno, restricciones e índice.

Corre en SQLite y en PostgreSQL (los datos se insertan con SQL común). Las comprobaciones propias de
PostgreSQL (SQL generado, índice parcial, restricciones validadas) están en `tests/pg/`.
"""

from datetime import date

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.db import make_engine
from tests.conftest import alembic_config

_USER = (
    "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, is_active, "
    "created_at) VALUES (1, 'U', 'u@x.co', 'h', :t, :t, :t, :now)"
)
_TASK = (
    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, category, status, "
    "start_date, end_date, created_at) VALUES "
    "(:id, 'T', 1, 1, 1, 'task', 1, :status, :start, :end, :now)"
)
_RUN = (
    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, registered_at, "
    "resolved_on, correction_days, previous_cycle) VALUES "
    "(:id, :entered, :result, :by, :at, :resolved, :days, :cycle)"
)
_NOW = "2026-11-01 00:00:00"


def _seed_0003(engine) -> None:
    """Tareas como las deja la 0003: cerradas con y sin prueba aprobada, y abiertas."""
    tasks = [
        (1, "closed", "2026-11-02", "2026-11-04"),  # dos aprobadas: gana la última (el 12)
        (2, "closed", "2026-11-02", "2026-11-06"),  # sin pruebas: su fin
        (3, "closed", "2026-11-02", None),  # sin pruebas ni fin: su inicio
        (4, "closed", "2026-11-02", "2026-11-05"),  # solo una cancelada: su fin
        (5, "in_progress", "2026-11-02", "2026-11-04"),
        (6, "testing", "2026-11-02", "2026-11-04"),
        (7, "closed", "2026-11-02", "2026-11-04"),  # una fallida y luego aprobada
    ]
    with engine.begin() as conn:
        conn.execute(text(_USER), {"t": True, "now": _NOW})
        conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
        for task_id, status, start, end in tasks:
            conn.execute(
                text(_TASK),
                {
                    "id": task_id,
                    "status": status,
                    "start": start,
                    "end": end,
                    "now": _NOW,
                },
            )
        runs = [
            (1, "2026-11-03", "passed", "2026-11-10", None, None),
            (1, "2026-11-11", "passed", "2026-11-12", None, None),
            (4, "2026-11-03", "cancelled", "2026-11-09", None, None),
            (6, "2026-11-03", None, None, None, None),
            (7, "2026-11-03", "failed", "2026-11-05", 2, '{"type": "task"}'),
            (7, "2026-11-08", "passed", "2026-11-09", None, None),
        ]
        for task_id, entered, result, resolved, days, cycle in runs:
            conn.execute(
                text(_RUN),
                {
                    "id": task_id,
                    "entered": entered,
                    "result": result,
                    "by": 1 if result else None,
                    "at": _NOW if result else None,
                    "resolved": resolved,
                    "days": days,
                    "cycle": cycle,
                },
            )
        conn.execute(
            text("INSERT INTO pauses (task_id, paused_on, resumed_on) VALUES (2, :a, :b)"),
            {"a": "2026-11-03", "b": "2026-11-04"},
        )
        conn.execute(
            text(
                "INSERT INTO comments (task_id, author_id, body, created_at) VALUES (2, 1, 'c', :n)"
            ),
            {"n": _NOW},
        )


def _closing(engine) -> dict[int, tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, status, closed_on, closed_outcome FROM tasks ORDER BY id")
        ).all()
    return {row[0]: tuple(row[1:]) for row in rows}


def _day(value) -> date | None:
    return date.fromisoformat(value) if isinstance(value, str) else value


def _normalized(engine) -> dict[int, tuple]:
    return {k: (s, _day(d), o) for k, (s, d, o) in _closing(engine).items()}


def test_0004_backfills_what_was_already_closed_before_creating_the_checks(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0003")
    engine = make_engine(db_url)
    try:
        _seed_0003(engine)
        command.upgrade(config, "0004")

        assert _normalized(engine) == {
            1: ("closed", date(2026, 11, 12), "delivered"),
            2: ("closed", date(2026, 11, 6), "delivered"),
            3: ("closed", date(2026, 11, 2), "delivered"),
            4: ("closed", date(2026, 11, 5), "delivered"),
            5: ("in_progress", None, None),
            6: ("testing", None, None),
            7: ("closed", date(2026, 11, 9), "delivered"),
        }
        # Nada más cambió: ni las pausas, ni las pruebas, ni los comentarios.
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM pauses")).scalar_one() == 1
            assert conn.execute(text("SELECT count(*) FROM comments")).scalar_one() == 1
            assert conn.execute(text("SELECT count(*) FROM test_runs")).scalar_one() == 6
    finally:
        engine.dispose()


def test_0004_creates_the_columns_the_index_and_the_checks(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        inspector = inspect(engine)
        columns = {c["name"]: c for c in inspector.get_columns("tasks")}
        assert columns["closed_on"]["nullable"] and columns["closed_outcome"]["nullable"]
        assert getattr(columns["closed_outcome"]["type"], "length", None) == 16
        assert "ix_tasks_closed_on" in {i["name"] for i in inspector.get_indexes("tasks")}
        # Los índices anteriores sobreviven al lote de SQLite.
        names = {i["name"] for i in inspector.get_indexes("tasks")}
        assert {"ix_tasks_status", "ix_tasks_assignee_id_start_date"} <= names
        checks = {c["name"] for c in inspector.get_check_constraints("tasks")}
        assert {"ck_tasks_closed_outcome_valid", "ck_tasks_closed_complete"} <= checks
        assert {"ck_tasks_type_fields", "ck_tasks_end_after_start"} <= checks
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("status", "closed_on", "outcome"),
    [
        ("closed", None, None),
        ("closed", date(2026, 11, 5), None),
        ("closed", None, "delivered"),
        ("in_progress", date(2026, 11, 5), None),
        ("in_progress", None, "cancelled"),
        ("scheduled", date(2026, 11, 5), "delivered"),
        ("testing", None, "delivered"),
        ("paused", date(2026, 11, 5), "cancelled"),
        ("closed", date(2026, 11, 5), "done"),
        ("closed", date(2026, 11, 5), "DELIVERED"),
        ("in_progress", None, "other"),
    ],
)
def test_0004_checks_reject_inconsistent_rows(db_url, status, closed_on, outcome):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text(_USER), {"t": True, "now": _NOW})
            conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
        with pytest.raises(IntegrityError, match="ck_tasks_closed"), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, "
                    "category, status, start_date, closed_on, closed_outcome, created_at) VALUES "
                    "(1, 'T', 1, 1, 1, 'bot', 1, :status, :start, :on, :outcome, :now)"
                ),
                {
                    "status": status,
                    "start": "2026-11-02",
                    "on": closed_on.isoformat() if closed_on else None,
                    "outcome": outcome,
                    "now": _NOW,
                },
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("status", "closed_on", "outcome"),
    [
        ("closed", date(2026, 11, 5), "delivered"),
        ("closed", date(2026, 11, 5), "cancelled"),
        ("in_progress", None, None),
        ("paused", None, None),
    ],
)
def test_0004_checks_accept_consistent_rows(db_url, status, closed_on, outcome):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text(_USER), {"t": True, "now": _NOW})
            conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
            conn.execute(
                text(
                    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, "
                    "category, status, start_date, closed_on, closed_outcome, created_at) VALUES "
                    "(1, 'T', 1, 1, 1, 'bot', 1, :status, :start, :on, :outcome, :now)"
                ),
                {
                    "status": status,
                    "start": "2026-11-02",
                    "on": closed_on.isoformat() if closed_on else None,
                    "outcome": outcome,
                    "now": _NOW,
                },
            )
    finally:
        engine.dispose()


def test_0004_goes_down_to_0003_and_up_again_keeping_the_data(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0003")
    engine = make_engine(db_url)
    try:
        _seed_0003(engine)
        command.upgrade(config, "0004")
        command.downgrade(config, "0003")

        inspector = inspect(engine)
        assert {"closed_on", "closed_outcome"}.isdisjoint(
            {c["name"] for c in inspector.get_columns("tasks")}
        )
        assert "ix_tasks_closed_on" not in {i["name"] for i in inspector.get_indexes("tasks")}
        assert not {"ck_tasks_closed_outcome_valid", "ck_tasks_closed_complete"} & {
            c["name"] for c in inspector.get_check_constraints("tasks")
        }
        with engine.connect() as conn:
            statuses = dict(conn.execute(text("SELECT id, status FROM tasks")).all())
            assert statuses == {
                1: "closed", 2: "closed", 3: "closed", 4: "closed", 5: "in_progress",
                6: "testing", 7: "closed",
            }  # fmt: skip
            assert conn.execute(text("SELECT count(*) FROM test_runs")).scalar_one() == 6
            assert conn.execute(text("SELECT count(*) FROM pauses")).scalar_one() == 1

        command.upgrade(config, "head")
        assert _normalized(engine)[1] == ("closed", date(2026, 11, 12), "delivered")
        assert _normalized(engine)[5] == ("in_progress", None, None)
    finally:
        engine.dispose()


def test_0004_goes_all_the_way_down_to_base(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


@pytest.mark.sqlite_only  # los disparadores y el chequeo de claves son de SQLite; PG en tests/pg
def test_0004_keeps_the_audit_triggers_and_the_foreign_keys_in_sqlite(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0003")
    engine = make_engine(db_url)
    try:
        _seed_0003(engine)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO audit_log (action, detail, created_at) "
                    "VALUES ('x', '{}', '2026-11-01 00:00:00')"
                )
            )
        command.upgrade(config, "0004")
        with engine.connect() as conn:
            triggers = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
                )
            }
            assert {"audit_log_no_update", "audit_log_no_delete"} <= triggers
            assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
        for statement in ("UPDATE audit_log SET action = 'y'", "DELETE FROM audit_log"):
            with pytest.raises(IntegrityError, match="solo inserción"), engine.begin() as conn:
                conn.execute(text(statement))
    finally:
        engine.dispose()


def test_0004_postgresql_sql_is_generated(db_url, capsys):
    config = alembic_config("postgresql+psycopg://user:secret@localhost/flowner")
    command.upgrade(config, "0003:0004", sql=True)
    sql = capsys.readouterr().out
    assert "ADD COLUMN closed_on DATE" in sql
    assert "ADD COLUMN closed_outcome VARCHAR(16)" in sql
    assert "UPDATE tasks SET closed_outcome = 'delivered'" in sql
    assert "closed_outcome IN ('delivered', 'cancelled')" in sql
    assert "status = 'closed' AND closed_on IS NOT NULL AND closed_outcome IS NOT NULL" in sql
    assert "status <> 'closed' AND closed_on IS NULL AND closed_outcome IS NULL" in sql
    assert "CREATE INDEX ix_tasks_closed_on ON tasks (closed_on) WHERE status = 'closed'" in sql
