"""Contrato H9, sección 1: dónde se fijan y se borran `closed_on` y `closed_outcome`.

Escritas desde `h9-contract.md`, sin mirar la implementación. Calendario y escenarios base
(creados el viernes 2026-11-13 por el desarrollador 1) en `test_h8_contract_support.py`:

- Programada: inicio martes 17, categoría 1 (fin jueves 19).
- En desarrollo: inicio lunes 9, categoría 2 (fin martes 17).
- Festivo: lunes 2026-11-16.
"""

# ruff: noqa: F811  (el fixture `cid` importado se pide como argumento)

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Task
from tests.conftest import DEV_EMAIL
from tests.test_gantt_api import gantt, row_of
from tests.test_h8_contract_support import (
    OMIT,
    assert_rejected,
    change,
    change_ok,
    cid,  # noqa: F401
    clients_at,
    d,
    listing_of,
    make_in_progress,
    make_in_state,
    make_scheduled,
    state,
    status_changes,
)
from tests.test_tasks_pauses_api import create_ok, pause_ok, resume_ok
from tests.test_testing_api import fail_ok, result_ok, send_ok

MSG_OUTCOME_ONLY = "El resultado solo se indica al cerrar una tarea."


# --- Ayudantes ---------------------------------------------------------------------------------


def closing_of(engine, task_id):
    with Session(engine) as db:
        task = db.get(Task, task_id)
        return task.status, task.closed_on, task.closed_outcome


def assert_closing_invariant(engine):
    """`closed` si y solo si hay fecha de cierre y resultado; el resultado es de los dos válidos."""
    with Session(engine) as db:
        for task in db.scalars(select(Task)):
            closed = task.status == "closed"
            assert (task.closed_on is not None) == closed, (task.id, task.status, task.closed_on)
            assert (task.closed_outcome is not None) == closed, (task.id, task.closed_outcome)
            assert task.closed_outcome in (None, "delivered", "cancelled"), task.id


def assert_view(body, day, outcome):
    assert body["status"] == "closed", body
    assert (body["closed_on"], body["closed_outcome"]) == (day, outcome), body


def assert_open_view(body):
    assert body["status"] != "closed", body
    assert "closed_on" in body and "closed_outcome" in body, sorted(body)
    assert (body["closed_on"], body["closed_outcome"]) == (None, None), body


def audit_detail(engine, action, task_id, index=-1):
    with Session(engine) as db:
        rows = db.scalars(
            select(AuditLog)
            .where(AuditLog.action == action, AuditLog.entity_id == task_id)
            .order_by(AuditLog.id)
        ).all()
    assert rows, f"no hay auditoría {action}"
    return rows[index].detail


# --- Aprobar una prueba ------------------------------------------------------------------------


@pytest.mark.parametrize("explicit", [None, "2026-11-12"], ids=["today", "past-date"])
def test_approving_a_test_closes_the_task_as_delivered_on_the_result_date(
    fake_clock, login, cid, engine, explicit
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    send_ok(owner, task["id"], "2026-11-11")
    done = result_ok(
        owner, task["id"], "passed", **({} if explicit is None else {"date": explicit})
    )
    day = explicit or "2026-11-13"
    assert_view(done, day, "delivered")
    assert closing_of(engine, task["id"]) == ("closed", d(day), "delivered")
    assert_view(listing_of(leader, task["id"]), day, "delivered")
    detail = audit_detail(engine, "task.test_passed", task["id"])
    assert (detail["outcome"], detail["closed_on"]) == ("delivered", day), detail
    assert detail["date"] == day
    assert_closing_invariant(engine)


def test_a_failed_test_does_not_close_and_leaves_both_fields_empty(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    send_ok(owner, task["id"], "2026-11-12")
    back = fail_ok(owner, task["id"], 2)
    assert_open_view(back)
    assert closing_of(engine, task["id"]) == ("in_progress", None, None)
    assert_open_view(listing_of(leader, task["id"]))
    assert_closing_invariant(engine)


# --- set-status a «Cerrada» ---------------------------------------------------------------------


CLOSE_SOURCES = ["scheduled", "in_progress", "paused", "testing"]
OUTCOMES = [OMIT, "delivered", "cancelled"]


@pytest.mark.parametrize("current", CLOSE_SOURCES)
@pytest.mark.parametrize("outcome", OUTCOMES, ids=["omitted", "delivered", "cancelled"])
def test_closing_by_hand_sets_the_fields_with_today_as_the_default_date(
    fake_clock, login, cid, engine, current, outcome
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state(current, owner, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task_id, "closed", outcome=outcome)
    expected = "delivered" if outcome is OMIT else outcome
    assert_view(done, "2026-11-17", expected)
    assert closing_of(engine, task_id) == ("closed", d("2026-11-17"), expected)
    assert_view(listing_of(leader, task_id), "2026-11-17", expected)
    detail = audit_detail(engine, "task.status_changed", task_id)
    assert (detail["outcome"], detail["closed_on"]) == (expected, "2026-11-17"), detail
    assert_closing_invariant(engine)


@pytest.mark.parametrize("current", ["in_progress", "paused", "testing"])
@pytest.mark.parametrize("outcome", ["delivered", "cancelled"])
def test_closing_by_hand_uses_the_effect_date_when_given(
    fake_clock, login, cid, engine, current, outcome
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state(current, owner, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task_id, "closed", date="2026-11-13", outcome=outcome)
    assert_view(done, "2026-11-13", outcome)
    assert closing_of(engine, task_id) == ("closed", d("2026-11-13"), outcome)
    detail = audit_detail(engine, "task.status_changed", task_id)
    assert (detail["outcome"], detail["closed_on"]) == (outcome, "2026-11-13"), detail
    assert_closing_invariant(engine)


def test_an_explicit_null_outcome_means_delivered(fake_clock, login, cid, engine):
    """`outcome` es opcional (`delivered` por omisión); el tipo del cliente admite null."""
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("in_progress", owner, cid)
    done = change_ok(leader, task_id, "closed", outcome=None)
    assert_view(done, "2026-11-13", "delivered")
    assert_closing_invariant(engine)


@pytest.mark.parametrize("bad", ["foo", "", "Delivered", "closed", 1, True, ["delivered"]])
def test_an_unknown_outcome_is_422_and_changes_nothing(fake_clock, login, cid, engine, bad):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("in_progress", owner, cid)
    before = state(engine)
    response = change(leader, task_id, "closed", outcome=bad)
    assert_rejected(response, 422)
    assert isinstance(response.json()["detail"], str)
    assert state(engine) == before
    assert closing_of(engine, task_id) == ("in_progress", None, None)


# --- El resultado solo se indica al cerrar -------------------------------------------------------


OTHER_DESTINATIONS = [
    ("scheduled", "in_progress", OMIT),
    ("in_progress", "testing", OMIT),
    ("testing", "in_progress", OMIT),
    ("closed", "in_progress", 2),
]


@pytest.mark.parametrize("outcome", ["delivered", "cancelled"])
@pytest.mark.parametrize(
    ("current", "target", "days"),
    OTHER_DESTINATIONS,
    ids=[f"{a}-to-{b}" for a, b, _ in OTHER_DESTINATIONS],
)
def test_an_outcome_with_any_other_destination_is_422_with_the_contract_message(
    fake_clock, login, cid, engine, current, target, days, outcome
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state(current, owner, cid)
    before = state(engine)
    audits_before = len(status_changes(engine))
    response = change(leader, task_id, target, days=days, outcome=outcome)
    assert_rejected(response, 422, MSG_OUTCOME_ONLY)
    assert state(engine) == before
    assert len(status_changes(engine)) == audits_before
    assert_closing_invariant(engine)


# --- Reabrir ------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["passed-test", "by-hand-delivered", "by-hand-cancelled"])
def test_reopening_clears_both_fields_everywhere(fake_clock, login, cid, engine, how):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    if how == "passed-test":
        task_id = make_in_state("closed", owner, cid)
        assert closing_of(engine, task_id)[1:] == (d("2026-11-13"), "delivered")
    else:
        task_id = make_in_state("in_progress", owner, cid)
        outcome = "delivered" if how == "by-hand-delivered" else "cancelled"
        change_ok(leader, task_id, "closed", outcome=outcome)
        assert closing_of(engine, task_id)[1:] == (d("2026-11-13"), outcome)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    reopened = change_ok(leader, task_id, "in_progress", days=2)
    assert_open_view(reopened)
    assert closing_of(engine, task_id) == ("in_progress", None, None)
    assert_open_view(listing_of(leader, task_id))
    assert task_id not in {t["id"] for t in leader.get("/tasks/closed").json()["items"]}, (
        "una tarea reabierta no debe seguir en la lista de cerradas"
    )
    assert_closing_invariant(engine)


def test_closing_again_after_reopening_replaces_the_old_values(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("closed", owner, cid)  # entregada el 2026-11-13
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    change_ok(leader, task_id, "in_progress", days=3)
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    done = change_ok(leader, task_id, "closed", outcome="cancelled")
    assert_view(done, "2026-11-18", "cancelled")
    assert closing_of(engine, task_id) == ("closed", d("2026-11-18"), "cancelled")
    # Y otra vez: reabrir, el desarrollador la aprueba y vuelve a quedar entregada.
    change_ok(leader, task_id, "in_progress", days=1)
    owner, _ = clients_at(fake_clock, login, "2026-11-19")
    send_ok(owner, task_id, "2026-11-19")
    approved = result_ok(owner, task_id, "passed")
    assert_view(approved, "2026-11-19", "delivered")
    assert closing_of(engine, task_id) == ("closed", d("2026-11-19"), "delivered")
    assert_closing_invariant(engine)


def test_taking_a_task_out_of_testing_does_not_close_it(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("testing", owner, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    back = change_ok(leader, task_id, "in_progress")
    assert_open_view(back)
    assert closing_of(engine, task_id) == ("in_progress", None, None)


# --- TaskOut trae los campos en todas las rutas --------------------------------------------------


def test_every_route_that_returns_a_task_carries_the_two_fields(
    fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    created = create_ok(owner, cid, start_date="2026-11-09", category=2)
    assert_open_view(created)
    scheduled = make_scheduled(owner, cid)
    assert_open_view(scheduled)
    patched = owner.patch(f"/tasks/{created['id']}", json={"title": "Otro título"})
    assert patched.status_code == 200, patched.text
    assert_open_view(patched.json())
    assert_open_view(pause_ok(owner, created["id"], "2026-11-12"))
    started = change_ok(leader, scheduled["id"], "in_progress")
    assert_open_view(started)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    assert_open_view(resume_ok(owner, created["id"], "2026-11-17"))
    assert_open_view(send_ok(owner, created["id"], "2026-11-17"))
    # Cerradas: una entregada con prueba y otra cancelada a mano.
    delivered = result_ok(owner, created["id"], "passed")
    assert_view(delivered, "2026-11-17", "delivered")
    cancelled = change_ok(leader, scheduled["id"], "closed", outcome="cancelled")
    assert_view(cancelled, "2026-11-17", "cancelled")

    listed = {t["id"]: t for t in leader.get("/tasks", params={"status": "closed"}).json()}
    assert_view(listed[created["id"]], "2026-11-17", "delivered")
    assert_view(listed[scheduled["id"]], "2026-11-17", "cancelled")
    for task in leader.get("/tasks").json():
        assert "closed_on" in task and "closed_outcome" in task, sorted(task)


def test_the_gantt_and_the_testing_board_carry_the_two_fields(fake_clock, login, cid, users):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    on_gantt = make_in_progress(owner, cid)
    in_testing = make_in_progress(owner, cid)
    send_ok(owner, in_testing["id"], "2026-11-13")
    tasks = row_of(gantt(leader), users[DEV_EMAIL])["tasks"]
    assert [t["id"] for t in tasks] == [on_gantt["id"]]
    for task in tasks:
        assert_open_view(task)
    board = leader.get("/testing").json()
    assert [item["task"]["id"] for item in board] == [in_testing["id"]]
    for item in board:
        assert_open_view(item["task"])
