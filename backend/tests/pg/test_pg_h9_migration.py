"""Migración 0004 en PostgreSQL: relleno con tipos nativos, índice parcial y restricciones.

Las pruebas comunes a los dos motores están en `tests/test_h9_backend_migration.py`; aquí lo que
solo se ve en PostgreSQL (catálogo, predicado del índice, restricciones validadas, disparadores).
"""

from datetime import date

import pytest
from alembic import command
from sqlalchemy import text

from app.db import make_engine
from tests.conftest import alembic_config
from tests.test_h9_backend_migration import _normalized, _seed_0003


def _constraints(engine, table):
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT conname, convalidated FROM pg_constraint "
                    "WHERE conrelid = CAST(:table AS regclass) AND contype = 'c'"
                ),
                {"table": table},
            ).all()
        )


def test_the_index_is_partial_on_closed_tasks(engine):
    with engine.connect() as conn:
        definition = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_tasks_closed_on'")
        ).scalar_one()
    assert "ON public.tasks" in definition and "(closed_on)" in definition
    assert "WHERE ((status)::text = 'closed'::text)" in definition


def test_the_columns_are_date_and_varchar_16(engine):
    with engine.connect() as conn:
        rows = {
            name: (kind, width)
            for name, kind, width in conn.execute(
                text(
                    "SELECT column_name, data_type, character_maximum_length "
                    "FROM information_schema.columns "
                    "WHERE table_name = 'tasks' AND column_name IN ('closed_on', 'closed_outcome')"
                )
            ).all()
        }
    assert rows == {"closed_on": ("date", None), "closed_outcome": ("character varying", 16)}


def test_the_checks_exist_and_are_validated(engine):
    checks = _constraints(engine, "tasks")
    assert checks["ck_tasks_closed_outcome_valid"] and checks["ck_tasks_closed_complete"]


def test_backfill_runs_on_postgresql_dates_and_the_checks_are_validated_afterwards(db_url):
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
        assert all(_constraints(engine, "tasks").values())
    finally:
        engine.dispose()


def test_the_downgrade_drops_the_index_the_constraints_and_the_columns(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "0003")
    engine = make_engine(db_url)
    try:
        with engine.connect() as conn:
            columns = conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns WHERE table_name = 'tasks' "
                    "AND column_name IN ('closed_on', 'closed_outcome')"
                )
            ).scalar_one()
            assert columns == 0
            assert not conn.execute(
                text("SELECT 1 FROM pg_indexes WHERE indexname = 'ix_tasks_closed_on'")
            ).all()
        assert not {"ck_tasks_closed_complete", "ck_tasks_closed_outcome_valid"} & set(
            _constraints(engine, "tasks")
        )
    finally:
        engine.dispose()


@pytest.mark.parametrize("target", ["0003", "base"])
def test_audit_triggers_are_untouched_by_the_migration(db_url, target):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    engine = make_engine(db_url)
    try:
        with engine.connect() as conn:
            triggers = {
                row[0]
                for row in conn.execute(
                    text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
                )
            }
        assert {"audit_log_no_update_delete", "audit_log_no_truncate"} <= triggers
    finally:
        engine.dispose()
    command.downgrade(config, target)
