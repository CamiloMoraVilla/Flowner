import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app.db import Base, make_engine
from tests.conftest import alembic_config

EXPECTED_TABLES = {
    "audit_log",
    "clients",
    "comments",
    "login_attempts",
    "pauses",
    "tasks",
    "test_runs",
    "user_sessions",
    "users",
}


def test_upgrade_creates_every_table(engine):
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())


def test_models_match_the_migration(engine):
    """Si alguien cambia un modelo sin escribir la migración, esta prueba falla."""
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_downgrade_removes_every_table(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    engine = make_engine(db_url)
    try:
        assert EXPECTED_TABLES.isdisjoint(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_twice_is_harmless(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.upgrade(config, "head")


def test_postgresql_sql_can_be_generated(db_url, capsys):
    """Genera el SQL para PostgreSQL sin conectarse: sirve de revisión de la migración."""
    config = alembic_config("postgresql+psycopg://user:secret@localhost/flowner")
    command.upgrade(config, "head", sql=True)
    sql = capsys.readouterr().out
    assert "CREATE TABLE audit_log" in sql
    assert "CREATE TRIGGER audit_log_no_update_delete" in sql
    assert "CREATE TRIGGER audit_log_no_truncate" in sql
    assert "CREATE UNIQUE INDEX uq_pauses_one_open_per_task" in sql
    assert "WHERE resumed_on IS NULL" in sql


def test_0002_can_go_down_to_0001_and_up_again(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "0001")
    engine = make_engine(db_url)
    try:
        columns = {c["name"] for c in inspect(engine).get_columns("test_runs")}
        assert {"resolved_on", "correction_days", "previous_cycle"}.isdisjoint(columns)
    finally:
        engine.dispose()
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        columns = {c["name"] for c in inspect(engine).get_columns("test_runs")}
        assert {"resolved_on", "correction_days", "previous_cycle"} <= columns
        # El índice parcial de una sola prueba pendiente por tarea sobrevive al cambio.
        indexes = {i["name"] for i in inspect(engine).get_indexes("test_runs")}
        assert "uq_test_runs_one_open_per_task" in indexes
    finally:
        engine.dispose()


def test_0002_postgresql_sql_has_explicit_not_null_checks(db_url, capsys):
    config = alembic_config("postgresql+psycopg://user:secret@localhost/flowner")
    command.upgrade(config, "0001:0002", sql=True)
    sql = capsys.readouterr().out
    assert "ADD COLUMN previous_cycle JSON" in sql
    assert "ck_test_runs_resolved_after_entry" in sql
    assert "correction_days IS NOT NULL AND correction_days BETWEEN 1 AND 3650" in sql


def test_0003_postgresql_sql_widens_result_and_accepts_cancelled(db_url, capsys):
    config = alembic_config("postgresql+psycopg://user:secret@localhost/flowner")
    command.upgrade(config, "0002:0003", sql=True)
    sql = capsys.readouterr().out
    assert "ALTER COLUMN result TYPE VARCHAR(16)" in sql
    assert "result IN ('passed', 'failed', 'cancelled')" in sql
    assert "result = 'cancelled' AND correction_days IS NULL AND previous_cycle IS NULL" in sql
    assert "registered_by_id IS NOT NULL AND registered_at IS NOT NULL" in sql


@pytest.mark.sqlite_only  # los datos se insertan con SQL de SQLite; en PostgreSQL: tests/pg
def test_0003_can_go_down_to_0002_and_up_again(db_url):
    """La bajada borra las canceladas y conserva el resto; la subida las vuelve a admitir."""
    from sqlalchemy import text

    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, is_admin, is_developer, "
                    "is_active, created_at) VALUES "
                    "(1, 'U', 'u@x.co', 'h', 1, 1, 1, '2026-11-01 00:00:00')"
                )
            )
            conn.execute(text("INSERT INTO clients (id, name) VALUES (1, 'C')"))
            conn.execute(
                text(
                    "INSERT INTO tasks (id, title, client_id, assignee_id, created_by_id, type, "
                    "category, status, start_date, end_date, created_at) VALUES "
                    "(1, 'T', 1, 1, 1, 'bot', 1, 'in_progress', '2026-11-02', '2026-11-04', "
                    "'2026-11-01 00:00:00')"
                )
            )
            for result in ("passed", "cancelled"):
                conn.execute(
                    text(
                        "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, "
                        "registered_at, resolved_on) VALUES "
                        "(1, '2026-11-05', :result, 1, '2026-11-06 00:00:00', '2026-11-06')"
                    ),
                    {"result": result},
                )
        command.downgrade(config, "0002")
        with engine.connect() as conn:
            results = conn.execute(text("SELECT result FROM test_runs")).scalars().all()
        assert results == ["passed"]
        command.upgrade(config, "head")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO test_runs (task_id, entered_on, result, registered_by_id, "
                    "registered_at, resolved_on) VALUES "
                    "(1, '2026-11-07', 'cancelled', 1, '2026-11-08 00:00:00', '2026-11-08')"
                )
            )
    finally:
        engine.dispose()
