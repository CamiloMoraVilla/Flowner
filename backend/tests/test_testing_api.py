"""Pruebas de la API de pruebas (H6): pasar a pruebas, registrar el resultado y el tablero.

Calendario (Colombia), calculado a mano. El reloj fijo cae en el lunes festivo 2026-11-16; casi
todas las pruebas lo mueven con `at`.

- Noviembre 2026: lun 9, mar 10, mié 11, jue 12, vie 13, (sáb 14, dom 15), lun 16 festivo,
  mar 17, mié 18, jue 19, vie 20, (sáb 21, dom 22), lun 23, mar 24, mié 25.
- Escenario base: categoría 2 (6 días) con inicio el lunes 9 creada el viernes 13: trabaja 9, 10,
  11, 12, 13 y 17, así que termina el martes 2026-11-17. Pasa a pruebas el 13.
"""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import cli
from app.models import AuditLog, Pause, Task, TestRun
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.test_gantt_api import gantt, row_of, select_statements, titles
from tests.test_tasks_pauses_api import (
    assert_invariants as assert_pause_invariants,
)
from tests.test_tasks_pauses_api import (
    at,
    audit_entries,
    conflict_text,
    create_ok,
    pause_ok,
    pause_rows,
    resume_ok,
    set_status,
)

MSG_NOT_FOUND = "Tarea no encontrada."
MSG_SEND_OWNER = "Solo el responsable puede pasar la tarea a pruebas."
MSG_RESULT_OWNER = "Solo el responsable puede registrar el resultado de la prueba."
MSG_SEND_STATE = "Solo se puede pasar a pruebas una tarea En desarrollo."
MSG_NOT_TESTING = "La tarea no está en pruebas."
MSG_SEND_FUTURE = "La fecha de ingreso a pruebas no puede ser futura."
MSG_SEND_BEFORE_START = "La fecha de ingreso a pruebas no puede ser anterior al inicio de la tarea."
MSG_SEND_BEFORE_RESUME = "La fecha de ingreso a pruebas no puede ser anterior a la última retoma."
MSG_RESULT_FUTURE = "La fecha del resultado no puede ser futura."
MSG_RESULT_BEFORE_ENTRY = "La fecha del resultado no puede ser anterior al ingreso a pruebas."
MSG_DAYS_REQUIRED = "Los días de corrección son obligatorios cuando la prueba falla."
MSG_DAYS_ONLY_FAILED = "Los días de corrección solo se indican cuando la prueba falla."
RANGE_MESSAGE = "La fecha debe estar entre 2000-01-01 y 2100-12-31."


# --- Ayudantes ---------------------------------------------------------------------------------


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def send(api, task_id, **body):
    return api.post(f"/tasks/{task_id}/send-to-testing", json=body)


def send_ok(api, task_id, day=None):
    response = send(api, task_id) if day is None else send(api, task_id, date=day)
    assert response.status_code == 200, response.text
    return response.json()


def result(api, task_id, outcome, **body):
    return api.post(f"/tasks/{task_id}/test-result", json={"result": outcome, **body})


def result_ok(api, task_id, outcome, **body):
    response = result(api, task_id, outcome, **body)
    assert response.status_code == 200, response.text
    return response.json()


def fail_ok(api, task_id, days, day=None):
    body = {"correction_days": days}
    if day is not None:
        body["date"] = day
    return result_ok(api, task_id, "failed", **body)


def list_tasks(api, **params):
    response = api.get("/tasks", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def runs_of(engine, task_id):
    with Session(engine) as db:
        rows = db.scalars(select(TestRun).where(TestRun.task_id == task_id).order_by(TestRun.id))
        return [
            {
                "entered_on": r.entered_on,
                "resolved_on": r.resolved_on,
                "result": r.result,
                "correction_days": r.correction_days,
                "previous_cycle": r.previous_cycle,
                "registered_by_id": r.registered_by_id,
                "registered_at": r.registered_at,
            }
            for r in rows
        ]


def snapshot(engine):
    """Todo lo que una operación rechazada no debe tocar: tareas, pausas, pruebas y auditoría."""
    with Session(engine) as db:
        tasks = [
            (
                t.id,
                t.status,
                t.assignee_id,
                t.type,
                t.category,
                t.fix_days,
                t.start_date,
                t.end_date,
            )
            for t in db.scalars(select(Task).order_by(Task.id))
        ]
        pauses = [
            (p.id, p.task_id, p.paused_on, p.resumed_on)
            for p in db.scalars(select(Pause).order_by(Pause.id))
        ]
        runs = [
            (r.id, r.task_id, r.entered_on, r.result, r.resolved_on, r.correction_days)
            for r in db.scalars(select(TestRun).order_by(TestRun.id))
        ]
        audits = len(db.scalars(select(AuditLog.id)).all())
    return tasks, pauses, runs, audits


def assert_invariants(engine):
    """Invariantes 1 a 3 del contrato sobre todas las tareas y pruebas de la base."""
    with Session(engine) as db:
        for task in db.scalars(select(Task)):
            runs = db.scalars(select(TestRun).where(TestRun.task_id == task.id)).all()
            opened = [r for r in runs if r.result is None]
            assert len(opened) <= 1
            assert (len(opened) == 1) == (task.status == "testing"), (task.id, task.status)
            if task.status == "closed":
                assert not opened
            for run in runs:
                if run.result is not None:
                    assert run.resolved_on >= run.entered_on
                if run.result == "failed":
                    assert run.correction_days and run.previous_cycle is not None
                if run.result == "passed":
                    assert run.correction_days is None and run.previous_cycle is None
            if any(r.result == "failed" for r in runs):
                assert task.type == "fix" and task.category is None, task.id
    assert_pause_invariants(engine)


def _testing_task(fake_clock, login, cid, today="2026-11-13", sent="2026-11-13", **overrides):
    """Escenario base: devuelve el cliente HTTP del responsable y la tarea ya En pruebas."""
    api = at(fake_clock, login, today)
    task = create_ok(api, cid, **{"start_date": "2026-11-09", "category": 2, **overrides})
    assert task["status"] == "in_progress", task
    send_ok(api, task["id"], sent)
    return api, task["id"]


def failed_cycle(fake_clock, login, cid, engine):
    """Una tarea con pausa que falló el 17: queda como Fix de 5 días con una prueba fallida."""
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    pause_ok(api, task["id"], "2026-11-10")
    resume_ok(api, task["id"], "2026-11-11")
    send_ok(api, task["id"], "2026-11-13")
    api = at(fake_clock, login, "2026-11-17")
    return api, fail_ok(api, task["id"], 5)


# --- Pasar a pruebas ---------------------------------------------------------------------------


def test_sending_to_testing_changes_the_state_and_keeps_the_end(
    fake_clock, login, cid, engine, users
):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    assert task["end_date"] == "2026-11-17"
    sent = send_ok(api, task["id"])  # sin fecha: hoy
    assert sent["status"] == "testing"
    assert sent["end_date"] == "2026-11-17"
    assert [
        {k: v for k, v in t.items() if k not in ("id", "previous_cycle")} for t in sent["tests"]
    ] == [
        {
            "entered_on": "2026-11-13",
            "resolved_on": None,
            "result": None,
            "correction_days": None,
            "business_days": 0,
        }
    ]
    assert audit_entries(engine, "task.sent_to_testing") == [
        {
            "user_id": users[DEV_EMAIL],
            "entity_type": "task",
            "entity_id": task["id"],
            "detail": {"date": "2026-11-13"},
        }
    ]
    runs = runs_of(engine, task["id"])
    assert (
        len(runs) == 1 and runs[0]["result"] is None and runs[0]["entered_on"] == date(2026, 11, 13)
    )
    assert_invariants(engine)


@pytest.mark.parametrize("body", ["no-body", "empty-object", "null-date"])
def test_without_a_date_the_entry_is_today(fake_clock, login, cid, body):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    url = f"/tasks/{task['id']}/send-to-testing"
    response = {
        "no-body": lambda: api.post(url),
        "empty-object": lambda: api.post(url, json={}),
        "null-date": lambda: api.post(url, json={"date": None}),
    }[body]()
    assert response.status_code == 200, response.text
    assert response.json()["tests"][0]["entered_on"] == "2026-11-13"


def test_a_task_in_testing_leaves_the_gantt(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, title="Sale del Gantt", start_date="2026-11-09", category=2)
    assert "Sale del Gantt" in titles(gantt(api))
    send_ok(api, task["id"])
    assert "Sale del Gantt" not in titles(gantt(api))


def test_a_task_in_testing_frees_its_slot(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    ids = [create_ok(api, cid, start_date="2026-11-09", category=4)["id"] for _ in range(3)]
    fourth = {
        "title": "Cuarta",
        "client_id": cid,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    assert api.post("/tasks", json=fourth).status_code == 409
    sent = send_ok(api, ids[0])
    assert sent["end_date"] == "2026-11-25"  # 9 a 13, 17 a 20 y 23 a 25 de noviembre
    assert api.post("/tasks", json=fourth).status_code == 201


@pytest.mark.parametrize(
    ("day", "message"),
    [
        ("2026-11-14", MSG_SEND_FUTURE),  # mañana
        ("2026-11-06", MSG_SEND_BEFORE_START),  # antes del inicio (9)
    ],
)
def test_send_date_rules_that_are_rejected(fake_clock, login, cid, engine, day, message):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    before = snapshot(engine)
    response = send(api, task["id"], date=day)
    assert (response.status_code, response.json()["detail"]) == (422, message)
    assert snapshot(engine) == before


def test_a_past_entry_and_an_entry_on_the_start_day_are_valid(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    past = create_ok(api, cid, start_date="2026-11-09", category=2)
    assert send_ok(api, past["id"], "2026-11-12")["tests"][0]["entered_on"] == "2026-11-12"
    same_day = create_ok(api, cid, start_date="2026-11-09", category=2)
    assert send_ok(api, same_day["id"], "2026-11-09")["tests"][0]["entered_on"] == "2026-11-09"


def test_the_entry_cannot_be_before_the_last_resume_but_may_equal_it(
    fake_clock, login, cid, engine
):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    pause_ok(api, task["id"], "2026-11-10")
    resume_ok(api, task["id"], "2026-11-11")
    before = snapshot(engine)
    response = send(api, task["id"], date="2026-11-10")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_SEND_BEFORE_RESUME)
    assert snapshot(engine) == before
    assert send_ok(api, task["id"], "2026-11-11")["status"] == "testing"


@pytest.mark.parametrize("bad", ["2026-11-12T00:00:00", 946684800, "pronto", "2026-02-30"])
def test_malformed_dates_are_422(fake_clock, login, cid, bad):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    assert send(api, task["id"], date=bad).status_code == 422


@pytest.mark.parametrize("bad", ["1999-12-31", "2101-01-01", "9999-12-31"])
def test_out_of_range_dates_have_the_range_message(fake_clock, login, cid, bad):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    response = send(api, task["id"], date=bad)
    assert (response.status_code, response.json()["detail"]) == (422, RANGE_MESSAGE)


def test_unknown_fields_are_rejected(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    assert send(api, task["id"], motivo="listo").status_code == 422


@pytest.mark.parametrize("status", ["scheduled", "paused", "testing", "closed"])
def test_only_an_in_progress_task_can_be_sent(fake_clock, login, cid, engine, status):
    api = at(fake_clock, login, "2026-11-13")
    start = "2026-11-17" if status == "scheduled" else "2026-11-09"
    task = create_ok(api, cid, start_date=start, category=2)
    if status == "paused":
        pause_ok(api, task["id"], "2026-11-10")
    elif status == "testing":
        send_ok(api, task["id"])
    elif status == "closed":
        set_status(engine, task["id"], "closed")
    before = snapshot(engine)
    response = send(api, task["id"])
    assert (response.status_code, response.json()["detail"]) == (409, MSG_SEND_STATE)
    assert snapshot(engine) == before


def test_only_the_assignee_can_send_to_testing(fake_clock, login, cid, engine, users):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    others = (login(ADMIN_EMAIL), login(DEV2_EMAIL))  # ni el líder ni otro desarrollador
    before = snapshot(engine)
    for other in others:
        response = send(other, task["id"])
        assert (response.status_code, response.json()["detail"]) == (403, MSG_SEND_OWNER)
    assert snapshot(engine) == before
    # Si el líder es el responsable, sí puede.
    leader = login(ADMIN_EMAIL)
    own = create_ok(leader, cid, start_date="2026-11-09", category=2)
    assert send_ok(leader, own["id"])["status"] == "testing"


def test_send_to_testing_missing_task_bad_id_session_and_csrf(fake_clock, login, cid, anonymous):
    api = at(fake_clock, login, "2026-11-13")
    missing = send(api, 9999)
    assert (missing.status_code, missing.json()) == (404, {"detail": MSG_NOT_FOUND})
    for task_id in (0, -1, 2_147_483_648, 99_999_999_999_999_999_999):
        assert send(api, task_id).status_code == 422, task_id
    assert anonymous.post("/tasks/1/send-to-testing", json={}).status_code == 401
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    del api.headers["X-CSRF-Token"]
    assert send(api, task["id"]).status_code == 403


# --- Resultado aprobado ------------------------------------------------------------------------


def test_a_passed_test_closes_the_task(fake_clock, login, cid, engine, users):
    api, task_id = _testing_task(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-17")
    closed = result_ok(api, task_id, "passed")  # el 17: un día hábil después del ingreso
    assert closed["status"] == "closed"
    assert closed["end_date"] == "2026-11-17"
    assert [
        {k: v for k, v in t.items() if k not in ("id", "previous_cycle")} for t in closed["tests"]
    ] == [
        {
            "entered_on": "2026-11-13",
            "resolved_on": "2026-11-17",
            "result": "passed",
            "correction_days": None,
            "business_days": 1,
        }
    ]
    run = runs_of(engine, task_id)[0]
    assert (run["result"], run["resolved_on"]) == ("passed", date(2026, 11, 17))
    assert run["registered_by_id"] == users[DEV_EMAIL]
    assert run["registered_at"] == datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
    assert (run["correction_days"], run["previous_cycle"]) == (None, None)
    assert audit_entries(engine, "task.test_passed") == [
        {
            "user_id": users[DEV_EMAIL],
            "entity_type": "task",
            "entity_id": task_id,
            "detail": {
                "date": "2026-11-17",
                "business_days": 1,
                "outcome": "delivered",
                "closed_on": "2026-11-17",
            },
        }
    ]
    assert_invariants(engine)


def test_a_past_result_date_and_one_equal_to_the_entry_are_valid(fake_clock, login, cid, engine):
    api, first = _testing_task(fake_clock, login, cid)
    second = create_ok(api, cid, start_date="2026-11-09", category=2)["id"]
    send_ok(api, second, "2026-11-13")
    api = at(fake_clock, login, "2026-11-17")
    # El 16 es festivo: de 13 a 16 no pasa ningún día hábil.
    done = result_ok(api, first, "passed", date="2026-11-16")
    assert done["tests"][0]["business_days"] == 0
    assert audit_entries(engine, "task.test_passed")[0]["detail"] == {
        "date": "2026-11-16",
        "business_days": 0,
        "outcome": "delivered",
        "closed_on": "2026-11-16",
    }
    same_day = result_ok(api, second, "passed", date="2026-11-13")
    assert same_day["tests"][0]["business_days"] == 0
    assert_invariants(engine)


def test_a_result_date_before_the_entry_or_in_the_future_is_422(fake_clock, login, cid, engine):
    api, task_id = _testing_task(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-17")
    before = snapshot(engine)
    early = result(api, task_id, "passed", date="2026-11-12")
    assert (early.status_code, early.json()["detail"]) == (422, MSG_RESULT_BEFORE_ENTRY)
    future = result(api, task_id, "passed", date="2026-11-18")
    assert (future.status_code, future.json()["detail"]) == (422, MSG_RESULT_FUTURE)
    assert snapshot(engine) == before


def test_correction_days_with_a_passed_result_are_422(fake_clock, login, cid, engine):
    api, task_id = _testing_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = result(api, task_id, "passed", correction_days=3)
    assert (response.status_code, response.json()["detail"]) == (422, MSG_DAYS_ONLY_FAILED)
    assert snapshot(engine) == before
    assert result_ok(api, task_id, "passed", correction_days=None)["status"] == "closed"


@pytest.mark.parametrize(
    "body", [{}, {"result": "otro"}, {"result": None}, {"resultado": "passed"}]
)
def test_the_result_is_required_and_must_be_known(fake_clock, login, cid, engine, body):
    api, task_id = _testing_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = api.post(f"/tasks/{task_id}/test-result", json=body)
    assert response.status_code == 422
    assert snapshot(engine) == before


# --- Resultado fallida -------------------------------------------------------------------------


def test_a_failed_test_returns_the_task_as_a_fix_with_its_previous_cycle(
    fake_clock, login, cid, engine, users
):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    pause_ok(api, task["id"], "2026-11-10")
    resumed = resume_ok(api, task["id"], "2026-11-11")
    assert resumed["end_date"] == "2026-11-18"  # trabaja 9, 11, 12, 13, 17 y 18
    send_ok(api, task["id"], "2026-11-13")

    api = at(fake_clock, login, "2026-11-17")
    failed = fail_ok(api, task["id"], 3)
    # Hoy (martes 17) es hábil: la corrección empieza hoy y trabaja 17, 18 y 19.
    assert failed["type"] == "fix"
    assert failed["category"] is None
    assert (failed["fix_days"], failed["development_days"]) == (3, 3)
    assert (failed["start_date"], failed["end_date"]) == ("2026-11-17", "2026-11-19")
    assert failed["status"] == "in_progress"
    assert failed["pauses"] == [] and failed["paused_business_days"] == 0
    assert failed["is_overdue"] is False
    assert [
        {k: v for k, v in t.items() if k not in ("id", "previous_cycle")} for t in failed["tests"]
    ] == [
        {
            "entered_on": "2026-11-13",
            "resolved_on": "2026-11-17",
            "result": "failed",
            "correction_days": 3,
            "business_days": 1,
        }
    ]

    cycle = {
        "type": "bot",
        "category": 2,
        "fix_days": None,
        "start_date": "2026-11-09",
        "end_date": "2026-11-18",
        "paused_business_days": 1,
        "pauses": [{"paused_on": "2026-11-10", "resumed_on": "2026-11-11"}],
    }
    run = runs_of(engine, task["id"])[0]
    assert (run["result"], run["correction_days"]) == ("failed", 3)
    assert run["resolved_on"] == date(2026, 11, 17)
    assert run["registered_by_id"] == users[DEV_EMAIL]
    assert run["registered_at"] == datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
    assert run["previous_cycle"] == cycle
    assert pause_rows(engine, task["id"]) == []
    assert audit_entries(engine, "task.test_failed") == [
        {
            "user_id": users[DEV_EMAIL],
            "entity_type": "task",
            "entity_id": task["id"],
            "detail": {
                "date": "2026-11-17",
                "correction_days": 3,
                "start_date": "2026-11-17",
                "end_date": "2026-11-19",
                "previous_cycle": cycle,
            },
        }
    ]
    assert_invariants(engine)

    # El Gantt la vuelve a mostrar como Fix en la fila del responsable.
    row = row_of(gantt(api), users[DEV_EMAIL])
    shown = [t for t in row["tasks"] if t["id"] == task["id"]]
    assert len(shown) == 1
    assert shown[0]["type"] == "fix" and shown[0]["status"] == "in_progress"
    assert shown[0]["segments"] == [{"kind": "work", "from": "2026-11-17", "to": "2026-11-19"}]


def test_a_failure_registered_on_a_weekend_starts_the_next_business_day(fake_clock, login, cid):
    api, task_id = _testing_task(fake_clock, login, cid, category=1)
    api = at(fake_clock, login, "2026-11-21")  # sábado
    failed = fail_ok(api, task_id, 2)
    # Empieza el lunes 23: trabaja 23 y 24; el lunes está en el futuro, así que queda Programada.
    assert (failed["start_date"], failed["end_date"]) == ("2026-11-23", "2026-11-24")
    assert failed["status"] == "scheduled"


def test_a_failure_registered_on_a_holiday_starts_the_next_business_day(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-16")  # lunes festivo
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    send_ok(api, task["id"], "2026-11-13")
    failed = fail_ok(api, task["id"], 3)
    assert (failed["start_date"], failed["end_date"]) == ("2026-11-17", "2026-11-19")
    assert failed["status"] == "scheduled"


def test_a_failure_with_a_past_date_may_start_in_the_past(fake_clock, login, cid):
    api, task_id = _testing_task(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-17")
    failed = fail_ok(api, task_id, 2, day="2026-11-13")  # viernes hábil: trabaja 13 y 17
    assert (failed["start_date"], failed["end_date"]) == ("2026-11-13", "2026-11-17")
    assert failed["status"] == "in_progress"
    assert failed["is_overdue"] is False


@pytest.mark.parametrize("missing", ["absent", "null"])
def test_a_failed_test_needs_the_correction_days(fake_clock, login, cid, engine, missing):
    api, task_id = _testing_task(fake_clock, login, cid)
    before = snapshot(engine)
    body = {} if missing == "absent" else {"correction_days": None}
    response = result(api, task_id, "failed", **body)
    assert (response.status_code, response.json()["detail"]) == (422, MSG_DAYS_REQUIRED)
    assert snapshot(engine) == before


@pytest.mark.parametrize("days", [0, -1, 3651, "a", 2.5, True])
def test_invalid_correction_days_are_422(fake_clock, login, cid, engine, days):
    api, task_id = _testing_task(fake_clock, login, cid)
    before = snapshot(engine)
    assert result(api, task_id, "failed", correction_days=days).status_code == 422
    assert snapshot(engine) == before


@pytest.mark.parametrize("days", [1, 3650])
def test_the_limits_of_the_correction_days_are_valid(fake_clock, login, cid, days):
    api, task_id = _testing_task(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-17")
    failed = fail_ok(api, task_id, days)
    assert (failed["fix_days"], failed["type"]) == (days, "fix")


@pytest.mark.parametrize("status", ["paused", "testing", "closed"])
def test_failing_with_a_full_assignee_is_a_conflict_and_changes_nothing(
    fake_clock, login, cid, engine, status
):
    api = at(fake_clock, login, "2026-11-13")
    waiting = create_ok(api, cid, start_date="2026-11-09", category=1)
    send_ok(api, waiting["id"])
    others = [create_ok(api, cid, start_date="2026-11-09", category=4)["id"] for _ in range(3)]
    before = snapshot(engine)
    response = result(api, waiting["id"], "failed", correction_days=3)  # 13, 17 y 18
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-11-13"
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "viernes 13 de noviembre de 2026"
    )
    assert snapshot(engine) == before
    assert audit_entries(engine, "task.test_failed") == []
    assert [r["result"] for r in runs_of(engine, waiting["id"])] == [None]
    assert_invariants(engine)

    # Cabe cuando una de las tres deja de estar activa.
    if status == "paused":
        pause_ok(api, others[0], "2026-11-12")
    elif status == "testing":
        send_ok(api, others[0])
    else:
        set_status(engine, others[0], "closed")
    failed = fail_ok(api, waiting["id"], 3)
    assert (failed["start_date"], failed["end_date"]) == ("2026-11-13", "2026-11-18")
    assert failed["status"] == "in_progress"
    assert_invariants(engine)


def test_a_failure_that_conflicts_keeps_the_pauses_intact(fake_clock, login, cid, engine):
    api = at(fake_clock, login, "2026-11-13")
    waiting = create_ok(api, cid, start_date="2026-11-09", category=2)
    pause_ok(api, waiting["id"], "2026-11-10")
    resume_ok(api, waiting["id"], "2026-11-11")
    send_ok(api, waiting["id"])
    for _ in range(3):
        create_ok(api, cid, start_date="2026-11-09", category=4)
    before = snapshot(engine)
    assert result(api, waiting["id"], "failed", correction_days=3).status_code == 409
    assert snapshot(engine) == before
    assert pause_rows(engine, waiting["id"]) == [(date(2026, 11, 10), date(2026, 11, 11))]


# --- Ciclo repetido ----------------------------------------------------------------------------


def test_a_repeated_cycle_keeps_both_passes_in_order_without_the_old_pauses(
    fake_clock, login, cid, engine
):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=1)
    pause_ok(api, task["id"], "2026-11-10")
    resume_ok(api, task["id"], "2026-11-11")
    send_ok(api, task["id"], "2026-11-13")

    api = at(fake_clock, login, "2026-11-17")
    failed = fail_ok(api, task["id"], 2)  # corrección: 17 y 18
    assert (failed["start_date"], failed["end_date"]) == ("2026-11-17", "2026-11-18")

    api = at(fake_clock, login, "2026-11-18")
    again = send_ok(api, task["id"])  # de nuevo a pruebas el miércoles 18
    assert again["status"] == "testing" and again["pauses"] == []

    api = at(fake_clock, login, "2026-11-19")
    closed = result_ok(api, task["id"], "passed")
    assert closed["status"] == "closed" and closed["type"] == "fix"
    history = [
        {k: v for k, v in t.items() if k not in ("id", "previous_cycle")} for t in closed["tests"]
    ]
    assert history == [
        {
            "entered_on": "2026-11-13",
            "resolved_on": "2026-11-17",
            "result": "failed",
            "correction_days": 2,
            "business_days": 1,
        },
        {
            "entered_on": "2026-11-18",
            "resolved_on": "2026-11-19",
            "result": "passed",
            "correction_days": None,
            "business_days": 1,
        },
    ]
    assert closed["pauses"] == [] and closed["paused_business_days"] == 0
    runs = runs_of(engine, task["id"])
    assert [r["result"] for r in runs] == ["failed", "passed"]
    assert runs[0]["previous_cycle"]["pauses"] == [
        {"paused_on": "2026-11-10", "resumed_on": "2026-11-11"}
    ]
    assert runs[1]["previous_cycle"] is None
    assert pause_rows(engine, task["id"]) == []
    assert_invariants(engine)


def test_failing_the_second_cycle_records_the_fix_as_the_previous_cycle(
    fake_clock, login, cid, engine
):
    api, failed = failed_cycle(fake_clock, login, cid, engine)
    assert failed["fix_days"] == 5 and failed["end_date"] == "2026-11-23"
    send_ok(api, failed["id"])  # hoy, martes 17
    api = at(fake_clock, login, "2026-11-18")
    second = fail_ok(api, failed["id"], 2)  # corrección: 18 y 19
    assert (second["start_date"], second["end_date"]) == ("2026-11-18", "2026-11-19")
    runs = runs_of(engine, failed["id"])
    assert [r["result"] for r in runs] == ["failed", "failed"]
    assert runs[1]["previous_cycle"] == {
        "type": "fix",
        "category": None,
        "fix_days": 5,
        "start_date": "2026-11-17",
        "end_date": "2026-11-23",
        "paused_business_days": 0,
        "pauses": [],
    }
    assert_invariants(engine)


# --- Resultado: estados y permisos -------------------------------------------------------------


@pytest.mark.parametrize("status", ["in_progress", "scheduled", "closed", "paused"])
def test_a_result_on_a_task_that_is_not_in_testing_is_409(fake_clock, login, cid, engine, status):
    api = at(fake_clock, login, "2026-11-13")
    start = "2026-11-17" if status == "scheduled" else "2026-11-09"
    task = create_ok(api, cid, start_date=start, category=2)
    if status == "paused":
        pause_ok(api, task["id"], "2026-11-10")
    elif status == "closed":
        set_status(engine, task["id"], "closed")
    before = snapshot(engine)
    for outcome, extra in (("passed", {}), ("failed", {"correction_days": 2})):
        response = result(api, task["id"], outcome, **extra)
        assert (response.status_code, response.json()["detail"]) == (409, MSG_NOT_TESTING)
    assert snapshot(engine) == before


def test_a_result_on_a_task_in_testing_without_an_open_test_is_409(fake_clock, login, cid, engine):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    set_status(engine, task["id"], "testing")  # estado inconsistente que la API no produce
    before = snapshot(engine)
    response = result(api, task["id"], "passed")
    assert (response.status_code, response.json()["detail"]) == (409, MSG_NOT_TESTING)
    assert snapshot(engine) == before


def test_only_the_assignee_registers_the_result(fake_clock, login, cid, engine):
    api, task_id = _testing_task(fake_clock, login, cid)
    others = (login(ADMIN_EMAIL), login(DEV2_EMAIL))
    before = snapshot(engine)
    for other in others:
        for outcome, extra in (("passed", {}), ("failed", {"correction_days": 2})):
            response = result(other, task_id, outcome, **extra)
            assert (response.status_code, response.json()["detail"]) == (403, MSG_RESULT_OWNER)
    assert snapshot(engine) == before
    leader = login(ADMIN_EMAIL)
    own = create_ok(leader, cid, start_date="2026-11-09", category=2)
    send_ok(leader, own["id"])
    assert result_ok(leader, own["id"], "passed")["status"] == "closed"


def test_test_result_missing_task_bad_id_session_and_csrf(fake_clock, login, cid, anonymous):
    api, task_id = _testing_task(fake_clock, login, cid)
    missing = result(api, 9999, "passed")
    assert (missing.status_code, missing.json()) == (404, {"detail": MSG_NOT_FOUND})
    for bad_id in (0, -1, 2_147_483_648, 99_999_999_999_999_999_999):
        assert result(api, bad_id, "passed").status_code == 422, bad_id
    assert anonymous.post("/tasks/1/test-result", json={"result": "passed"}).status_code == 401
    del api.headers["X-CSRF-Token"]
    assert result(api, task_id, "passed").status_code == 403


def test_rejected_operations_change_nothing_and_leave_no_audit(fake_clock, login, cid, engine):
    api, waiting = _testing_task(fake_clock, login, cid)
    running = create_ok(api, cid, start_date="2026-11-09", category=2)["id"]
    other = login(DEV2_EMAIL)
    before = snapshot(engine)
    rejected = [
        (send, api, running, {"date": "2026-11-14"}, 422),  # futura
        (send, api, running, {"date": "2026-11-06"}, 422),  # antes del inicio
        (send, api, waiting, {}, 409),  # ya está en pruebas
        (send, other, running, {}, 403),
        (send, api, 9999, {}, 404),
        (lambda a, i, **b: result(a, i, "passed", **b), api, running, {}, 409),
        (lambda a, i, **b: result(a, i, "failed", **b), api, waiting, {}, 422),
        (lambda a, i, **b: result(a, i, "passed", **b), api, waiting, {"correction_days": 2}, 422),
        (lambda a, i, **b: result(a, i, "passed", **b), api, waiting, {"date": "2026-11-14"}, 422),
        (lambda a, i, **b: result(a, i, "passed", **b), api, waiting, {"date": "2026-11-12"}, 422),
        (lambda a, i, **b: result(a, i, "passed", **b), other, waiting, {}, 403),
        (lambda a, i, **b: result(a, i, "passed", **b), api, 9999, {}, 404),
    ]
    for operation, client, task_id, body, expected in rejected:
        response = operation(client, task_id, **body)
        assert response.status_code == expected, (task_id, body, response.text)
    assert snapshot(engine) == before
    assert audit_entries(engine, "task.test_passed") == []
    assert audit_entries(engine, "task.test_failed") == []
    assert len(audit_entries(engine, "task.sent_to_testing")) == 1  # la de la preparación


# --- GET /testing ------------------------------------------------------------------------------


def test_the_testing_board_is_empty_without_tasks_in_testing(admin, dev):
    assert admin.get("/testing").json() == []
    assert dev.get("/testing").json() == []


def test_the_testing_board_requires_a_session(anonymous):
    assert anonymous.get("/testing").status_code == 401


def board_scenario(fake_clock, login, cid):
    """Tres tareas en pruebas (b desde el 10; a y c desde el 12) y otras que no lo están."""
    api = at(fake_clock, login, "2026-11-13")
    ids = {
        name: create_ok(api, cid, title=name, start_date="2026-11-09", category=4)["id"]
        for name in ("a", "b", "c")
    }
    send_ok(api, ids["a"], "2026-11-12")
    send_ok(api, ids["b"], "2026-11-10")
    send_ok(api, ids["c"], "2026-11-12")
    create_ok(api, cid, title="en curso", start_date="2026-11-09", category=2)
    create_ok(api, cid, title="programada", start_date="2026-12-01", category=2)
    return ids


@pytest.mark.parametrize(
    ("today", "oldest", "newer"),
    [
        ("2026-11-13", 3, 1),  # 11, 12 y 13 / solo el 13
        ("2026-11-14", 3, 1),  # sábado: no suma
        ("2026-11-16", 3, 1),  # lunes festivo: no suma
        ("2026-11-17", 4, 2),  # martes
        ("2026-11-18", 5, 3),
    ],
)
def test_the_board_orders_by_waiting_time_with_ties_by_id(
    fake_clock, login, cid, today, oldest, newer
):
    ids = board_scenario(fake_clock, login, cid)
    for email in (DEV_EMAIL, ADMIN_EMAIL, DEV2_EMAIL):  # cualquier rol autenticado
        board = at(fake_clock, login, today, email).get("/testing")
        assert board.status_code == 200
        items = board.json()
        assert [i["task"]["id"] for i in items] == [ids["b"], ids["a"], ids["c"]]
        assert [i["business_days_in_testing"] for i in items] == [oldest, newer, newer]
        assert [i["entered_on"] for i in items] == ["2026-11-10", "2026-11-12", "2026-11-12"]


def test_the_board_items_have_the_task_and_exclude_other_states(fake_clock, login, cid, engine):
    ids = board_scenario(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-13")
    item = api.get("/testing").json()[0]
    assert set(item) == {"task", "entered_on", "business_days_in_testing"}
    assert item["task"]["status"] == "testing"
    assert item["task"]["title"] == "b"
    assert item["task"]["client"] == {"id": cid, "name": "Cliente 1"}
    assert item["task"]["assignee"]["name"] == "Desarrollador 1"
    assert item["task"]["tests"][0]["entered_on"] == "2026-11-10"
    assert {i["task"]["title"] for i in api.get("/testing").json()} == {"a", "b", "c"}
    # Al registrar el resultado sale del tablero.
    result_ok(api, ids["b"], "passed")
    assert {i["task"]["title"] for i in api.get("/testing").json()} == {"a", "c"}
    # También las que se cierran por otro camino.
    set_status(engine, ids["a"], "closed")
    assert [i["task"]["title"] for i in api.get("/testing").json()] == ["c"]


def test_entering_today_shows_zero_days(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    send_ok(api, task["id"])
    assert api.get("/testing").json()[0]["business_days_in_testing"] == 0


# --- TaskOut.tests en todas las rutas ----------------------------------------------------------


def test_every_task_view_has_a_tests_list_empty_without_tests(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    created = create_ok(api, cid, start_date="2026-11-09", category=2)
    assert created["tests"] == []
    assert api.patch(f"/tasks/{created['id']}", json={"title": "Otro"}).json()["tests"] == []
    assert list_tasks(api)[0]["tests"] == []
    assert pause_ok(api, created["id"], "2026-11-10")["tests"] == []
    assert resume_ok(api, created["id"], "2026-11-11")["tests"] == []
    assert row_of(gantt(api), 2)["tasks"][0]["tests"] == []


def test_tests_appear_in_every_route_that_returns_the_task(fake_clock, login, cid, engine):
    api, failed = failed_cycle(fake_clock, login, cid, engine)
    expected = [
        {
            "entered_on": "2026-11-13",
            "resolved_on": "2026-11-17",
            "result": "failed",
            "correction_days": 5,
            "business_days": 1,
        }
    ]

    def stripped(task):
        return [
            {k: v for k, v in t.items() if k not in ("id", "previous_cycle")} for t in task["tests"]
        ]

    assert stripped(failed) == expected
    assert stripped(list_tasks(api)[0]) == expected
    patched = api.patch(f"/tasks/{failed['id']}", json={"title": "Corrección"})
    assert stripped(patched.json()) == expected
    api = at(fake_clock, login, "2026-11-19")
    assert stripped(pause_ok(api, failed["id"], "2026-11-18")) == expected
    assert stripped(resume_ok(api, failed["id"], "2026-11-19")) == expected
    in_gantt = [t for t in row_of(gantt(api), 2)["tasks"] if t["id"] == failed["id"]][0]
    assert stripped(in_gantt) == expected


def test_open_tests_grow_with_the_clock_and_closed_ones_stay_fixed(fake_clock, login, cid):
    api, task_id = _testing_task(fake_clock, login, cid)
    seen = {}
    for day in ("2026-11-13", "2026-11-14", "2026-11-17", "2026-11-18"):
        api = at(fake_clock, login, day)
        test = list_tasks(api)[0]["tests"][0]
        assert test["resolved_on"] is None and test["result"] is None
        seen[day] = test["business_days"]
    assert seen == {"2026-11-13": 0, "2026-11-14": 0, "2026-11-17": 1, "2026-11-18": 2}
    api = at(fake_clock, login, "2026-11-17")
    result_ok(api, task_id, "passed")
    for day in ("2026-11-17", "2026-11-20", "2026-11-25"):
        api = at(fake_clock, login, day)
        test = list_tasks(api, status="closed")[0]["tests"][0]
        assert (test["resolved_on"], test["business_days"]) == ("2026-11-17", 1)


def test_tests_are_ordered_by_entry_date(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=1)
    send_ok(api, task["id"], "2026-11-12")
    api = at(fake_clock, login, "2026-11-17")
    fail_ok(api, task["id"], 2)
    api = at(fake_clock, login, "2026-11-18")
    send_ok(api, task["id"])
    tests = list_tasks(api)[0]["tests"]
    assert [t["entered_on"] for t in tests] == ["2026-11-12", "2026-11-18"]
    assert [t["id"] for t in tests] == sorted(t["id"] for t in tests)


# --- Sin N+1 -----------------------------------------------------------------------------------


def test_the_test_queries_do_not_grow_with_the_number_of_tasks(admin, cid, engine, users):
    dev1 = users[DEV_EMAIL]
    counts = {"tasks": [], "testing": [], "gantt": []}
    for total in (2, 8):
        with Session(engine) as db:
            db.query(TestRun).delete()
            db.query(Pause).delete()
            db.query(Task).delete()
            db.commit()
        for number in range(total):
            with Session(engine) as db:
                done = Task(
                    title=f"Con prueba fallida {number}",
                    client_id=cid,
                    assignee_id=dev1,
                    created_by_id=dev1,
                    type="fix",
                    fix_days=3,
                    category=None,
                    status="in_progress",
                    start_date=date(2026, 11, 17),
                    end_date=date(2026, 11, 19),
                )
                waiting = Task(
                    title=f"En pruebas {number}",
                    client_id=cid,
                    assignee_id=dev1,
                    created_by_id=dev1,
                    type="bot",
                    category=1,
                    status="testing",
                    start_date=date(2026, 11, 9),
                    end_date=date(2026, 11, 11),
                )
                db.add_all([done, waiting])
                db.flush()
                db.add(
                    TestRun(
                        task_id=done.id,
                        entered_on=date(2026, 11, 10),
                        result="failed",
                        resolved_on=date(2026, 11, 12),
                        correction_days=3,
                        previous_cycle={
                            "type": "bot",
                            "category": 1,
                            "fix_days": None,
                            "start_date": "2026-11-09",
                            "end_date": "2026-11-11",
                            "paused_business_days": 0,
                            "pauses": [],
                        },
                        registered_by_id=dev1,
                        registered_at=datetime(2026, 11, 12, 15, 0, tzinfo=UTC),
                    )
                )
                db.add(TestRun(task_id=waiting.id, entered_on=date(2026, 11, 12)))
                db.commit()
        for name, call in (
            ("tasks", lambda: admin.get("/tasks")),
            ("testing", lambda: admin.get("/testing")),
            ("gantt", lambda: admin.get("/gantt")),
        ):
            statements = select_statements(engine, call)
            selects = [s for s in statements if s.lstrip().startswith("select")]
            counts[name].append((len(statements), sum(1 for s in selects if "test_runs" in s)))
    for name, pair in counts.items():
        assert pair[0] == pair[1], (name, pair)  # igual con 2 que con 8 tareas
        # El contrato dice una sola consulta a `test_runs`, con 2 y con 8 tareas.
        assert [n for _, n in pair] == [1, 1], (name, pair)


# --- Invariantes tras secuencias ---------------------------------------------------------------


def test_invariants_hold_through_a_long_sequence(fake_clock, login, cid, engine):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    assert_invariants(engine)
    pause_ok(api, task["id"], "2026-11-10")
    assert_invariants(engine)
    resume_ok(api, task["id"], "2026-11-11")
    send_ok(api, task["id"])
    assert_invariants(engine)
    api = at(fake_clock, login, "2026-11-17")
    fail_ok(api, task["id"], 2)
    assert_invariants(engine)
    send_ok(api, task["id"])
    assert_invariants(engine)
    api = at(fake_clock, login, "2026-11-18")
    fail_ok(api, task["id"], 3)
    assert_invariants(engine)
    send_ok(api, task["id"], "2026-11-18")
    result_ok(api, task["id"], "passed")
    assert_invariants(engine)
    assert [r["result"] for r in runs_of(engine, task["id"])] == ["failed", "failed", "passed"]


# --- seed-demo ---------------------------------------------------------------------------------


def test_the_demo_board_shows_three_bots_waiting_for_4_2_and_0_business_days(
    engine, monkeypatch, new_client
):
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    login = client.post(
        "/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD}
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    board = client.get("/testing").json()
    assert len(board) == 3
    assert [i["business_days_in_testing"] for i in board] == [4, 2, 0]
    assert len({i["task"]["assignee"]["id"] for i in board}) == 3  # tres responsables distintos
    assert all(i["task"]["assignee"]["name"] != "Líder" for i in board)
    assert all(i["task"]["status"] == "testing" for i in board)
    assert len(client.get("/tasks").json()) == 13
