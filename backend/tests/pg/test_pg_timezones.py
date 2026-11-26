"""Fechas y zonas horarias en PostgreSQL.

Los instantes se guardan como `timestamptz` y vuelven en UTC con zona (`UTCDateTime`) sin importar
la zona de la sesión; los días del negocio (`date`) son los de Bogotá y los decide el backend.
"""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app import clock
from app.db import make_engine
from app.models import AuditLog, Pause, Task
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL

BOGOTA = timezone(timedelta(hours=-5))


def test_the_columns_are_timestamptz_and_date(engine):
    with engine.connect() as conn:
        types = dict(
            conn.execute(
                text(
                    "SELECT table_name || '.' || column_name, data_type "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name IN "
                    "('created_at', 'last_seen_at', 'registered_at', 'start_date', 'end_date', "
                    "'paused_on', 'resumed_on', 'entered_on', 'resolved_on')"
                )
            ).all()
        )
    for name, data_type in types.items():
        if name.rsplit(".", 1)[1] in ("created_at", "last_seen_at", "registered_at"):
            assert data_type == "timestamp with time zone", name
        else:
            assert data_type == "date", name
    assert len(types) >= 12


@pytest.mark.parametrize("zone", ["America/Bogota", "UTC", "Pacific/Auckland", "Asia/Kolkata"])
def test_instants_round_trip_in_utc_whatever_the_session_zone(db_url, engine, zone):
    # Otro motor sobre la misma base, con la zona de la sesión cambiada en cada conexión.
    other = make_engine(db_url)

    @event.listens_for(other, "connect")
    def set_zone(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute(f"SET TIME ZONE '{zone}'")
        cursor.close()

    moment = datetime(2026, 11, 17, 23, 30, tzinfo=BOGOTA)  # = 2026-11-18 04:30 UTC
    try:
        with Session(other, expire_on_commit=False) as db:
            row = AuditLog(action="zona", detail={}, created_at=moment)
            db.add(row)
            db.commit()
            row_id = row.id
        with Session(other) as db:
            loaded = db.get(AuditLog, row_id)
            assert loaded.created_at == moment
            assert loaded.created_at.utcoffset() == timedelta(0)
            assert loaded.created_at.tzinfo is UTC or loaded.created_at.tzinfo.utcoffset(
                None
            ) == timedelta(0)
        with engine.connect() as conn:  # y la sesión por defecto ve el mismo instante
            assert conn.execute(
                text("SELECT created_at = :m FROM audit_log WHERE id = :i"),
                {"m": moment, "i": row_id},
            ).scalar_one()
            assert (
                conn.execute(
                    text(
                        "SELECT (created_at AT TIME ZONE 'UTC')::text FROM audit_log WHERE id = :i"
                    ),
                    {"i": row_id},
                ).scalar_one()
                == "2026-11-18 04:30:00"
            )
    finally:
        other.dispose()


def test_naive_datetimes_are_rejected_before_reaching_the_database(engine):
    with Session(engine) as db:
        db.add(AuditLog(action="ingenua", detail={}, created_at=datetime(2026, 11, 17, 12, 0)))
        with pytest.raises(Exception, match="zona horaria"):
            db.flush()


def test_dates_are_stored_as_plain_days_and_do_not_shift(engine, users, db_url):
    other = make_engine(db_url)

    @event.listens_for(other, "connect")
    def set_zone(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("SET TIME ZONE 'Pacific/Auckland'")
        cursor.close()

    try:
        with Session(other, expire_on_commit=False) as db:
            db.execute(text("INSERT INTO clients (name) VALUES ('C')"))
            client_id = db.execute(text("SELECT id FROM clients")).scalar_one()
            task = Task(
                title="T",
                client_id=client_id,
                assignee_id=users[DEV_EMAIL],
                created_by_id=users[ADMIN_EMAIL],
                type="bot",
                category=1,
                start_date=date(2026, 11, 17),
                end_date=date(2026, 11, 19),
            )
            db.add(task)
            db.flush()
            db.add(Pause(task_id=task.id, paused_on=date(2026, 11, 18)))
            db.commit()
            task_id = task.id
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT start_date::text, end_date::text FROM tasks WHERE id = :i"),
                {"i": task_id},
            ).one()
            assert tuple(row) == ("2026-11-17", "2026-11-19")
            assert (
                conn.execute(text("SELECT paused_on::text FROM pauses")).scalar_one()
                == "2026-11-18"
            )
    finally:
        other.dispose()


def test_today_is_the_bogota_day_not_the_utc_day(fake_clock):
    """A las 23:30 de Bogotá ya es el día siguiente en UTC; «hoy» sigue siendo el de Bogotá."""
    fake_clock.current = datetime(2026, 11, 18, 4, 30, tzinfo=UTC)
    assert clock.today() == date(2026, 11, 17)
    fake_clock.current = datetime(2026, 11, 18, 5, 0, tzinfo=UTC)
    assert clock.today() == date(2026, 11, 18)
    # PostgreSQL, en cambio, con su zona por defecto de sesión, puede dar otro día: la app nunca
    # usa `CURRENT_DATE` de la base para decidir el día hábil.
