"""Reglas que protege la base de datos, no solo el código."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.models import AuditLog, Client, Pause, Task, TestRun, User


def make_user(session, email="ana@example.com", **overrides):
    values = {"name": "Ana", "email": email, "password_hash": "hash", "is_developer": True}
    values.update(overrides)
    user = User(**values)
    session.add(user)
    session.commit()
    return user


def make_client(session, name="Cliente 1"):
    client = Client(name=name)
    session.add(client)
    session.commit()
    return client


def make_task(session, user, client, **overrides):
    values = {
        "title": "Bot de prueba",
        "client_id": client.id,
        "assignee_id": user.id,
        "created_by_id": user.id,
        "type": "bot",
        "category": 2,
        "start_date": date(2026, 11, 16),
    }
    values.update(overrides)
    task = Task(**values)
    session.add(task)
    session.commit()
    return task


@pytest.fixture
def base(session):
    user = make_user(session)
    client = make_client(session)
    return session, user, client


# --- Usuarios ----------------------------------------------------------------------------------


def test_email_must_be_lowercase(session):
    with pytest.raises(IntegrityError):
        make_user(session, email="Ana@Example.com")


def test_email_is_unique(session):
    make_user(session)
    with pytest.raises(IntegrityError):
        make_user(session)


def test_user_needs_at_least_one_role(session):
    with pytest.raises(IntegrityError):
        make_user(session, is_admin=False, is_developer=False)


def test_user_defaults(session):
    user = make_user(session)
    assert user.is_active is True
    assert user.is_admin is False
    assert user.created_at.tzinfo is UTC


def test_client_name_is_unique_whatever_the_case(session):
    make_client(session, "Cliente 1")
    with pytest.raises(IntegrityError):
        make_client(session, "Cliente 1")
    session.rollback()
    with pytest.raises(IntegrityError):
        make_client(session, "CLIENTE 1")


# --- Tareas ------------------------------------------------------------------------------------


def test_task_needs_a_category_from_1_to_4(base):
    session, user, client = base
    for category in (1, 4):
        make_task(session, user, client, category=category)
    for category in (0, 5, None):
        with pytest.raises(IntegrityError):
            make_task(session, user, client, category=category)
        session.rollback()


def test_task_cannot_have_fix_days(base):
    session, user, client = base
    with pytest.raises(IntegrityError):
        make_task(session, user, client, category=2, fix_days=3)


def test_fix_needs_days_and_no_category(base):
    session, user, client = base
    make_task(session, user, client, type="fix", category=None, fix_days=5)
    with pytest.raises(IntegrityError):
        make_task(session, user, client, type="fix", category=None, fix_days=None)
    session.rollback()
    with pytest.raises(IntegrityError):
        make_task(session, user, client, type="fix", category=2, fix_days=5)
    session.rollback()
    with pytest.raises(IntegrityError):
        make_task(session, user, client, type="fix", category=None, fix_days=0)


def test_task_type_status_and_priority_are_limited(base):
    session, user, client = base
    for field, value in (("type", "epic"), ("status", "done"), ("priority", "urgent")):
        with pytest.raises(IntegrityError):
            make_task(session, user, client, **{field: value})
        session.rollback()


def test_task_defaults_to_scheduled(base):
    session, user, client = base
    task = make_task(session, user, client)
    assert task.status == "scheduled"
    assert task.priority == "medium"
    assert task.end_date is None


def test_end_date_cannot_precede_start_date(base):
    session, user, client = base
    with pytest.raises(IntegrityError):
        make_task(session, user, client, end_date=date(2026, 11, 1))


def test_task_needs_an_existing_client_and_assignee(base):
    session, user, client = base
    with pytest.raises(IntegrityError):
        make_task(session, user, client, client_id=999)
    session.rollback()
    with pytest.raises(IntegrityError):
        make_task(session, user, client, assignee_id=999)


def test_client_in_use_cannot_be_deleted(base):
    session, user, client = base
    make_task(session, user, client)
    with pytest.raises(IntegrityError):
        session.execute(text("DELETE FROM clients WHERE id = :id"), {"id": client.id})


# --- Pausas ------------------------------------------------------------------------------------


def test_only_one_open_pause_per_task(base):
    session, user, client = base
    task = make_task(session, user, client)
    session.add(Pause(task_id=task.id, paused_on=date(2026, 11, 18)))
    session.commit()
    session.add(Pause(task_id=task.id, paused_on=date(2026, 11, 19)))
    with pytest.raises(IntegrityError):
        session.commit()


def test_many_closed_pauses_and_one_open_are_allowed(base):
    session, user, client = base
    task = make_task(session, user, client)
    session.add_all(
        [
            Pause(task_id=task.id, paused_on=date(2026, 11, 17), resumed_on=date(2026, 11, 18)),
            Pause(task_id=task.id, paused_on=date(2026, 11, 19), resumed_on=date(2026, 11, 20)),
            Pause(task_id=task.id, paused_on=date(2026, 11, 23)),
        ]
    )
    session.commit()


def test_pause_must_be_resumed_after_it_started(base):
    session, user, client = base
    task = make_task(session, user, client)
    session.add(Pause(task_id=task.id, paused_on=date(2026, 11, 18), resumed_on=date(2026, 11, 18)))
    with pytest.raises(IntegrityError):
        session.commit()


# --- Pruebas -----------------------------------------------------------------------------------


def test_only_one_pending_test_per_task(base):
    session, user, client = base
    task = make_task(session, user, client)
    session.add(TestRun(task_id=task.id, entered_on=date(2026, 11, 20)))
    session.commit()
    session.add(TestRun(task_id=task.id, entered_on=date(2026, 11, 23)))
    with pytest.raises(IntegrityError):
        session.commit()


def test_test_result_needs_who_and_when(base):
    session, user, client = base
    task = make_task(session, user, client)
    session.add(TestRun(task_id=task.id, entered_on=date(2026, 11, 20), result="passed"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    # Con quién y cuándo, pero sin la fecha efectiva del resultado: tampoco vale.
    session.add(
        TestRun(
            task_id=task.id,
            entered_on=date(2026, 11, 20),
            result="passed",
            registered_by_id=user.id,
            registered_at=datetime(2026, 11, 23, 15, 0, tzinfo=UTC),
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(
        TestRun(
            task_id=task.id,
            entered_on=date(2026, 11, 20),
            result="passed",
            registered_by_id=user.id,
            registered_at=datetime(2026, 11, 23, 15, 0, tzinfo=UTC),
            resolved_on=date(2026, 11, 23),
        )
    )
    session.commit()


def test_test_result_is_limited_to_passed_or_failed(base):
    session, user, client = base
    task = make_task(session, user, client)
    session.add(
        TestRun(
            task_id=task.id,
            entered_on=date(2026, 11, 20),
            result="maybe",
            registered_by_id=user.id,
            registered_at=datetime(2026, 11, 23, 15, 0, tzinfo=UTC),
            resolved_on=date(2026, 11, 23),
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()


def test_a_cancelled_test_is_complete_without_correction_days_or_previous_cycle(base):
    session, user, client = base
    task = make_task(session, user, client)
    for bad in (
        {"correction_days": 3},
        {"previous_cycle": {"type": "bot"}},
        {"resolved_on": None},
        {"registered_by_id": None},
        {"registered_at": None},
        {"resolved_on": date(2026, 11, 19)},  # antes del ingreso
    ):
        _closed_run(session, user, task, result="cancelled", **bad)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
    _closed_run(session, user, task, result="cancelled")
    session.commit()
    stored = session.scalar(select(TestRun))
    assert stored.result == "cancelled" and len(stored.result) == 9
    # Una cancelada no ocupa el lugar de la prueba pendiente.
    session.add(TestRun(task_id=task.id, entered_on=date(2026, 11, 24)))
    session.commit()


def _closed_run(session, user, task, **overrides):
    fields = {
        "task_id": task.id,
        "entered_on": date(2026, 11, 20),
        "registered_by_id": user.id,
        "registered_at": datetime(2026, 11, 23, 15, 0, tzinfo=UTC),
        "resolved_on": date(2026, 11, 23),
    }
    fields.update(overrides)
    session.add(TestRun(**fields))


def test_failed_test_needs_correction_days_and_the_previous_cycle(base):
    session, user, client = base
    task = make_task(session, user, client)
    cycle = {"type": "bot", "category": 2, "pauses": []}
    for bad in (
        {"result": "failed"},
        {"result": "failed", "correction_days": 3},
        {"result": "failed", "previous_cycle": cycle},
        {"result": "failed", "correction_days": 0, "previous_cycle": cycle},
        {"result": "failed", "correction_days": 3651, "previous_cycle": cycle},
    ):
        _closed_run(session, user, task, **bad)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
    _closed_run(session, user, task, result="failed", correction_days=3, previous_cycle=cycle)
    session.commit()
    stored = session.scalar(select(TestRun))
    assert stored.previous_cycle == cycle and stored.correction_days == 3


def test_passed_test_carries_no_correction_days_or_previous_cycle(base):
    session, user, client = base
    task = make_task(session, user, client)
    for bad in ({"correction_days": 3}, {"previous_cycle": {"type": "bot"}}):
        _closed_run(session, user, task, result="passed", **bad)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
    _closed_run(session, user, task, result="passed")
    session.commit()
    assert session.scalar(select(TestRun)).previous_cycle is None


def test_pending_test_cannot_carry_result_fields(base):
    session, user, client = base
    task = make_task(session, user, client)
    for extra in (
        {"resolved_on": date(2026, 11, 23)},
        {"correction_days": 2},
        {"previous_cycle": {"type": "bot"}},
    ):
        session.add(TestRun(task_id=task.id, entered_on=date(2026, 11, 20), **extra))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_a_result_cannot_be_dated_before_the_entry(base):
    session, user, client = base
    task = make_task(session, user, client)
    _closed_run(session, user, task, result="passed", resolved_on=date(2026, 11, 19))
    with pytest.raises(IntegrityError):
        session.commit()


# --- Auditoría de solo inserción ---------------------------------------------------------------


def _audit_row(session, user):
    row = AuditLog(user_id=user.id, action="login", detail={"ok": True})
    session.add(row)
    session.commit()
    return row


def test_audit_rows_can_be_inserted(base):
    session, user, _ = base
    row = _audit_row(session, user)
    assert row.id is not None
    assert row.created_at.tzinfo is UTC


def test_audit_rows_cannot_be_updated(base):
    session, user, _ = base
    row = _audit_row(session, user)
    with pytest.raises(DBAPIError, match="solo inserción"):
        session.execute(text("UPDATE audit_log SET action = 'otra' WHERE id = :id"), {"id": row.id})


def test_audit_rows_cannot_be_deleted(base):
    session, user, _ = base
    row = _audit_row(session, user)
    with pytest.raises(DBAPIError, match="solo inserción"):
        session.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": row.id})


def test_user_with_audit_history_cannot_be_deleted(base):
    session, user, _ = base
    _audit_row(session, user)
    with pytest.raises(IntegrityError):
        session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user.id})
