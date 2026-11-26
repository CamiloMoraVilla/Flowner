"""Cambio manual de estado del líder (H8): `POST /tasks/{id}/set-status`.

Calendario (Colombia), calculado a mano. El reloj de las pruebas se mueve con `at` (09:00 UTC, las
04:00 en Bogotá).

- Noviembre 2026: lun 9, mar 10, mié 11, jue 12, vie 13, (sáb 14, dom 15), lun 16 festivo,
  mar 17, mié 18, jue 19, vie 20, (sáb 21, dom 22), lun 23, mar 24, mié 25, jue 26.
- Escenario base: categoría 2 (6 días) con inicio el lunes 9 y «hoy» el viernes 13: trabaja 9, 10,
  11, 12, 13 y 17, así que termina el martes 2026-11-17 y está En desarrollo.
"""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Pause, Task, TestRun, User
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.test_gantt_api import gantt, titles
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
)
from tests.test_testing_api import result_ok, runs_of, send_ok
from tests.test_testing_api import snapshot as full_snapshot

MSG_NOT_FOUND = "Tarea no encontrada."
MSG_ONLY_ADMIN = "Solo el líder puede cambiar el estado a mano."
MSG_FUTURE = "La fecha no puede ser futura."
MSG_DAYS_REQUIRED = "Los días son obligatorios al reabrir una tarea cerrada."
MSG_DAYS_ONLY_REOPEN = "Los días solo se indican al reabrir una tarea cerrada."
MSG_BEFORE_ENTRY = "La fecha no puede ser anterior al ingreso a pruebas."
MSG_REOPEN_BEFORE_RESULT = (
    "La fecha de reapertura no puede ser anterior al último resultado de prueba."
)
MSG_START_BEFORE_RESULT = (
    "La fecha de inicio no puede ser anterior al resultado de la última prueba."
)
MSG_BEFORE_CREATION = "La fecha no puede ser anterior a la creación de la tarea."
MSG_CLOSE_BEFORE_CREATION = "La fecha de cierre no puede ser anterior a la creación de la tarea."
MSG_CLOSE_BEFORE_START = "La fecha de cierre no puede ser anterior al inicio de la tarea."
MSG_REOPEN_BEFORE_START = "La fecha de reapertura no puede ser anterior al inicio de la tarea."
MSG_NOT_A_DEVELOPER = "El responsable debe ser un desarrollador activo."
MSG_TESTING_BEFORE_START = (
    "La fecha de ingreso a pruebas no puede ser anterior al inicio de la tarea."
)
MSG_TESTING_BEFORE_RESUME = (
    "La fecha de ingreso a pruebas no puede ser anterior a la última retoma."
)
MSG_TESTING_BEFORE_RESULT = (
    "La fecha de ingreso a pruebas no puede ser anterior al resultado de la prueba anterior."
)
MSG_TOO_MANY_TESTS = "La tarea ya tiene el máximo de 50 pruebas."
REASON = "Motivo del cambio"


# --- Ayudantes ---------------------------------------------------------------------------------


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def setstatus(api, task_id, to, reason=REASON, **body):
    return api.post(f"/tasks/{task_id}/set-status", json={"to": to, "reason": reason, **body})


def setstatus_ok(api, task_id, to, **body):
    response = setstatus(api, task_id, to, **body)
    assert response.status_code == 200, response.text
    return response.json()


def lead(fake_clock, login, day="2026-11-13"):
    return at(fake_clock, login, day, ADMIN_EMAIL)


def base_task(fake_clock, login, cid, today="2026-11-13", **overrides):
    """El responsable (cliente HTTP del desarrollador 1) y la tarea del escenario base."""
    dev = at(fake_clock, login, today)
    task = create_ok(dev, cid, **{"start_date": "2026-11-09", "category": 2, **overrides})
    return dev, task


def make_in_state(fake_clock, login, cid, state):
    """Una tarea del desarrollador 1 en el estado pedido (hoy es el viernes 13)."""
    dev = at(fake_clock, login, "2026-11-13")
    if state == "scheduled":
        task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    else:
        task = create_ok(dev, cid, start_date="2026-11-09", category=2)
    task_id = task["id"]
    if state == "paused":
        pause_ok(dev, task_id, "2026-11-12")
    elif state in ("testing", "closed"):
        send_ok(dev, task_id, "2026-11-13")
        if state == "closed":
            result_ok(dev, task_id, "passed")
    return dev, task_id


def snapshot(engine):
    """Tareas, pausas, pruebas y auditoría de tareas; los inicios de sesión (que auditan solos) no
    cuentan.
    """
    tasks, pauses, runs, _ = full_snapshot(engine)
    with Session(engine) as db:
        audits = db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action.like("task.%"))
        )
    return tasks, pauses, runs, audits


def task_row(engine, task_id):
    with Session(engine) as db:
        task = db.get(Task, task_id)
        return {
            "status": task.status,
            "type": task.type,
            "category": task.category,
            "fix_days": task.fix_days,
            "start_date": task.start_date.isoformat(),
            "end_date": task.end_date.isoformat() if task.end_date else None,
        }


def status_audit(engine):
    return audit_entries(engine, "task.status_changed")


def break_developer(engine, user_id):
    with Session(engine) as db:
        db.get(User, user_id).is_active = False
        db.commit()


def assert_h8_invariants(engine):
    """Invariantes del contrato H8 sobre toda la base."""
    assert_pause_invariants(engine)
    with Session(engine) as db:
        for task in db.scalars(select(Task)):
            runs = db.scalars(select(TestRun).where(TestRun.task_id == task.id)).all()
            opened = [r for r in runs if r.result is None]
            assert len(opened) <= 1
            assert (len(opened) == 1) == (task.status == "testing"), (task.id, task.status)
            pauses = db.scalars(select(Pause).where(Pause.task_id == task.id)).all()
            if task.status == "closed":
                assert not opened and not [p for p in pauses if p.resumed_on is None]
            if task.end_date is None:
                assert task.status == "paused", (task.id, task.status)
            for run in runs:
                if run.result == "cancelled":
                    assert run.resolved_on >= run.entered_on
                    assert run.correction_days is None and run.previous_cycle is None
                    assert run.registered_by_id is not None and run.registered_at is not None
            if any(r.result == "failed" for r in runs):
                assert task.type == "fix" and task.category is None


# --- Programada a En desarrollo («Iniciar ya») -------------------------------------------------


def test_start_now_moves_the_start_to_today_and_recalculates_the_end(
    fake_clock, login, cid, engine, users
):
    dev = at(fake_clock, login, "2026-11-19")
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    assert (task["status"], task["end_date"]) == ("scheduled", "2026-11-26")
    api = lead(fake_clock, login, "2026-11-19")

    out = setstatus_ok(api, task["id"], "in_progress")

    # Hoy es jueves 19: trabaja 19, 20 y 23.
    assert (out["status"], out["start_date"], out["end_date"]) == (
        "in_progress",
        "2026-11-19",
        "2026-11-23",
    )
    assert out["is_overdue"] is False
    assert status_audit(engine) == [
        {
            "user_id": users[ADMIN_EMAIL],
            "entity_type": "task",
            "entity_id": task["id"],
            "detail": {
                "from": "scheduled",
                "to": "in_progress",
                "reason": REASON,
                "date": "2026-11-19",
                "changes": {
                    "status": ["scheduled", "in_progress"],
                    "start_date": ["2026-11-24", "2026-11-19"],
                    "end_date": ["2026-11-26", "2026-11-23"],
                },
            },
        }
    ]
    assert_h8_invariants(engine)


def test_start_now_with_a_past_date_uses_it_as_the_start(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-18")  # se crea el 18: es el piso de la fecha
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    out = setstatus_ok(
        lead(fake_clock, login, "2026-11-19"), task["id"], "in_progress", date="2026-11-18"
    )
    # Empieza el miércoles 18: 18, 19 y 20. Está En desarrollo y atrasada no.
    assert (out["start_date"], out["end_date"], out["status"]) == (
        "2026-11-18",
        "2026-11-20",
        "in_progress",
    )


def test_start_now_cannot_precede_the_creation_of_the_task(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-18")
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    api = lead(fake_clock, login, "2026-11-19")
    before = snapshot(engine)
    response = setstatus(api, task["id"], "in_progress", date="2026-11-17")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_BEFORE_CREATION)
    assert snapshot(engine) == before
    # El día de la creación sí vale (hora de Bogotá: el reloj de las pruebas es 04:00 allá).
    out = setstatus_ok(api, task["id"], "in_progress", date="2026-11-18")
    assert out["start_date"] == "2026-11-18"


def test_start_now_needs_an_active_developer(fake_clock, login, cid, engine, users):
    dev = at(fake_clock, login, "2026-11-19")
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    api = lead(fake_clock, login, "2026-11-19")
    break_developer(engine, users[DEV_EMAIL])
    before = snapshot(engine)
    response = setstatus(api, task["id"], "in_progress")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_NOT_A_DEVELOPER)
    assert snapshot(engine) == before


def test_start_now_on_a_non_business_day_is_rejected_and_changes_nothing(
    fake_clock, login, cid, engine
):
    dev = at(fake_clock, login, "2026-11-21")  # sábado
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    api = lead(fake_clock, login, "2026-11-21")
    before = snapshot(engine)

    response = setstatus(api, task["id"], "in_progress")

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Hoy no es día hábil: la tarea empezaría el lunes 23 de noviembre de 2026. "
        "Usa Editar para cambiar el inicio."
    )
    assert snapshot(engine) == before
    assert status_audit(engine) == []


def test_start_now_over_the_limit_is_a_conflict_with_the_day_and_changes_nothing(
    fake_clock, login, cid, engine
):
    dev = at(fake_clock, login, "2026-11-19")
    for _ in range(3):
        create_ok(dev, cid, start_date="2026-11-19", category=1)  # 19, 20 y 23
    waiting = create_ok(dev, cid, start_date="2026-11-24", category=1)
    api = lead(fake_clock, login, "2026-11-19")
    before = snapshot(engine)

    response = setstatus(api, waiting["id"], "in_progress")

    assert response.status_code == 409
    body = response.json()
    assert body["detail"] == conflict_text("Desarrollador 1", "jueves 19 de noviembre de 2026")
    assert body["conflict_day"] == "2026-11-19"
    assert snapshot(engine) == before
    assert status_audit(engine) == []


def _scheduled_after_a_failed_test(fake_clock, login, cid):
    """Tarea cuya prueba falló el sábado 14: vuelve como Fix de 3 días, Programada para el 17."""
    dev = at(fake_clock, login, "2026-11-13")
    task = create_ok(dev, cid, start_date="2026-11-09", category=1)
    send_ok(dev, task["id"], "2026-11-13")
    dev = at(fake_clock, login, "2026-11-14")
    out = result_ok(dev, task["id"], "failed", correction_days=3)
    assert (out["status"], out["start_date"]) == ("scheduled", "2026-11-17")
    return task["id"]


def test_start_now_cannot_start_before_the_last_test_result(fake_clock, login, cid, engine):
    task_id = _scheduled_after_a_failed_test(fake_clock, login, cid)
    api = lead(fake_clock, login, "2026-11-14")
    before = snapshot(engine)

    response = setstatus(api, task_id, "in_progress", date="2026-11-13")

    assert response.status_code == 422
    assert response.json()["detail"] == MSG_START_BEFORE_RESULT
    assert snapshot(engine) == before


def test_a_start_date_in_the_future_is_rejected(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-19")
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    before = snapshot(engine)
    response = setstatus(
        lead(fake_clock, login, "2026-11-19"), task["id"], "in_progress", date="2026-11-20"
    )
    assert (response.status_code, response.json()["detail"]) == (422, MSG_FUTURE)
    assert snapshot(engine) == before


# --- Cerrar sin pruebas ------------------------------------------------------------------------


def test_closing_an_in_progress_task_keeps_its_end_and_frees_the_slot(
    fake_clock, login, cid, engine, users
):
    dev = at(fake_clock, login, "2026-11-13")
    tasks = [create_ok(dev, cid, start_date="2026-11-13", category=4) for _ in range(3)]
    api = lead(fake_clock, login)
    fourth = {
        "title": "Cuarta",
        "client_id": cid,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-13",
    }
    assert dev.post("/tasks", json=fourth).status_code == 409

    out = setstatus_ok(api, tasks[0]["id"], "closed")

    assert out["status"] == "closed" and out["end_date"] == tasks[0]["end_date"]
    assert dev.post("/tasks", json=fourth).status_code == 201
    assert status_audit(engine)[0]["detail"] == {
        "from": "in_progress",
        "to": "closed",
        "reason": REASON,
        "date": "2026-11-13",
        "changes": {"status": ["in_progress", "closed"]},
        "outcome": "delivered",
        "closed_on": "2026-11-13",
    }
    assert tasks[0]["id"] not in {t["id"] for t in api.get("/tasks").json()}
    assert_h8_invariants(engine)


def test_closing_a_scheduled_task_does_not_touch_its_dates(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-13")
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    out = setstatus_ok(lead(fake_clock, login), task["id"], "closed")
    assert (out["status"], out["start_date"], out["end_date"]) == (
        "closed",
        "2026-11-24",
        "2026-11-26",
    )
    assert_h8_invariants(engine)


def test_closing_a_scheduled_task_cannot_precede_its_creation(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-13")
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    api = lead(fake_clock, login, "2026-11-19")
    before = snapshot(engine)
    response = setstatus(api, task["id"], "closed", date="2026-11-12")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_CLOSE_BEFORE_CREATION)
    assert snapshot(engine) == before
    assert setstatus_ok(api, task["id"], "closed", date="2026-11-13")["status"] == "closed"


def test_closing_an_in_progress_task_cannot_precede_its_start(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)  # inicia el 9
    api = lead(fake_clock, login)
    before = snapshot(engine)
    response = setstatus(api, task["id"], "closed", date="2026-11-08")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_CLOSE_BEFORE_START)
    assert snapshot(engine) == before
    assert setstatus_ok(api, task["id"], "closed", date="2026-11-09")["status"] == "closed"


def _paused_task(fake_clock, login, cid):
    """Escenario base con una pausa abierta desde el jueves 12 (hoy es el viernes 13)."""
    dev, task = base_task(fake_clock, login, cid)
    out = pause_ok(dev, task["id"], "2026-11-12")
    assert (out["status"], out["end_date"]) == ("paused", None)
    return task["id"]


def test_closing_a_paused_task_closes_its_pause_and_sets_the_end(fake_clock, login, cid, engine):
    task_id = _paused_task(fake_clock, login, cid)
    out = setstatus_ok(lead(fake_clock, login), task_id, "closed")  # fecha: hoy, el 13
    assert (out["status"], out["end_date"]) == ("closed", "2026-11-13")
    assert pause_rows(engine, task_id) == [(date(2026, 11, 12), date(2026, 11, 13))]
    assert out["pauses"][0]["business_days"] == 1
    detail = status_audit(engine)[0]["detail"]
    assert detail["changes"] == {
        "status": ["paused", "closed"],
        "end_date": [None, "2026-11-13"],
    }
    assert detail["pause"] == {
        "paused_on": "2026-11-12",
        "resumed_on": "2026-11-13",
        "deleted": False,
    }
    assert_h8_invariants(engine)


@pytest.mark.parametrize(
    ("day", "end"),
    [
        ("2026-11-12", "2026-11-12"),  # el mismo día de la pausa: dura cero días
        ("2026-11-10", "2026-11-10"),  # antes de la pausa
        ("2026-11-09", "2026-11-09"),  # el día de inicio
        ("2026-11-08", "2026-11-09"),  # antes del inicio: el fin no baja del inicio
    ],
)
def test_closing_a_paused_task_on_or_before_the_pause_deletes_it(
    fake_clock, login, cid, engine, day, end
):
    task_id = _paused_task(fake_clock, login, cid)
    out = setstatus_ok(lead(fake_clock, login), task_id, "closed", date=day)
    assert (out["status"], out["end_date"], out["pauses"]) == ("closed", end, [])
    assert pause_rows(engine, task_id) == []
    assert status_audit(engine)[0]["detail"]["pause"] == {
        "paused_on": "2026-11-12",
        "resumed_on": None,
        "deleted": True,
    }
    assert_h8_invariants(engine)


def test_closing_a_task_with_an_earlier_closed_pause_keeps_that_pause(
    fake_clock, login, cid, engine
):
    dev, task = base_task(fake_clock, login, cid)
    pause_ok(dev, task["id"], "2026-11-10")
    resume_ok(dev, task["id"], "2026-11-11")
    pause_ok(dev, task["id"], "2026-11-12")
    setstatus_ok(lead(fake_clock, login), task["id"], "closed", date="2026-11-12")
    assert pause_rows(engine, task["id"]) == [(date(2026, 11, 10), date(2026, 11, 11))]


def test_a_future_close_date_is_rejected(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = setstatus(lead(fake_clock, login), task["id"], "closed", date="2026-11-14")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_FUTURE)
    assert snapshot(engine) == before


# --- En desarrollo a En pruebas ----------------------------------------------------------------


def test_the_lead_sends_a_task_to_testing_for_the_assignee(fake_clock, login, cid, engine, users):
    dev, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)

    out = setstatus_ok(api, task["id"], "testing", date="2026-11-12")

    assert out["status"] == "testing" and out["end_date"] == "2026-11-17"
    assert [(t["entered_on"], t["result"], t["business_days"]) for t in out["tests"]] == [
        ("2026-11-12", None, 1)
    ]
    runs = runs_of(engine, task["id"])
    assert len(runs) == 1 and runs[0]["result"] is None
    entry = status_audit(engine)[0]
    assert entry["user_id"] == users[ADMIN_EMAIL]
    detail = entry["detail"]
    assert detail.pop("test_id") is not None
    assert detail == {
        "from": "in_progress",
        "to": "testing",
        "reason": REASON,
        "date": "2026-11-12",
        "changes": {"status": ["in_progress", "testing"]},
    }
    # Sale del Gantt y aparece en el tablero; no cuenta para el límite.
    assert task["title"] not in titles(gantt(api))
    assert [i["task"]["id"] for i in api.get("/testing").json()] == [task["id"]]
    # Registrar el resultado sigue siendo solo del responsable.
    denied = api.post(f"/tasks/{task['id']}/test-result", json={"result": "passed"})
    assert denied.status_code == 403
    assert result_ok(dev, task["id"], "passed")["status"] == "closed"
    assert_h8_invariants(engine)


@pytest.mark.parametrize(
    ("day", "message"),
    [
        ("2026-11-08", MSG_TESTING_BEFORE_START),
        ("2026-11-10", MSG_TESTING_BEFORE_RESUME),
    ],
)
def test_sending_to_testing_keeps_the_entry_date_rules(
    fake_clock, login, cid, engine, day, message
):
    dev, task = base_task(fake_clock, login, cid)
    pause_ok(dev, task["id"], "2026-11-09")
    resume_ok(dev, task["id"], "2026-11-11")
    before = snapshot(engine)
    response = setstatus(lead(fake_clock, login), task["id"], "testing", date=day)
    assert (response.status_code, response.json()["detail"]) == (422, message)
    assert snapshot(engine) == before


def test_sending_to_testing_cannot_go_before_the_previous_result(fake_clock, login, cid, engine):
    dev, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    setstatus_ok(api, task["id"], "testing", date="2026-11-12")
    setstatus_ok(api, task["id"], "in_progress", date="2026-11-13")
    before = snapshot(engine)
    response = setstatus(api, task["id"], "testing", date="2026-11-12")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_TESTING_BEFORE_RESULT)
    assert snapshot(engine) == before
    # El mismo día del resultado anterior sí vale.
    assert setstatus_ok(api, task["id"], "testing", date="2026-11-13")["status"] == "testing"


def test_the_fifty_first_test_is_a_conflict(fake_clock, login, cid, engine, users):
    _, task = base_task(fake_clock, login, cid)
    with Session(engine) as db:
        for _ in range(50):
            db.add(
                TestRun(
                    task_id=task["id"],
                    entered_on=date(2026, 11, 9),
                    result="cancelled",
                    resolved_on=date(2026, 11, 9),
                    registered_by_id=users[ADMIN_EMAIL],
                    registered_at=datetime(2026, 11, 9, 15, 0, tzinfo=UTC),
                )
            )
        db.commit()
    before = snapshot(engine)
    response = setstatus(lead(fake_clock, login), task["id"], "testing")
    assert (response.status_code, response.json()["detail"]) == (409, MSG_TOO_MANY_TESTS)
    assert snapshot(engine) == before


# --- En pruebas a En desarrollo («Sacar de pruebas») y a Cerrada -------------------------------


def _testing_task(fake_clock, login, cid, today="2026-11-13", **overrides):
    dev, task = base_task(fake_clock, login, cid, today, **overrides)
    send_ok(dev, task["id"], "2026-11-13")
    return dev, task


def test_taking_a_task_out_of_testing_cancels_the_run_and_returns_it_to_the_gantt(
    fake_clock, login, cid, engine, users
):
    _, task = _testing_task(fake_clock, login, cid)
    task_id = task["id"]
    api = lead(fake_clock, login, "2026-11-18")  # miércoles 18

    out = setstatus_ok(api, task_id, "in_progress")

    # Mismas fechas: el fin (17) ya pasó, así que está atrasada.
    assert (out["status"], out["start_date"], out["end_date"]) == (
        "in_progress",
        "2026-11-09",
        "2026-11-17",
    )
    assert out["is_overdue"] is True
    # Del 14 al 18 hay dos días hábiles (17 y 18): el 16 es festivo.
    assert [
        (t["entered_on"], t["resolved_on"], t["result"], t["correction_days"], t["business_days"])
        for t in out["tests"]
    ] == [("2026-11-13", "2026-11-18", "cancelled", None, 2)]
    assert out["tests"][0]["previous_cycle"] is None
    runs = runs_of(engine, task_id)
    assert runs[0]["result"] == "cancelled"
    assert runs[0]["registered_by_id"] == users[ADMIN_EMAIL]
    assert runs[0]["registered_at"].replace(tzinfo=UTC) == datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
    assert runs[0]["correction_days"] is None and runs[0]["previous_cycle"] is None
    detail = status_audit(engine)[-1]["detail"]
    assert detail.pop("test_id") is not None
    assert detail == {
        "from": "testing",
        "to": "in_progress",
        "reason": REASON,
        "date": "2026-11-18",
        "changes": {"status": ["testing", "in_progress"]},
    }
    assert api.get("/testing").json() == []
    assert "Bot de facturación" in titles(gantt(api, **{"from": "2026-11-16"}))
    assert_h8_invariants(engine)
    # Puede volver a pruebas: nueva prueba, desde la fecha del resultado anterior.
    again = setstatus_ok(api, task_id, "testing")
    assert [t["result"] for t in again["tests"]] == ["cancelled", None]


def test_the_cancel_date_cannot_precede_the_entry(fake_clock, login, cid, engine):
    _, task = _testing_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    before = snapshot(engine)
    response = setstatus(api, task["id"], "in_progress", date="2026-11-12")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_BEFORE_ENTRY)
    assert snapshot(engine) == before
    # El mismo día del ingreso vale: la prueba dura cero días.
    out = setstatus_ok(api, task["id"], "in_progress", date="2026-11-13")
    assert out["tests"][0]["business_days"] == 0


def test_taking_a_task_out_of_testing_needs_an_active_developer(
    fake_clock, login, cid, engine, users
):
    _, task = _testing_task(fake_clock, login, cid)
    break_developer(engine, users[DEV_EMAIL])
    before = snapshot(engine)
    response = setstatus(lead(fake_clock, login), task["id"], "in_progress")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_NOT_A_DEVELOPER)
    assert snapshot(engine) == before
    # Cerrarla no exige que el responsable sea desarrollador.
    assert setstatus_ok(lead(fake_clock, login), task["id"], "closed")["status"] == "closed"


def test_taking_a_task_out_of_testing_over_the_limit_keeps_the_test_open(
    fake_clock, login, cid, engine
):
    dev, task = _testing_task(fake_clock, login, cid)
    others = [create_ok(dev, cid, start_date="2026-11-13", category=4) for _ in range(3)]
    api = lead(fake_clock, login)
    before = snapshot(engine)

    response = setstatus(api, task["id"], "in_progress")

    assert response.status_code == 409
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "viernes 13 de noviembre de 2026"
    )
    assert response.json()["conflict_day"] == "2026-11-13"
    assert snapshot(engine) == before
    assert task_row(engine, task["id"])["status"] == "testing"
    assert [r["result"] for r in runs_of(engine, task["id"])] == [None]
    # Con un cupo libre sí puede salir de pruebas.
    setstatus_ok(api, others[0]["id"], "closed")
    assert setstatus_ok(api, task["id"], "in_progress")["status"] == "in_progress"
    assert_h8_invariants(engine)


def test_closing_a_task_in_testing_cancels_the_run(fake_clock, login, cid, engine, users):
    _, task = _testing_task(fake_clock, login, cid)
    api = lead(fake_clock, login)

    out = setstatus_ok(api, task["id"], "closed", date="2026-11-13")

    assert out["status"] == "closed" and out["end_date"] == "2026-11-17"
    assert [(t["result"], t["resolved_on"]) for t in out["tests"]] == [("cancelled", "2026-11-13")]
    runs = runs_of(engine, task["id"])
    assert runs[0]["registered_by_id"] == users[ADMIN_EMAIL]
    assert api.get("/testing").json() == []
    assert task["title"] not in titles(gantt(api))
    detail = status_audit(engine)[0]["detail"]
    assert detail["test_id"] is not None
    assert detail["changes"] == {"status": ["testing", "closed"]}
    assert_h8_invariants(engine)


# --- Cerrada a En desarrollo (reabrir como Fix) ------------------------------------------------


def _closed_task(fake_clock, login, cid, engine):
    """Escenario base con una pausa, aprobada el viernes 13: Cerrada."""
    dev, task = base_task(fake_clock, login, cid)
    pause_ok(dev, task["id"], "2026-11-10")
    resume_ok(dev, task["id"], "2026-11-11")
    send_ok(dev, task["id"], "2026-11-13")
    assert result_ok(dev, task["id"], "passed")["status"] == "closed"
    return task["id"]


def test_reopening_a_closed_task_returns_it_as_a_fix(fake_clock, login, cid, engine, users):
    task_id = _closed_task(fake_clock, login, cid, engine)
    api = lead(fake_clock, login)

    out = setstatus_ok(api, task_id, "in_progress", days=2)

    # Fix de 2 días desde hoy (viernes 13): trabaja 13 y 17.
    assert (out["type"], out["category"], out["fix_days"], out["development_days"]) == (
        "fix",
        None,
        2,
        2,
    )
    assert (out["status"], out["start_date"], out["end_date"]) == (
        "in_progress",
        "2026-11-13",
        "2026-11-17",
    )
    assert out["pauses"] == [] and out["paused_business_days"] == 0
    assert [t["result"] for t in out["tests"]] == ["passed"]
    assert pause_rows(engine, task_id) == []
    detail = status_audit(engine)[0]["detail"]
    assert detail["previous_cycle"] == {
        "type": "bot",
        "category": 2,
        "fix_days": None,
        "start_date": "2026-11-09",
        "end_date": "2026-11-18",  # la pausa del 10 corrió el fin un día
        "paused_business_days": 1,
        "pauses": [{"paused_on": "2026-11-10", "resumed_on": "2026-11-11"}],
    }
    assert detail["changes"] == {
        "status": ["closed", "in_progress"],
        "type": ["bot", "fix"],
        "category": [2, None],
        "fix_days": [None, 2],
        "start_date": ["2026-11-09", "2026-11-13"],
        "end_date": ["2026-11-18", "2026-11-17"],
        "closed_on": ["2026-11-13", None],
        "closed_outcome": ["delivered", None],
    }
    assert {k: detail[k] for k in ("from", "to", "reason", "date")} == {
        "from": "closed",
        "to": "in_progress",
        "reason": REASON,
        "date": "2026-11-13",
    }
    assert out["title"] in titles(gantt(api))
    assert_h8_invariants(engine)


def test_reopening_requires_the_days_and_only_reopening_accepts_them(
    fake_clock, login, cid, engine
):
    task_id = _closed_task(fake_clock, login, cid, engine)
    _, other = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    before = snapshot(engine)

    missing = setstatus(api, task_id, "in_progress")
    assert (missing.status_code, missing.json()["detail"]) == (422, MSG_DAYS_REQUIRED)
    null = setstatus(api, task_id, "in_progress", days=None)
    assert (null.status_code, null.json()["detail"]) == (422, MSG_DAYS_REQUIRED)
    extra = setstatus(api, other["id"], "closed", days=2)
    assert (extra.status_code, extra.json()["detail"]) == (422, MSG_DAYS_ONLY_REOPEN)
    assert snapshot(engine) == before


def test_reopening_cannot_precede_the_last_test_result(fake_clock, login, cid, engine):
    task_id = _closed_task(fake_clock, login, cid, engine)
    api = lead(fake_clock, login)
    before = snapshot(engine)
    response = setstatus(api, task_id, "in_progress", days=2, date="2026-11-12")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_REOPEN_BEFORE_RESULT)
    assert snapshot(engine) == before
    # Desde el día del resultado sí.
    assert setstatus_ok(api, task_id, "in_progress", days=2, date="2026-11-13")["type"] == "fix"


def test_reopening_cannot_precede_the_start_of_the_previous_cycle(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)  # inicia el 9
    api = lead(fake_clock, login)
    setstatus_ok(api, task["id"], "closed")
    before = snapshot(engine)
    response = setstatus(api, task["id"], "in_progress", days=3, date="2026-11-06")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_REOPEN_BEFORE_START)
    assert snapshot(engine) == before
    assert setstatus_ok(api, task["id"], "in_progress", days=3, date="2026-11-09")["type"] == "fix"


def test_reopening_a_task_closed_by_hand_may_use_a_past_date(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    setstatus_ok(api, task["id"], "closed")
    out = setstatus_ok(api, task["id"], "in_progress", days=3, date="2026-11-10")
    # Empieza el 10 (martes): 10, 11 y 12; ya pasó el fin? no: termina el 12, antes de hoy (13).
    assert (out["start_date"], out["end_date"], out["status"]) == (
        "2026-11-10",
        "2026-11-12",
        "in_progress",
    )
    assert out["is_overdue"] is True


def test_reopening_on_a_non_business_day_leaves_it_scheduled(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)
    setstatus_ok(lead(fake_clock, login), task["id"], "closed")
    api = lead(fake_clock, login, "2026-11-14")  # sábado

    out = setstatus_ok(api, task["id"], "in_progress", days=2)

    assert (out["status"], out["start_date"], out["end_date"]) == (
        "scheduled",
        "2026-11-17",
        "2026-11-18",
    )
    assert_h8_invariants(engine)


def test_reopening_over_the_limit_is_a_conflict_and_changes_nothing(fake_clock, login, cid, engine):
    dev, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    setstatus_ok(api, task["id"], "closed")
    for _ in range(3):
        create_ok(dev, cid, start_date="2026-11-13", category=4)
    before = snapshot(engine)

    response = setstatus(api, task["id"], "in_progress", days=2)

    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-13"
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "viernes 13 de noviembre de 2026"
    )
    assert snapshot(engine) == before
    assert task_row(engine, task["id"])["status"] == "closed"


def test_reopening_needs_an_active_developer(fake_clock, login, cid, engine, users):
    _, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    setstatus_ok(api, task["id"], "closed")
    break_developer(engine, users[DEV_EMAIL])
    before = snapshot(engine)
    response = setstatus(api, task["id"], "in_progress", days=2)
    assert (response.status_code, response.json()["detail"]) == (422, MSG_NOT_A_DEVELOPER)
    assert snapshot(engine) == before


# --- Cambios que no existen --------------------------------------------------------------------

STATES = ("scheduled", "in_progress", "paused", "testing", "closed")
SAME = {
    ("in_progress", "in_progress"): "La tarea ya está en desarrollo.",
    ("testing", "testing"): "La tarea ya está en pruebas.",
    ("closed", "closed"): "La tarea ya está cerrada.",
}
NOT_ALLOWED = {
    ("scheduled", "testing"): "No se puede pasar de Programada a En pruebas.",
    ("paused", "in_progress"): "No se puede pasar de Pausada a En desarrollo.",
    ("paused", "testing"): "No se puede pasar de Pausada a En pruebas.",
    ("closed", "testing"): "No se puede pasar de Cerrada a En pruebas.",
}
ALLOWED = [
    ("scheduled", "in_progress"),
    ("scheduled", "closed"),
    ("in_progress", "testing"),
    ("in_progress", "closed"),
    ("paused", "closed"),
    ("testing", "in_progress"),
    ("testing", "closed"),
    ("closed", "in_progress"),
]


def test_the_transition_table_covers_every_pair():
    pairs = {(s, t) for s in STATES for t in ("in_progress", "testing", "closed")}
    assert pairs == set(SAME) | set(NOT_ALLOWED) | set(ALLOWED)


@pytest.mark.parametrize(("state", "to"), ALLOWED)
def test_every_allowed_change_works(fake_clock, login, cid, engine, state, to):
    _, task_id = make_in_state(fake_clock, login, cid, state)
    body = {"days": 2} if state == "closed" else {}
    out = setstatus_ok(lead(fake_clock, login), task_id, to, **body)
    expected = {"in_progress": "in_progress", "testing": "testing", "closed": "closed"}[to]
    assert out["status"] == expected
    assert status_audit(engine)[0]["detail"]["from"] == state
    assert_h8_invariants(engine)


@pytest.mark.parametrize(("state", "to"), sorted(SAME))
def test_the_same_state_is_a_conflict(fake_clock, login, cid, engine, state, to):
    _, task_id = make_in_state(fake_clock, login, cid, state)
    before = snapshot(engine)
    response = setstatus(lead(fake_clock, login), task_id, to)
    assert (response.status_code, response.json()["detail"]) == (409, SAME[(state, to)])
    assert snapshot(engine) == before


@pytest.mark.parametrize(("state", "to"), sorted(NOT_ALLOWED))
def test_a_change_that_does_not_exist_is_a_conflict(fake_clock, login, cid, engine, state, to):
    _, task_id = make_in_state(fake_clock, login, cid, state)
    before = snapshot(engine)
    response = setstatus(lead(fake_clock, login), task_id, to)
    assert (response.status_code, response.json()["detail"]) == (409, NOT_ALLOWED[(state, to)])
    # El 409 va antes que los 422 de días y fecha.
    again = setstatus(lead(fake_clock, login), task_id, to, days=2, date="2026-11-30")
    assert (again.status_code, again.json()["detail"]) == (409, NOT_ALLOWED[(state, to)])
    assert snapshot(engine) == before


def test_an_overdue_scheduled_task_counts_as_in_progress(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-13")
    task = create_ok(dev, cid, start_date="2026-11-24", category=1)
    api = lead(fake_clock, login, "2026-11-25")  # ya pasó su inicio; nadie llamó a GET /tasks
    before = snapshot(engine)
    response = setstatus(api, task["id"], "in_progress")
    assert (response.status_code, response.json()["detail"]) == (
        409,
        "La tarea ya está en desarrollo.",
    )
    assert snapshot(engine) == before


# --- Campos y permisos -------------------------------------------------------------------------


def _reasons():
    return [
        "",
        "    ",
        "abcd",
        "  abcd  ",
        "a" * 501,
        "con\x00nulo",
        "con\x07campana",
        "uno\x0bdos tres",  # tabulación vertical: sigue siendo un control
        "uno\x1bdos tres",
        "\n\t \r\n\t",  # solo saltos y tabuladores: no hay nada visible
        "\n\nabcd\n\n",  # los extremos se recortan: quedan 4 caracteres
        "uno dos tres",  # separador de línea Unicode
        "abc‮def",  # marca bidireccional
        "​" * 6,  # solo ancho cero
        "ㅤ" * 6,  # solo rellenos que se dibujan en blanco
        "        ",
        None,
        12345,
        ["motivo largo"],
    ]


@pytest.mark.parametrize("reason", _reasons())
def test_a_bad_reason_is_a_422(fake_clock, login, cid, engine, reason):
    _, task = base_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = lead(fake_clock, login).post(
        f"/tasks/{task['id']}/set-status", json={"to": "closed", "reason": reason}
    )
    assert response.status_code == 422, response.text
    assert snapshot(engine) == before


def test_a_missing_reason_is_a_422(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = lead(fake_clock, login).post(
        f"/tasks/{task['id']}/set-status", json={"to": "closed"}
    )
    assert response.status_code == 422
    assert snapshot(engine) == before


def test_the_reason_is_trimmed_and_the_limits_are_inclusive(fake_clock, login, cid, engine):
    api = lead(fake_clock, login)
    dev = at(fake_clock, login, "2026-11-13")
    ids = [create_ok(dev, cid, start_date="2026-11-13", category=1)["id"] for _ in range(2)]
    setstatus_ok(api, ids[0], "closed", reason="  abcde  ")
    setstatus_ok(api, ids[1], "closed", reason="é" * 500)
    reasons = [entry["detail"]["reason"] for entry in status_audit(engine)]
    assert reasons == ["abcde", "é" * 500]


def test_a_multiline_reason_is_accepted_and_audited_as_written(fake_clock, login, cid, engine):
    dev = at(fake_clock, login, "2026-11-13")
    ids = [create_ok(dev, cid, start_date="2026-11-13", category=1)["id"] for _ in range(3)]
    api = lead(fake_clock, login)
    setstatus_ok(api, ids[0], "closed", reason="\n\t Primera línea\r\n\tsegunda\tcon tab \n ")
    # Los 5 caracteres mínimos cuentan sin los extremos: «ab\ncd» tiene 5 en total.
    setstatus_ok(api, ids[1], "closed", reason="  ab\ncd  ")
    short = setstatus(api, ids[2], "closed", reason="\n  ab\n  ")
    assert short.status_code == 422
    reasons = [entry["detail"]["reason"] for entry in status_audit(engine)]
    assert reasons == ["Primera línea\r\n\tsegunda\tcon tab", "ab\ncd"]


@pytest.mark.parametrize(
    "body",
    [
        {"to": "paused"},
        {"to": "scheduled"},
        {"to": "Closed"},
        {"to": " closed"},
        {"to": None},
        {"to": 3},
        {},
        {"to": "closed", "extra": 1},
        {"to": "closed", "days": 0},
        {"to": "closed", "days": 3651},
        {"to": "closed", "days": "3"},
        {"to": "closed", "days": 1.5},
        {"to": "closed", "days": True},
        {"to": "closed", "days": -1},
        {"to": "closed", "date": "2026-11-1"},
        {"to": "closed", "date": "2026/11/12"},
        {"to": "closed", "date": 20261112},
        {"to": "closed", "date": "2026-11-12T00:00:00"},
        {"to": "closed", "date": "1999-12-31"},
        {"to": "closed", "date": "2101-01-01"},
        {"to": "closed", "date": "2026-02-30"},
    ],
)
def test_bad_fields_are_a_422(fake_clock, login, cid, engine, body):
    _, task = base_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = lead(fake_clock, login).post(
        f"/tasks/{task['id']}/set-status", json={"reason": REASON, **body}
    )
    assert response.status_code == 422, response.text
    assert snapshot(engine) == before


@pytest.mark.parametrize("body", [None, "", "[]", "null"])
def test_a_body_that_is_not_an_object_is_a_422(fake_clock, login, cid, body):
    _, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    response = api.post(
        f"/tasks/{task['id']}/set-status",
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


def test_days_accept_the_limits(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    setstatus_ok(api, task["id"], "closed")
    assert setstatus_ok(api, task["id"], "in_progress", days=1)["fix_days"] == 1
    setstatus_ok(api, task["id"], "closed")
    assert setstatus_ok(api, task["id"], "in_progress", days=3650)["fix_days"] == 3650


def test_a_developer_gets_403_even_the_assignee(fake_clock, login, cid, engine):
    dev, task = base_task(fake_clock, login, cid)
    other = login(DEV2_EMAIL)
    before = snapshot(engine)
    for api in (dev, other):
        response = setstatus(api, task["id"], "closed")
        assert (response.status_code, response.json()["detail"]) == (403, MSG_ONLY_ADMIN)
        # También ante un cambio que no existe: la autorización va antes que el 409.
        response = setstatus(api, task["id"], "in_progress")
        assert (response.status_code, response.json()["detail"]) == (403, MSG_ONLY_ADMIN)
    assert snapshot(engine) == before


def test_a_missing_task_is_404_and_a_bad_id_is_422(fake_clock, login, cid):
    api = lead(fake_clock, login)
    missing = setstatus(api, 9999, "closed")
    assert (missing.status_code, missing.json()) == (404, {"detail": MSG_NOT_FOUND})
    for task_id in (0, -1, 2_147_483_648, 99_999_999_999_999_999_999):
        assert setstatus(api, task_id, "closed").status_code == 422, task_id


def test_anonymous_users_get_401(anonymous):
    response = anonymous.post("/tasks/1/set-status", json={"to": "closed", "reason": REASON})
    assert response.status_code == 401


def test_the_csrf_token_is_required(fake_clock, login, cid, engine):
    _, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    before = snapshot(engine)
    del api.headers["X-CSRF-Token"]
    assert setstatus(api, task["id"], "closed").status_code == 403
    assert snapshot(engine) == before


# --- Auditoría, invariantes y vistas -----------------------------------------------------------


def test_the_audit_is_written_once_per_change_and_has_no_secret_keys(
    fake_clock, login, cid, engine
):
    dev, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    setstatus_ok(api, task["id"], "testing")
    setstatus_ok(api, task["id"], "closed")
    setstatus_ok(api, task["id"], "in_progress", days=2)

    entries = status_audit(engine)
    assert [(e["detail"]["from"], e["detail"]["to"]) for e in entries] == [
        ("in_progress", "testing"),
        ("testing", "closed"),
        ("closed", "in_progress"),
    ]

    def keys(value):
        if isinstance(value, dict):
            for key, inner in value.items():
                yield key
                yield from keys(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from keys(inner)

    forbidden = ("password", "token", "secret", "hash")
    for entry in entries:
        assert not [k for k in keys(entry["detail"]) if any(f in k.lower() for f in forbidden)]
    with Session(engine) as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "task.status_changed")
            )
            == 3
        )


def test_a_sequence_of_changes_keeps_the_invariants(fake_clock, login, cid, engine):
    dev, task = base_task(fake_clock, login, cid)
    api = lead(fake_clock, login)
    steps = [
        ("testing", {}),
        ("in_progress", {}),
        ("closed", {}),
        ("in_progress", {"days": 3}),
        ("testing", {}),
        ("closed", {}),
        ("in_progress", {"days": 1}),
    ]
    for to, body in steps:
        setstatus_ok(api, task["id"], to, **body)
        assert_h8_invariants(engine)
    pause_ok(dev, task["id"])
    setstatus_ok(api, task["id"], "closed")
    assert_h8_invariants(engine)
    final = api.get("/tasks", params={"status": "closed"}).json()[0]
    assert [t["result"] for t in final["tests"]] == ["cancelled", "cancelled"]
    assert final["type"] == "fix" and final["category"] is None


def test_the_task_endpoints_return_cancelled_tests(fake_clock, login, cid):
    _, task = _testing_task(fake_clock, login, cid)
    api = lead(fake_clock, login, "2026-11-18")
    setstatus_ok(api, task["id"], "in_progress")
    listed = next(t for t in api.get("/tasks").json() if t["id"] == task["id"])
    assert [(t["result"], t["business_days"]) for t in listed["tests"]] == [("cancelled", 2)]
