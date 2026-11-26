"""Índices de PostgreSQL: único por `lower(name)` en `clients` y parciales de pausas y pruebas."""

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import make_engine
from tests.conftest import alembic_config, pg_drop_database
from tests.pgutil import url_for


def index_definition(engine, name):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = :n"), {"n": name}
        ).scalar_one()


@pytest.fixture
def task_ids(engine, users):
    """Dos tareas (en pruebas) para colgar pausas y pruebas."""
    ids = []
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO clients (name) VALUES ('Cliente')"))
        client_id = conn.execute(text("SELECT id FROM clients")).scalar_one()
        owner = next(iter(users.values()))
        for _ in range(2):
            ids.append(
                conn.execute(
                    text(
                        "INSERT INTO tasks (title, client_id, assignee_id, created_by_id, type, "
                        "category, status, start_date, created_at) VALUES "
                        "('T', :c, :u, :u, 'bot', 1, 'in_progress', '2026-11-17', now()) "
                        "RETURNING id"
                    ),
                    {"c": client_id, "u": owner},
                ).scalar_one()
            )
    return ids


# --- clients: único por lower(name) -------------------------------------------------------------


def test_clients_name_index_is_unique_on_lower_name(engine):
    definition = index_definition(engine, "uq_clients_name_lower")
    assert "UNIQUE INDEX" in definition and "lower((name)::text)" in definition
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO clients (name) VALUES ('Acme')"))
    for duplicate in ("acme", "ACME", "aCmE"):
        with pytest.raises(IntegrityError, match="uq_clients_name_lower"), engine.begin() as conn:
            conn.execute(text("INSERT INTO clients (name) VALUES (:n)"), {"n": duplicate})
    with engine.begin() as conn:  # otro nombre sí
        conn.execute(text("INSERT INTO clients (name) VALUES ('Acme 2')"))


def test_clients_rename_cannot_collide_either(engine):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO clients (name) VALUES ('Alfa'), ('Beta')"))
    with pytest.raises(IntegrityError, match="uq_clients_name_lower"), engine.begin() as conn:
        conn.execute(text("UPDATE clients SET name = 'ALFA' WHERE name = 'Beta'"))


def test_the_default_test_cluster_locale_does_not_fold_accents(engine):
    """Hallazgo: `lower()` en una base con collation `C` solo pliega ASCII.

    El clúster de pruebas (y el que cree `initdb` sin locale) usa `C`: «Ñandú» y «ñandú» NO chocan
    en la base y solo los evita la comparación en Python de la app (`services`). Para que la base
    también lo garantice hay que crearla con un proveedor de locale que conozca Unicode (ver la
    prueba siguiente y `backend/sql/README.md`). Esta prueba documenta el comportamiento actual.
    """
    with engine.connect() as conn:
        collate = conn.execute(
            text("SELECT datcollate FROM pg_database WHERE datname = current_database()")
        ).scalar_one()
    if collate not in ("C", "POSIX"):
        pytest.skip(f"El clúster usa la collation {collate!r}: esta prueba solo describe la C")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO clients (name) VALUES ('Ñandú')"))
        conn.execute(text("INSERT INTO clients (name) VALUES ('ñandú')"))  # no choca en C


def test_a_unicode_aware_database_blocks_accented_duplicates(pg_admin_url, pg_template):
    """Con `LOCALE_PROVIDER builtin` + `C.UTF-8` (PostgreSQL 17+), `lower()` pliega tildes y Ñ."""
    name = "flowner_test_unicode_db"
    pg_drop_database(name)
    from sqlalchemy import create_engine

    admin = create_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(
                text(
                    f'CREATE DATABASE "{name}" TEMPLATE template0 ENCODING UTF8 '
                    "LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8' LC_COLLATE 'C' LC_CTYPE 'C'"
                )
            )
    finally:
        admin.dispose()
    try:
        url = url_for(name)
        command.upgrade(alembic_config(url), "head")
        engine = make_engine(url)
        try:
            with engine.begin() as conn:
                conn.execute(text("INSERT INTO clients (name) VALUES ('Ñandú')"))
            with pytest.raises(IntegrityError, match="uq_clients_name_lower"), engine.begin() as c:
                c.execute(text("INSERT INTO clients (name) VALUES ('ñANDÚ')"))
        finally:
            engine.dispose()
    finally:
        pg_drop_database(name)


# --- Índices parciales --------------------------------------------------------------------------


def test_partial_indexes_are_partial_and_unique(engine):
    pauses = index_definition(engine, "uq_pauses_one_open_per_task")
    runs = index_definition(engine, "uq_test_runs_one_open_per_task")
    assert "UNIQUE" in pauses and "(task_id)" in pauses and "WHERE (resumed_on IS NULL)" in pauses
    assert "UNIQUE" in runs and "(task_id)" in runs and "WHERE (result IS NULL)" in runs


def test_only_one_open_pause_per_task(engine, task_ids):
    first, second = task_ids
    insert = text("INSERT INTO pauses (task_id, paused_on, resumed_on) VALUES (:t, :p, :r)")
    with engine.begin() as conn:
        conn.execute(insert, {"t": first, "p": "2026-11-17", "r": None})
        conn.execute(insert, {"t": second, "p": "2026-11-17", "r": None})  # otra tarea: bien
        # Cerradas puede haber todas las que se quiera, de cualquier tarea.
        for day in range(1, 4):
            conn.execute(insert, {"t": first, "p": f"2026-10-0{day}", "r": f"2026-10-0{day + 1}"})
    with pytest.raises(IntegrityError, match="uq_pauses_one_open_per_task"), engine.begin() as conn:
        conn.execute(insert, {"t": first, "p": "2026-11-20", "r": None})
    # Cerrar la abierta libera el cupo para una nueva.
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE pauses SET resumed_on = '2026-11-18' WHERE task_id = :t "
                "AND resumed_on IS NULL"
            ),
            {"t": first},
        )
        conn.execute(insert, {"t": first, "p": "2026-11-20", "r": None})


def test_only_one_open_test_run_per_task(engine, task_ids, users):
    first, second = task_ids
    user = next(iter(users.values()))
    open_run = text("INSERT INTO test_runs (task_id, entered_on) VALUES (:t, '2026-11-17')")
    passed = text(
        "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, registered_at, "
        "resolved_on) VALUES (:t, '2026-11-17', 'passed', :u, now(), '2026-11-18')"
    )
    with engine.begin() as conn:
        conn.execute(open_run, {"t": first})
        conn.execute(open_run, {"t": second})
        for _ in range(3):  # resultados registrados: sin límite
            conn.execute(passed, {"t": first, "u": user})
    with pytest.raises(IntegrityError, match="uq_test_runs_one_open_per_task"), engine.begin() as c:
        c.execute(open_run, {"t": first})


def test_concurrent_open_pauses_are_serialised_by_the_partial_index(engine, task_ids):
    """Dos conexiones reales intentan abrir la pausa de la misma tarea: gana una sola.

    La segunda espera al commit de la primera (la clave única parcial bloquea) y falla después.
    """
    from tests.pgutil import run_simultaneously

    task = task_ids[0]

    def attempt():
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO pauses (task_id, paused_on) VALUES (:t, '2026-11-17')"),
                {"t": task},
            )
            return "ok"

    results = run_simultaneously([attempt for _ in range(6)])
    assert sum(1 for r in results if r == "ok") == 1, results
    assert all(isinstance(r, IntegrityError) for r in results if r != "ok"), results
