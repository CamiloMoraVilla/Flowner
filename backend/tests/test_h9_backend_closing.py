"""Cierre de tareas (H9): `closed_on` y `closed_outcome` se fijan en cada cierre y se borran al
reabrir; la base exige que una tarea Cerrada los lleve y que las demás no.

Calendario (Colombia): noviembre 2026: lun 9 ... vie 13, (sáb 14, dom 15), lun 16 festivo, mar 17
... vie 20, lun 23, mar 24. El reloj de las pruebas se mueve con `at` (04:00 en Bogotá).
Escenario base: categoría 2 (6 días) con inicio el lunes 9 y «hoy» el viernes 13.
"""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Task
from tests.conftest import ADMIN_EMAIL
from tests.test_gantt_api import gantt
from tests.test_h8_status_api import lead, make_in_state, setstatus, setstatus_ok
from tests.test_tasks_pauses_api import (
    at,
    audit_entries,
    create_ok,
    pause_ok,
)
from tests.test_testing_api import result_ok, send_ok

MSG_OUTCOME_ONLY = "El resultado solo se indica al cerrar una tarea."


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def closed_fields(engine, task_id):
    with Session(engine) as db:
        task = db.get(Task, task_id)
        return task.status, task.closed_on, task.closed_outcome


def status_audit(engine):
    return audit_entries(engine, "task.status_changed")


# --- Aprobar una prueba ------------------------------------------------------------------------


def test_a_passed_test_closes_the_task_as_delivered_on_the_result_date(
    fake_clock, login, cid, engine
):
    dev, task_id = make_in_state(fake_clock, login, cid, "testing")  # entró a pruebas el 13
    dev = at(fake_clock, login, "2026-11-17")

    out = result_ok(dev, task_id, "passed", date="2026-11-16")

    assert (out["status"], out["closed_on"], out["closed_outcome"]) == (
        "closed",
        "2026-11-16",
        "delivered",
    )
    assert closed_fields(engine, task_id) == ("closed", date(2026, 11, 16), "delivered")
    detail = audit_entries(engine, "task.test_passed")[0]["detail"]
    assert detail == {
        "date": "2026-11-16",
        "business_days": 0,
        "outcome": "delivered",
        "closed_on": "2026-11-16",
    }


def test_a_passed_test_without_a_date_closes_today(fake_clock, login, cid, engine):
    dev, task_id = make_in_state(fake_clock, login, cid, "testing")
    dev = at(fake_clock, login, "2026-11-18")
    out = result_ok(dev, task_id, "passed")
    assert (out["closed_on"], out["closed_outcome"]) == ("2026-11-18", "delivered")


def test_a_failed_test_does_not_close_the_task(fake_clock, login, cid, engine):
    dev, task_id = make_in_state(fake_clock, login, cid, "testing")
    out = result_ok(dev, task_id, "failed", correction_days=2)
    assert out["status"] == "in_progress"
    assert (out["closed_on"], out["closed_outcome"]) == (None, None)
    assert closed_fields(engine, task_id) == ("in_progress", None, None)
    assert "outcome" not in audit_entries(engine, "task.test_failed")[0]["detail"]


# --- set-status a Cerrada ----------------------------------------------------------------------


@pytest.mark.parametrize("state", ["scheduled", "in_progress", "paused", "testing"])
def test_closing_without_an_outcome_is_delivered_today(fake_clock, login, cid, engine, state):
    _, task_id = make_in_state(fake_clock, login, cid, state)

    out = setstatus_ok(lead(fake_clock, login), task_id, "closed")

    assert (out["status"], out["closed_on"], out["closed_outcome"]) == (
        "closed",
        "2026-11-13",
        "delivered",
    )
    assert closed_fields(engine, task_id) == ("closed", date(2026, 11, 13), "delivered")
    detail = status_audit(engine)[0]["detail"]
    assert (detail["outcome"], detail["closed_on"]) == ("delivered", "2026-11-13")


@pytest.mark.parametrize("state", ["scheduled", "in_progress", "paused", "testing"])
def test_closing_as_cancelled_keeps_the_outcome(fake_clock, login, cid, engine, state):
    _, task_id = make_in_state(fake_clock, login, cid, state)

    out = setstatus_ok(lead(fake_clock, login), task_id, "closed", outcome="cancelled")

    assert (out["status"], out["closed_on"], out["closed_outcome"]) == (
        "closed",
        "2026-11-13",
        "cancelled",
    )
    assert closed_fields(engine, task_id) == ("closed", date(2026, 11, 13), "cancelled")
    detail = status_audit(engine)[0]["detail"]
    assert (detail["outcome"], detail["closed_on"]) == ("cancelled", "2026-11-13")


def test_closing_with_an_explicit_delivered_outcome_and_a_past_date(fake_clock, login, cid, engine):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")

    out = setstatus_ok(
        lead(fake_clock, login), task_id, "closed", outcome="delivered", date="2026-11-11"
    )

    assert (out["closed_on"], out["closed_outcome"]) == ("2026-11-11", "delivered")
    assert closed_fields(engine, task_id) == ("closed", date(2026, 11, 11), "delivered")


def test_a_null_outcome_is_the_same_as_none(fake_clock, login, cid, engine):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    out = setstatus_ok(lead(fake_clock, login), task_id, "closed", outcome=None)
    assert out["closed_outcome"] == "delivered"


@pytest.mark.parametrize(
    ("state", "target"),
    [("scheduled", "in_progress"), ("in_progress", "testing"), ("testing", "in_progress")],
)
@pytest.mark.parametrize("outcome", ["delivered", "cancelled"])
def test_an_outcome_with_another_target_is_422_and_changes_nothing(
    fake_clock, login, cid, engine, state, target, outcome
):
    _, task_id = make_in_state(fake_clock, login, cid, state)
    api = lead(fake_clock, login)

    response = setstatus(api, task_id, target, outcome=outcome)

    assert response.status_code == 422
    assert response.json()["detail"] == MSG_OUTCOME_ONLY
    assert closed_fields(engine, task_id)[1:] == (None, None)
    assert closed_fields(engine, task_id)[0] == state
    assert status_audit(engine) == []


def test_reopening_with_an_outcome_is_422(fake_clock, login, cid, engine):
    _, task_id = make_in_state(fake_clock, login, cid, "closed")
    response = setstatus(
        lead(fake_clock, login), task_id, "in_progress", days=2, outcome="cancelled"
    )
    assert response.status_code == 422
    assert response.json()["detail"] == MSG_OUTCOME_ONLY
    assert closed_fields(engine, task_id)[0] == "closed"


@pytest.mark.parametrize("outcome", ["done", "", "Delivered", 1, True])
def test_an_unknown_outcome_is_422(fake_clock, login, cid, engine, outcome):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    response = setstatus(lead(fake_clock, login), task_id, "closed", outcome=outcome)
    assert response.status_code == 422
    assert closed_fields(engine, task_id) == ("in_progress", None, None)


def test_a_developer_cannot_set_the_outcome(fake_clock, login, cid, engine):
    dev, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    response = setstatus(dev, task_id, "closed", outcome="cancelled")
    assert response.status_code == 403
    assert closed_fields(engine, task_id) == ("in_progress", None, None)


# --- Reabrir -----------------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["delivered", "cancelled"])
def test_reopening_a_closed_task_clears_the_closing_fields(fake_clock, login, cid, engine, outcome):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    api = lead(fake_clock, login)
    setstatus_ok(api, task_id, "closed", outcome=outcome)
    assert closed_fields(engine, task_id) == ("closed", date(2026, 11, 13), outcome)

    reopened = setstatus_ok(api, task_id, "in_progress", days=2)

    assert reopened["status"] == "in_progress"
    assert (reopened["closed_on"], reopened["closed_outcome"]) == (None, None)
    assert closed_fields(engine, task_id) == ("in_progress", None, None)


def test_reopening_after_a_passed_test_and_closing_again_sets_the_new_date(
    fake_clock, login, cid, engine
):
    dev, task_id = make_in_state(fake_clock, login, cid, "closed")
    assert closed_fields(engine, task_id) == ("closed", date(2026, 11, 13), "delivered")
    api = at(fake_clock, login, "2026-11-17", ADMIN_EMAIL)

    reopened = setstatus_ok(api, task_id, "in_progress", days=1)
    assert (reopened["closed_on"], reopened["closed_outcome"]) == (None, None)

    closed = setstatus_ok(api, task_id, "closed", outcome="cancelled")
    assert (closed["closed_on"], closed["closed_outcome"]) == ("2026-11-17", "cancelled")


def test_a_task_that_leaves_testing_without_closing_keeps_the_fields_empty(
    fake_clock, login, cid, engine
):
    _, task_id = make_in_state(fake_clock, login, cid, "testing")
    out = setstatus_ok(lead(fake_clock, login), task_id, "in_progress")
    assert (out["closed_on"], out["closed_outcome"]) == (None, None)
    assert closed_fields(engine, task_id) == ("in_progress", None, None)


# --- La vista de tarea lo trae siempre ---------------------------------------------------------


def test_every_task_view_carries_the_closing_fields(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-13")
    created = create_ok(dev, cid, start_date="2026-11-09", category=1)
    assert (created["closed_on"], created["closed_outcome"]) == (None, None)
    paused = pause_ok(dev, created["id"], "2026-11-12")
    assert (paused["closed_on"], paused["closed_outcome"]) == (None, None)
    listed = dev.get("/tasks").json()
    assert all(
        "closed_on" in t and "closed_outcome" in t and t["closed_on"] is None for t in listed
    )
    for row in gantt(dev)["rows"]:
        for task in row["tasks"]:
            assert (task["closed_on"], task["closed_outcome"]) == (None, None)

    send_task = create_ok(dev, cid, start_date="2026-11-09", category=2, title="Otra")
    send_ok(dev, send_task["id"], "2026-11-13")
    board = dev.get("/testing").json()
    assert board[0]["task"]["closed_on"] is None and board[0]["task"]["closed_outcome"] is None

    setstatus_ok(lead(fake_clock, login), send_task["id"], "closed", outcome="cancelled")
    closed = dev.get("/tasks", params={"status": "closed"}).json()
    assert [(t["closed_on"], t["closed_outcome"]) for t in closed] == [("2026-11-13", "cancelled")]


# --- La base exige la coherencia ---------------------------------------------------------------


def _update(engine, task_id, **values):
    with Session(engine) as db:
        task = db.get(Task, task_id)
        for key, value in values.items():
            setattr(task, key, value)
        db.commit()


def test_the_database_rejects_a_closed_task_without_its_closing_fields(
    fake_clock, login, cid, engine
):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    with pytest.raises(IntegrityError, match="ck_tasks_closed_complete"):
        _update(engine, task_id, status="closed")
    with pytest.raises(IntegrityError, match="ck_tasks_closed_complete"):
        _update(engine, task_id, status="closed", closed_on=date(2026, 11, 13))
    with pytest.raises(IntegrityError, match="ck_tasks_closed_complete"):
        _update(engine, task_id, status="closed", closed_outcome="delivered")


def test_the_database_rejects_closing_fields_on_an_open_task(fake_clock, login, cid, engine):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    for values in (
        {"closed_on": date(2026, 11, 13)},
        {"closed_outcome": "delivered"},
        {"closed_on": date(2026, 11, 13), "closed_outcome": "cancelled"},
    ):
        with pytest.raises(IntegrityError, match="ck_tasks_closed_complete"):
            _update(engine, task_id, **values)
    assert closed_fields(engine, task_id) == ("in_progress", None, None)


def test_the_database_rejects_an_unknown_outcome(fake_clock, login, cid, engine):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    with pytest.raises(IntegrityError, match="ck_tasks_closed_outcome_valid"):
        _update(
            engine, task_id, status="closed", closed_on=date(2026, 11, 13), closed_outcome="done"
        )


def test_closing_invariant_holds_for_every_task_after_the_flows(fake_clock, login, cid, engine):
    for state in ("scheduled", "in_progress", "paused", "testing", "closed"):
        make_in_state(fake_clock, login, cid, state)
    with Session(engine) as db:
        for task in db.scalars(select(Task)):
            assert (task.status == "closed") == (task.closed_on is not None), task.id
            assert (task.status == "closed") == (task.closed_outcome is not None), task.id


def test_reopening_records_the_cleared_closing_fields_in_the_audit_changes(
    fake_clock, login, cid, engine
):
    _, task_id = make_in_state(fake_clock, login, cid, "in_progress")
    api = lead(fake_clock, login)
    setstatus_ok(api, task_id, "closed", outcome="cancelled")
    setstatus_ok(api, task_id, "in_progress", days=2)
    closing, reopening = (e["detail"] for e in status_audit(engine))
    # Al cerrar, `changes` no incluye los campos de cierre (van como `outcome` y `closed_on`).
    assert "closed_on" not in closing["changes"] and "closed_outcome" not in closing["changes"]
    assert reopening["changes"]["closed_on"] == ["2026-11-13", None]
    assert reopening["changes"]["closed_outcome"] == ["cancelled", None]
