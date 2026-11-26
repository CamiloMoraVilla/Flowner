"""Contrato H9, sección 1: migración 0004 (`closed_on`, `closed_outcome`, CHECK, índice, relleno).

Escritas desde `h9-contract.md`, sin mirar la implementación. Corren en SQLite y en PostgreSQL
(`db_url` entrega la base que toque). Las filas se insertan con SQL propio y valores como texto
ISO, que valen igual en los dos motores.

Relleno de lo ya cerrado antes de la 0004:

- con una prueba aprobada: `delivered` y `closed_on = max(resolved_on)` de las `passed`;
- si no: `delivered` y `closed_on = coalesce(end_date, start_date)`.
"""

from datetime import date

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db import make_engine
from app.models import Task
from tests.conftest import alembic_config

_USER = (
    "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, is_active, "
    "created_at) VALUES (1, 'Uno', 'uno@x.co', 'h', :yes, :yes, :yes, '2026-11-01 10:00:00')"
)
_TASK = (
    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, category, status, "
    "start_date, end_date, created_at) VALUES (:id, :title, 1, 1, 1, 'task', 1, :status, "
    ":start, :end, '2026-11-01 10:00:00')"
)
_RUN = (
    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, registered_at, "
    "resolved_on, correction_days, previous_cycle) VALUES "
    "(:task, :entered, :result, :by, :at, :resolved, :days, {previous})"
)
_AUDIT = (
    "INSERT INTO audit_log (id, user_id, action, entity_type, entity_id, detail, created_at) "
    "VALUES (1, 1, 'task.created', 'task', 1, '{}', '2026-11-01 10:00:00')"
)

# (id, estado, inicio, fin) y, al final, lo que debe quedar tras el relleno.
TASKS = [
    (1, "closed", "2026-11-02", "2026-11-12"),  # una aprobada resuelta el 10
    (2, "closed", "2026-11-02", "2026-11-12"),  # dos aprobadas (3 y 9) y una cancelada el 20
    (3, "closed", "2026-11-02", "2026-11-05"),  # sin pruebas: fin
    (4, "closed", "2026-11-02", None),  # sin pruebas ni fin: inicio
    (5, "closed", "2026-11-02", "2026-11-12"),  # solo una cancelada: fin
    (6, "closed", "2026-11-02", "2026-11-12"),  # solo una fallida (el 20): fin
    (7, "scheduled", "2026-12-01", "2026-12-03"),
    (8, "in_progress", "2026-11-02", "2026-11-30"),  # reabierta: ya tuvo una aprobada
    (9, "paused", "2026-11-02", None),
    (10, "testing", "2026-11-02", "2026-11-13"),
    (11, "closed", "2026-11-02", "2026-11-06"),  # aprobada el 25, después del fin
]
# (tarea, ingreso, resultado, resuelta)
RUNS = [
    (1, "2026-11-09", "passed", "2026-11-10"),
    (2, "2026-11-02", "passed", "2026-11-03"),
    (2, "2026-11-05", "passed", "2026-11-09"),
    (2, "2026-11-12", "cancelled", "2026-11-20"),
    (5, "2026-11-10", "cancelled", "2026-11-18"),
    (6, "2026-11-18", "failed", "2026-11-20"),
    (8, "2026-11-05", "passed", "2026-11-06"),
    (10, "2026-11-13", None, None),
    (11, "2026-11-24", "passed", "2026-11-25"),
]
EXPECTED = {
    1: ("2026-11-10", "delivered"),
    2: ("2026-11-09", "delivered"),
    3: ("2026-11-05", "delivered"),
    4: ("2026-11-02", "delivered"),
    5: ("2026-11-12", "delivered"),
    6: ("2026-11-12", "delivered"),
    7: (None, None),
    8: (None, None),
    9: (None, None),
    10: (None, None),
    11: ("2026-11-25", "delivered"),
}


def seed_0003(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_USER), {"yes": True})
        conn.execute(
            text("INSERT INTO clients (id, name, is_active) VALUES (1, 'Cliente', :y)"), {"y": True}
        )
        for ident, status, start, end in TASKS:
            conn.execute(
                text(_TASK),
                {"id": ident, "title": f"T{ident}", "status": status, "start": start, "end": end},
            )
        for task, entered, result, resolved in RUNS:
            done = result is not None
            previous = '\'{"type": "task"}\'' if result == "failed" else "NULL"
            conn.execute(
                text(_RUN.format(previous=previous)),
                {
                    "task": task,
                    "entered": entered,
                    "result": result,
                    "by": 1 if done else None,
                    "at": "2026-11-26 12:00:00" if done else None,
                    "resolved": resolved,
                    "days": 2 if result == "failed" else None,
                },
            )
        conn.execute(
            text(
                "INSERT INTO pauses (task_id, paused_on, resumed_on) "
                "VALUES (3, '2026-11-03', '2026-11-04')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO pauses (task_id, paused_on, resumed_on) VALUES (9, '2026-11-10', NULL)"
            )
        )
        conn.execute(text(_AUDIT))


def counts(engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            table: conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
            for table in ("tasks", "test_runs", "pauses", "audit_log")
        }


def closing(engine) -> dict[int, tuple[str | None, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, closed_on, closed_outcome FROM tasks ORDER BY id")
        ).all()
    return {i: (None if on is None else str(on), outcome) for i, on, outcome in rows}


def task_columns(engine) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns("tasks")}


def assert_audit_is_still_append_only(engine) -> None:
    for statement in (
        "UPDATE audit_log SET action = 'otra' WHERE id = 1",
        "DELETE FROM audit_log WHERE id = 1",
    ):
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(text(statement))


# --- Revisión ----------------------------------------------------------------------------------


def test_revision_0004_follows_0003(db_url):
    script = ScriptDirectory.from_config(alembic_config(db_url))
    revision = script.get_revision("0004")
    assert revision is not None
    assert revision.down_revision == "0003"


# --- Subida con datos --------------------------------------------------------------------------


def test_0004_backfills_what_was_already_closed(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0003")
    engine = make_engine(db_url)
    try:
        seed_0003(engine)
        before = counts(engine)
        assert {"closed_on", "closed_outcome"}.isdisjoint(task_columns(engine))

        command.upgrade(config, "0004")

        assert {"closed_on", "closed_outcome"} <= task_columns(engine)
        assert closing(engine) == EXPECTED
        # Nada se perdió al recrear la tabla (SQLite) ni por las claves foráneas en cascada.
        assert counts(engine) == before
        assert_audit_is_still_append_only(engine)
    finally:
        engine.dispose()


def test_0004_on_an_empty_database_and_twice_is_harmless(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        assert {"closed_on", "closed_outcome"} <= task_columns(engine)
        assert closing(engine) == {}
    finally:
        engine.dispose()


def test_0004_columns_are_nullable_with_the_expected_types(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        columns = {c["name"]: c for c in inspect(engine).get_columns("tasks")}
        assert columns["closed_on"]["nullable"] and columns["closed_outcome"]["nullable"]
        assert getattr(columns["closed_outcome"]["type"], "length", None) == 16
        assert "DATE" in str(columns["closed_on"]["type"]).upper()
    finally:
        engine.dispose()


# --- Bajada ------------------------------------------------------------------------------------


def test_0004_goes_down_dropping_the_columns_and_up_again_with_the_backfill(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "0003")
    engine = make_engine(db_url)
    try:
        seed_0003(engine)
        before = counts(engine)
        command.upgrade(config, "0004")

        command.downgrade(config, "0003")

        assert {"closed_on", "closed_outcome"}.isdisjoint(task_columns(engine))
        assert counts(engine) == before
        names = {i["name"] for i in inspect(engine).get_indexes("tasks")}
        assert "ix_tasks_closed_on" not in names
        assert_audit_is_still_append_only(engine)

        command.upgrade(config, "head")

        assert closing(engine) == EXPECTED
        assert counts(engine) == before
        assert_audit_is_still_append_only(engine)
    finally:
        engine.dispose()


def test_0004_goes_all_the_way_down_to_base_and_up_again(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


# --- CHECK e índice ----------------------------------------------------------------------------


def test_the_check_constraints_and_the_index_exist_with_their_names(engine):
    names = {c["name"] for c in inspect(engine).get_check_constraints("tasks")}
    assert {"ck_tasks_closed_outcome_valid", "ck_tasks_closed_complete"} <= names, names
    indexes = {i["name"]: i for i in inspect(engine).get_indexes("tasks")}
    assert "ix_tasks_closed_on" in indexes
    assert indexes["ix_tasks_closed_on"]["column_names"] == ["closed_on"]


def test_the_closed_on_index_is_partial_to_closed_tasks(engine):
    with engine.connect() as conn:
        if engine.dialect.name == "sqlite":
            sql = conn.execute(
                text("SELECT sql FROM sqlite_master WHERE name = 'ix_tasks_closed_on'")
            ).scalar_one()
        else:
            sql = conn.execute(
                text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_tasks_closed_on'")
            ).scalar_one()
    normalized = sql.lower()
    assert "where" in normalized and "status" in normalized and "closed" in normalized, sql


@pytest.fixture
def base(engine):
    """Un cliente, un desarrollador y una sesión para insertar tareas a pelo."""
    with engine.begin() as conn:
        conn.execute(text(_USER), {"yes": True})
        conn.execute(
            text("INSERT INTO clients (id, name, is_active) VALUES (1, 'Cliente', :y)"), {"y": True}
        )
    with Session(engine) as db:
        yield db


def make_task(
    status: str, closed_on: date | None, outcome: str | None, end: date | None = date(2026, 11, 20)
):
    return Task(
        title="Tarea",
        client_id=1,
        assignee_id=1,
        created_by_id=1,
        type="bot",
        category=1,
        status=status,
        start_date=date(2026, 11, 17),
        end_date=None if status == "paused" else end,
        closed_on=closed_on,
        closed_outcome=outcome,
    )


@pytest.mark.parametrize("outcome", ["delivered", "cancelled"])
def test_a_closed_task_with_both_fields_is_accepted(base, outcome):
    base.add(make_task("closed", date(2026, 11, 20), outcome))
    base.commit()


@pytest.mark.parametrize("status", ["scheduled", "in_progress", "paused", "testing"])
def test_an_open_task_without_both_fields_is_accepted(base, status):
    base.add(make_task(status, None, None))
    base.commit()


INCOHERENT = [
    ("closed", date(2026, 11, 20), None),  # cerrada sin resultado
    ("closed", None, "delivered"),  # cerrada sin fecha
    ("closed", None, None),  # cerrada sin nada
    ("closed", date(2026, 11, 20), "otro"),  # resultado que no existe
    ("closed", date(2026, 11, 20), ""),
    ("in_progress", date(2026, 11, 20), "delivered"),  # abierta con los dos
    ("in_progress", date(2026, 11, 20), None),  # abierta con solo la fecha
    ("in_progress", None, "cancelled"),  # abierta con solo el resultado
    ("scheduled", date(2026, 11, 20), "delivered"),
    ("paused", None, "delivered"),
    ("testing", date(2026, 11, 20), None),
    ("in_progress", None, "otro"),
]


@pytest.mark.parametrize(
    ("status", "closed_on", "outcome"),
    INCOHERENT,
    ids=[f"{s}-{'date' if c else 'nodate'}-{o or 'none'}" for s, c, o in INCOHERENT],
)
def test_the_database_rejects_incoherent_closing_fields(base, status, closed_on, outcome):
    base.add(make_task(status, closed_on, outcome))
    with pytest.raises(IntegrityError):
        base.commit()
    base.rollback()


def test_the_database_rejects_updating_a_task_into_an_incoherent_state(base):
    task = make_task("in_progress", None, None)
    base.add(task)
    base.commit()
    task.status = "closed"  # sin fecha ni resultado
    with pytest.raises(IntegrityError):
        base.commit()
    base.rollback()
    task.closed_on, task.closed_outcome, task.status = date(2026, 11, 20), "delivered", "closed"
    base.commit()
    task.status = "in_progress"  # abierta pero con los campos de cierre
    with pytest.raises(IntegrityError):
        base.commit()
    base.rollback()
