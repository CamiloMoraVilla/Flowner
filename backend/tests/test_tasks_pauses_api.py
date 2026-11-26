"""Pruebas de la API de pausar y retomar tareas (H4), escritas contra el contrato.

Calendario que usan las pruebas (Colombia), calculado a mano:

- El reloj fijo arranca el lunes festivo 2026-11-16. Casi todas las pruebas lo mueven con `at`, que
  fija el reloj a las 09:00 UTC (04:00 en Bogotá) de un día y vuelve a iniciar sesión.
- Noviembre 2026: lun 9, mar 10 ... vie 13, (lun 16 festivo), mar 17 ... vie 20, lun 23, mar 24,
  mié 25, jue 26, vie 27, lun 30.
- Diciembre 2026: mar 1 ... vie 4, lun 7, (mar 8 festivo), mié 9 ... vie 11, lun 14, mar 15, mié 16.
- Escenario base: categoría 2 (6 días) con inicio el lunes 2026-11-23 y «hoy» el jueves 11-26. Sin
  pausas trabaja 23, 24, 25, 26, 27 y 30: termina el lunes 2026-11-30.
"""

from datetime import UTC, date, datetime, timedelta

import holidays
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Pause, Task
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL

_KEEP = object()

MSG_NOT_FOUND = "Tarea no encontrada."
MSG_NOT_OWNER = "Solo el responsable o el administrador pueden editar esta tarea."
MSG_ONLY_IN_PROGRESS = "Solo se puede pausar una tarea En desarrollo."
MSG_NOT_PAUSED = "La tarea no está pausada."
MSG_PAUSE_FUTURE = "La fecha de pausa no puede ser futura."
MSG_PAUSE_BEFORE_START = "La fecha de pausa no puede ser anterior al inicio de la tarea."
MSG_PAUSE_AFTER_RESUME = "La fecha de pausa debe ser posterior a la última retoma."
MSG_RESUME_FUTURE = "La fecha de retoma no puede ser futura."
MSG_RESUME_AFTER_PAUSE = "La retoma debe ser al menos un día después de la pausa."


# --- Ayudantes ---------------------------------------------------------------------------------


def at(fake_clock, login, day, email=DEV_EMAIL):
    """Fija el reloj a las 09:00 UTC (04:00 en Bogotá) de `day` e inicia sesión de nuevo."""
    year, month, number = (int(part) for part in day.split("-"))
    fake_clock.current = datetime(year, month, number, 9, 0, tzinfo=UTC)
    return login(email)


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def task_body(client_id, **overrides):
    body = {
        "title": "Bot de facturación",
        "client_id": client_id,
        "type": "bot",
        "category": 2,
        "start_date": "2026-11-23",
    }
    body.update(overrides)
    return {key: value for key, value in body.items() if value is not None}


def create_ok(api, client_id, **overrides):
    response = api.post("/tasks", json=task_body(client_id, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


def list_tasks(api, **params):
    response = api.get("/tasks", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def pause(api, task_id, **body):
    return api.post(f"/tasks/{task_id}/pause", json=body)


def resume(api, task_id, **body):
    return api.post(f"/tasks/{task_id}/resume", json=body)


def pause_ok(api, task_id, day=None):
    response = pause(api, task_id) if day is None else pause(api, task_id, date=day)
    assert response.status_code == 200, response.text
    return response.json()


def resume_ok(api, task_id, day=None):
    response = resume(api, task_id) if day is None else resume(api, task_id, date=day)
    assert response.status_code == 200, response.text
    return response.json()


def without_ids(pauses):
    """Las pausas sin su id (que no se puede predecir); comprueba que cada una lo trae."""
    assert all(isinstance(p["id"], int) for p in pauses)
    return [{key: value for key, value in p.items() if key != "id"} for p in pauses]


def entry(paused_on, resumed_on, business_days):
    return {"paused_on": paused_on, "resumed_on": resumed_on, "business_days": business_days}


def set_status(engine, task_id, status):
    with Session(engine) as db:
        task = db.get(Task, task_id)
        task.status = status
        # Una tarea Cerrada lleva siempre su fecha y su resultado de cierre (la base lo exige).
        task.closed_on = task.start_date if status == "closed" else None
        task.closed_outcome = "delivered" if status == "closed" else None
        db.commit()


def insert_task(engine, client_id, assignee_id, start, end, status="in_progress", category=1):
    with Session(engine) as db:
        task = Task(
            title="Insertada",
            client_id=client_id,
            assignee_id=assignee_id,
            created_by_id=assignee_id,
            type="bot",
            category=category,
            status=status,
            start_date=start,
            end_date=end,
            closed_on=start if status == "closed" else None,
            closed_outcome="delivered" if status == "closed" else None,
        )
        db.add(task)
        db.commit()
        return task.id


def insert_pauses(engine, task_id, *pauses):
    with Session(engine) as db:
        for paused_on, resumed_on in pauses:
            db.add(Pause(task_id=task_id, paused_on=paused_on, resumed_on=resumed_on))
        db.commit()


def pause_rows(engine, task_id):
    with Session(engine) as db:
        rows = db.scalars(select(Pause).where(Pause.task_id == task_id).order_by(Pause.id))
        return [(p.paused_on, p.resumed_on) for p in rows]


def audit_entries(engine, action):
    with Session(engine) as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id))
        return [
            {
                "user_id": r.user_id,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "detail": r.detail,
            }
            for r in rows
        ]


def snapshot(engine):
    """Todo lo que una operación rechazada no debe tocar: tareas, pausas y auditoría."""
    with Session(engine) as db:
        tasks = [
            (t.id, t.status, t.assignee_id, t.start_date, t.end_date, t.category, t.fix_days)
            for t in db.scalars(select(Task).order_by(Task.id))
        ]
        pauses = [
            (p.id, p.task_id, p.paused_on, p.resumed_on)
            for p in db.scalars(select(Pause).order_by(Pause.id))
        ]
        audits = db.scalar(select(func.count()).select_from(AuditLog))
    return tasks, pauses, audits


def assert_invariants(engine):
    """Invariantes 1 y 2 del contrato sobre todas las tareas de la base."""
    with Session(engine) as db:
        for task in db.scalars(select(Task)):
            opened = db.scalars(
                select(Pause).where(Pause.task_id == task.id, Pause.resumed_on.is_(None))
            ).all()
            assert (len(opened) == 1) == (task.status == "paused"), (task.id, task.status)
            assert len(opened) <= 1
            if task.status == "paused":
                assert task.end_date is None, task.id
            elif task.status in ("scheduled", "in_progress"):
                assert task.end_date is not None, task.id


def conflict_text(name, spanish_date):
    return f"{name} ya tiene 3 tareas activas el {spanish_date}."


def in_progress_task(fake_clock, login, cid, today="2026-11-26", email=DEV_EMAIL, **overrides):
    """Escenario base: devuelve el cliente HTTP del día `today` y la tarea ya En desarrollo."""
    api = at(fake_clock, login, today, email)
    task = create_ok(api, cid, **overrides)
    assert task["status"] == "in_progress", task
    return api, task


# --- Ejemplo del diseño y contador -------------------------------------------------------------


def test_design_example_category_2_pause_thursday_resume_next_monday(fake_clock, login, cid):
    api, task = in_progress_task(fake_clock, login, cid)
    assert task["end_date"] == "2026-11-30"
    assert task["pauses"] == []
    assert task["paused_business_days"] == 0

    # Jueves 26: pausa de hoy. Sin fecha, la pausa es hoy y cuenta ese día.
    paused = pause_ok(api, task["id"])
    assert paused["status"] == "paused"
    assert paused["end_date"] is None
    assert without_ids(paused["pauses"]) == [entry("2026-11-26", None, 1)]
    assert paused["paused_business_days"] == 1

    # Lunes 30: la pausa abierta cuenta jueves, viernes y lunes.
    api = at(fake_clock, login, "2026-11-30")
    listed = list_tasks(api)[0]
    assert without_ids(listed["pauses"]) == [entry("2026-11-26", None, 3)]
    assert listed["paused_business_days"] == 3

    # Retoma el lunes 30: la pausa cerrada son jueves y viernes (2 días hábiles).
    # Trabaja 23, 24, 25 y, tras la pausa, 30, 1 y 2 de diciembre: termina el miércoles 2.
    resumed = resume_ok(api, task["id"])
    assert resumed["status"] == "in_progress"
    assert resumed["end_date"] == "2026-12-02"
    assert without_ids(resumed["pauses"]) == [entry("2026-11-26", "2026-11-30", 2)]
    assert resumed["paused_business_days"] == 2
    assert resumed["is_overdue"] is False


def test_the_open_pause_counts_until_today_inclusive(fake_clock, login, cid):
    api, task = in_progress_task(fake_clock, login, cid)
    pause_ok(api, task["id"])  # jueves 26
    expected = [
        ("2026-11-26", 1),  # el mismo jueves
        ("2026-11-27", 2),  # viernes
        ("2026-11-28", 2),  # sábado: no suma
        ("2026-11-29", 2),  # domingo: no suma
        ("2026-11-30", 3),  # lunes
        ("2026-12-01", 4),  # martes
    ]
    for day, days in expected:
        api = at(fake_clock, login, day)
        listed = list_tasks(api)[0]
        assert listed["status"] == "paused", day
        assert listed["end_date"] is None
        assert listed["pauses"][0]["business_days"] == days, day
        assert listed["paused_business_days"] == days, day


def test_several_repeated_pauses_add_up(fake_clock, login, cid, engine):
    # Categoría 3 (9 días) desde el lunes 23, creada el lunes 7 de diciembre: ya va atrasada.
    api, task = in_progress_task(fake_clock, login, cid, today="2026-12-07", category=3)
    assert task["end_date"] == "2026-12-03"
    assert task["is_overdue"] is True

    # Primera pausa del miércoles 25 al lunes 30: pausa 25, 26 y 27 (3 días hábiles).
    # Trabajó 23 y 24; tras la retoma, 30, 1, 2, 3, 4, 7 y 9 (el 8 es festivo): termina el 9.
    opened = pause_ok(api, task["id"], "2026-11-25")
    assert without_ids(opened["pauses"]) == [entry("2026-11-25", None, 9)]  # 25 al 7 de dic.
    first = resume_ok(api, task["id"], "2026-11-30")
    assert first["end_date"] == "2026-12-09"
    assert first["is_overdue"] is False
    assert first["paused_business_days"] == 3

    # Segunda pausa del 2 al 4 de diciembre (2 y 3). Fin: 23, 24, 30, 1, 4, 7, 9, 10 y 11.
    second_open = pause_ok(api, task["id"], "2026-12-02")
    assert second_open["end_date"] is None
    assert second_open["paused_business_days"] == 3 + 4  # abierta: 2, 3, 4 y 7 de diciembre
    second = resume_ok(api, task["id"], "2026-12-04")
    assert second["end_date"] == "2026-12-11"
    assert without_ids(second["pauses"]) == [
        entry("2026-11-25", "2026-11-30", 3),
        entry("2026-12-02", "2026-12-04", 2),
    ]
    assert second["paused_business_days"] == 5

    # Tercera pausa abierta hoy (lunes 7): suma 1 día.
    third = pause_ok(api, task["id"])
    assert without_ids(third["pauses"])[-1] == entry("2026-12-07", None, 1)
    assert third["paused_business_days"] == 6
    assert third["end_date"] is None
    listed = list_tasks(api)[0]
    assert [p["paused_on"] for p in listed["pauses"]] == ["2026-11-25", "2026-12-02", "2026-12-07"]
    assert listed["paused_business_days"] == 6
    assert_invariants(engine)


@pytest.mark.parametrize(
    ("paused_on", "resumed_on"),
    [("2026-12-05", "2026-12-07"), ("2026-12-08", "2026-12-09")],
    ids=["weekend", "holiday"],
)
def test_a_pause_over_a_weekend_or_holiday_consumes_no_days(
    fake_clock, login, cid, paused_on, resumed_on
):
    # Categoría 2 desde el martes 1 de diciembre termina el miércoles 9: 1, 2, 3, 4, 7 y 9.
    api, task = in_progress_task(
        fake_clock, login, cid, today="2026-12-09", start_date="2026-12-01"
    )
    assert task["end_date"] == "2026-12-09"
    pause_ok(api, task["id"], paused_on)
    resumed = resume_ok(api, task["id"], resumed_on)
    assert resumed["end_date"] == "2026-12-09"
    assert without_ids(resumed["pauses"]) == [entry(paused_on, resumed_on, 0)]
    assert resumed["paused_business_days"] == 0


# --- Fechas por defecto y formatos -------------------------------------------------------------


@pytest.mark.parametrize("variant", ["no-body", "empty-object", "null-date"])
def test_without_a_date_the_pause_and_the_resume_are_today(fake_clock, login, cid, variant):
    api, task = in_progress_task(fake_clock, login, cid)
    url = f"/tasks/{task['id']}/pause"
    if variant == "no-body":
        response = api.post(url)
    elif variant == "empty-object":
        response = api.post(url, json={})
    else:
        response = api.post(url, json={"date": None})
    assert response.status_code == 200, response.text
    assert response.json()["pauses"][0]["paused_on"] == "2026-11-26"

    api = at(fake_clock, login, "2026-11-27")
    url = f"/tasks/{task['id']}/resume"
    if variant == "no-body":
        response = api.post(url)
    elif variant == "empty-object":
        response = api.post(url, json={})
    else:
        response = api.post(url, json={"date": None})
    assert response.status_code == 200, response.text
    assert response.json()["pauses"][0]["resumed_on"] == "2026-11-27"


BAD_DATES = [
    "2026-11-24T00:00:00",
    946684800,
    "pronto",
    "1999-12-31",
    "2101-01-01",
    "2026-02-30",
]


@pytest.mark.parametrize("bad", BAD_DATES, ids=[str(d) for d in BAD_DATES])
def test_the_date_is_validated_like_start_date(fake_clock, login, cid, engine, bad):
    api, task = in_progress_task(fake_clock, login, cid)
    before = snapshot(engine)
    assert pause(api, task["id"], date=bad).status_code == 422
    assert snapshot(engine) == before
    pause_ok(api, task["id"], "2026-11-24")
    before = snapshot(engine)
    assert resume(api, task["id"], date=bad).status_code == 422
    assert snapshot(engine) == before


def test_unknown_fields_in_the_body_are_rejected(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    before = snapshot(engine)
    assert pause(api, task["id"], date="2026-11-24", motivo="descanso").status_code == 422
    assert snapshot(engine) == before
    pause_ok(api, task["id"], "2026-11-24")
    before = snapshot(engine)
    assert resume(api, task["id"], note="x").status_code == 422
    assert snapshot(engine) == before


# --- Reglas de fecha de la pausa ---------------------------------------------------------------


def test_a_future_pause_date_is_rejected(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = pause(api, task["id"], date="2026-11-27")
    assert response.status_code == 422
    assert response.json()["detail"] == MSG_PAUSE_FUTURE
    assert snapshot(engine) == before


def test_a_past_pause_date_is_accepted(fake_clock, login, cid):
    api, task = in_progress_task(fake_clock, login, cid)
    paused = pause_ok(api, task["id"], "2026-11-24")
    # Del martes 24 al jueves 26 inclusive son 3 días hábiles.
    assert without_ids(paused["pauses"]) == [entry("2026-11-24", None, 3)]


def test_a_pause_before_the_start_is_rejected(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    before = snapshot(engine)
    response = pause(api, task["id"], date="2026-11-20")
    assert response.status_code == 422
    assert response.json()["detail"] == MSG_PAUSE_BEFORE_START
    assert snapshot(engine) == before


def test_a_pause_on_the_start_day_is_accepted(fake_clock, login, cid):
    api, task = in_progress_task(fake_clock, login, cid)
    paused = pause_ok(api, task["id"], "2026-11-23")  # ese día queda sin trabajo
    assert without_ids(paused["pauses"]) == [entry("2026-11-23", None, 4)]  # 23, 24, 25 y 26
    resumed = resume_ok(api, task["id"], "2026-11-24")
    # Pausa el 23; trabaja 24, 25, 26, 27, 30 y 1 de diciembre.
    assert resumed["end_date"] == "2026-12-01"
    assert without_ids(resumed["pauses"]) == [entry("2026-11-23", "2026-11-24", 1)]


def test_a_new_pause_must_be_after_the_last_resume(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    pause_ok(api, task["id"], "2026-11-24")
    resumed = resume_ok(api, task["id"], "2026-11-25")
    # Trabaja 23, 25, 26, 27, 30 y 1 de diciembre.
    assert resumed["end_date"] == "2026-12-01"
    before = snapshot(engine)
    for day in ("2026-11-25", "2026-11-24"):  # igual a la retoma y anterior a ella
        response = pause(api, task["id"], date=day)
        assert response.status_code == 422, day
        assert response.json()["detail"] == MSG_PAUSE_AFTER_RESUME
    assert snapshot(engine) == before
    again = pause_ok(api, task["id"], "2026-11-26")
    assert [p["paused_on"] for p in again["pauses"]] == ["2026-11-24", "2026-11-26"]


# --- Reglas de fecha de la retoma --------------------------------------------------------------


def test_resume_date_rules(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    pause_ok(api, task["id"], "2026-11-24")
    before = snapshot(engine)
    future = resume(api, task["id"], date="2026-11-27")
    assert (future.status_code, future.json()["detail"]) == (422, MSG_RESUME_FUTURE)
    for day in ("2026-11-24", "2026-11-23"):  # igual a la pausa y anterior a ella
        response = resume(api, task["id"], date=day)
        assert response.status_code == 422, day
        assert response.json()["detail"] == MSG_RESUME_AFTER_PAUSE
    assert snapshot(engine) == before
    assert pause_rows(engine, task["id"]) == [(date(2026, 11, 24), None)]
    resumed = resume_ok(api, task["id"], "2026-11-25")
    # Pausa el 24; trabaja 23, 25, 26, 27, 30 y 1 de diciembre.
    assert resumed["end_date"] == "2026-12-01"


# --- Estados que no admiten la operación -------------------------------------------------------


@pytest.mark.parametrize("status", ["scheduled", "paused", "testing", "closed"])
def test_only_an_in_progress_task_can_be_paused(fake_clock, login, cid, engine, status):
    api = at(fake_clock, login, "2026-11-26")
    start = "2026-11-30" if status == "scheduled" else "2026-11-23"
    task = create_ok(api, cid, start_date=start)
    if status == "paused":
        pause_ok(api, task["id"], "2026-11-24")
    elif status != "scheduled":
        set_status(engine, task["id"], status)
    before = snapshot(engine)
    response = pause(api, task["id"], date="2026-11-25" if status != "scheduled" else None)
    assert response.status_code == 409
    assert response.json()["detail"] == MSG_ONLY_IN_PROGRESS
    assert snapshot(engine) == before


@pytest.mark.parametrize("status", ["in_progress", "scheduled", "testing", "closed"])
def test_only_a_paused_task_can_be_resumed(fake_clock, login, cid, engine, status):
    api = at(fake_clock, login, "2026-11-26")
    start = "2026-11-30" if status == "scheduled" else "2026-11-23"
    task = create_ok(api, cid, start_date=start)
    if status in ("testing", "closed"):
        set_status(engine, task["id"], status)
    before = snapshot(engine)
    response = resume(api, task["id"])
    assert response.status_code == 409
    assert response.json()["detail"] == MSG_NOT_PAUSED
    assert snapshot(engine) == before


def test_pausing_twice_is_a_conflict(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    pause_ok(api, task["id"], "2026-11-24")
    before = snapshot(engine)
    assert pause(api, task["id"], date="2026-11-25").status_code == 409
    assert snapshot(engine) == before
    assert len(pause_rows(engine, task["id"])) == 1


# --- Permisos ----------------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_anonymous_users_get_401(anonymous, action):
    assert anonymous.post(f"/tasks/1/{action}", json={}).status_code == 401


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_the_csrf_token_is_required(fake_clock, login, cid, engine, action):
    api, task = in_progress_task(fake_clock, login, cid)
    if action == "resume":
        pause_ok(api, task["id"], "2026-11-24")
    before = snapshot(engine)
    del api.headers["X-CSRF-Token"]
    response = api.post(f"/tasks/{task['id']}/{action}", json={})
    assert response.status_code == 403
    assert snapshot(engine) == before


def test_a_developer_cannot_pause_or_resume_the_task_of_someone_else(
    fake_clock, login, cid, engine, users
):
    admin_api = at(fake_clock, login, "2026-11-26", ADMIN_EMAIL)
    task = create_ok(admin_api, cid, assignee_id=users[DEV2_EMAIL])
    other = login(DEV_EMAIL)
    before = snapshot(engine)
    response = pause(other, task["id"], date="2026-11-24")
    assert (response.status_code, response.json()["detail"]) == (403, MSG_NOT_OWNER)
    assert snapshot(engine) == before

    pause_ok(admin_api, task["id"], "2026-11-24")
    before = snapshot(engine)
    response = resume(other, task["id"], date="2026-11-25")
    assert (response.status_code, response.json()["detail"]) == (403, MSG_NOT_OWNER)
    assert snapshot(engine) == before


def test_the_assignee_and_the_admin_can_pause_and_resume(fake_clock, login, cid, users):
    admin_api = at(fake_clock, login, "2026-11-26", ADMIN_EMAIL)
    mine = create_ok(admin_api, cid, assignee_id=users[DEV_EMAIL])
    theirs = create_ok(admin_api, cid, assignee_id=users[DEV2_EMAIL])
    owner = login(DEV_EMAIL)
    assert pause_ok(owner, mine["id"], "2026-11-24")["status"] == "paused"
    assert resume_ok(owner, mine["id"], "2026-11-25")["status"] == "in_progress"
    # El responsable de OTRA tarea no puede pausar la de su compañero; el administrador sí.
    forbidden = pause(owner, theirs["id"], date="2026-11-24")
    assert (forbidden.status_code, forbidden.json()["detail"]) == (403, MSG_NOT_OWNER)
    assert pause_ok(admin_api, theirs["id"], "2026-11-24")["status"] == "paused"
    assert resume_ok(admin_api, theirs["id"], "2026-11-25")["status"] == "in_progress"


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_a_missing_task_is_404_and_a_bad_id_is_422(fake_clock, login, cid, action):
    api = at(fake_clock, login, "2026-11-26")
    missing = api.post(f"/tasks/9999/{action}", json={})
    assert missing.status_code == 404
    assert missing.json() == {"detail": MSG_NOT_FOUND}
    for task_id in (0, -1, 2_147_483_648, 99_999_999_999_999_999_999):
        assert api.post(f"/tasks/{task_id}/{action}", json={}).status_code == 422, task_id


# --- Límite de 3 al retomar --------------------------------------------------------------------


def test_resuming_over_the_limit_is_a_conflict_and_leaves_everything_as_it_was(
    fake_clock, login, cid, engine, users
):
    api, paused_task = in_progress_task(fake_clock, login, cid)  # 23 al 30 de noviembre
    for _ in range(2):  # el viernes 27, lunes 30 y martes 1 de diciembre: ya son tres con ella
        create_ok(api, cid, start_date="2026-11-27", category=1)
    full = api.post("/tasks", json=task_body(cid, start_date="2026-11-27", category=1))
    assert full.status_code == 409  # la tarea sin pausar cuenta

    pause_ok(api, paused_task["id"], "2026-11-24")
    # Pausada, ya no ocupa cupo: la tercera sí cabe.
    third = create_ok(api, cid, start_date="2026-11-27", category=1)

    before = snapshot(engine)
    response = resume(api, paused_task["id"])  # hoy, jueves 26
    # Retoma el 26: trabaja 23, 26, 27, 30, 1 y 2 de diciembre. El viernes 27 ya hay tres más.
    assert response.status_code == 409
    body = response.json()
    assert body["conflict_day"] == "2026-11-27"
    assert body["detail"] == conflict_text("Desarrollador 1", "viernes 27 de noviembre de 2026")
    assert snapshot(engine) == before
    assert pause_rows(engine, paused_task["id"]) == [(date(2026, 11, 24), None)]
    only = [t for t in list_tasks(api) if t["id"] == paused_task["id"]][0]
    assert (only["status"], only["end_date"]) == ("paused", None)
    assert audit_entries(engine, "task.resumed") == []
    assert_invariants(engine)

    # Cuando una de las otras sale de los estados activos, la retoma cabe.
    set_status(engine, third["id"], "testing")
    resumed = resume_ok(api, paused_task["id"])
    assert (resumed["status"], resumed["end_date"]) == ("in_progress", "2026-12-02")
    assert_invariants(engine)


def test_a_paused_task_does_not_take_a_slot(fake_clock, login, cid):
    api, first = in_progress_task(fake_clock, login, cid)
    for _ in range(2):
        create_ok(api, cid)
    assert api.post("/tasks", json=task_body(cid)).status_code == 409
    pause_ok(api, first["id"], "2026-11-24")
    assert api.post("/tasks", json=task_body(cid)).status_code == 201


def test_resuming_with_the_end_in_the_past_leaves_the_task_overdue(fake_clock, login, cid):
    # Categoría 1 desde el 23 termina el 25; hoy es el martes 1 de diciembre.
    api, task = in_progress_task(fake_clock, login, cid, today="2026-12-01", category=1)
    assert task["end_date"] == "2026-11-25"
    pause_ok(api, task["id"], "2026-11-24")
    resumed = resume_ok(api, task["id"], "2026-11-26")
    # Pausa 24 y 25; trabaja 23, 26 y 27: el fin es el 27, antes de hoy.
    assert resumed["end_date"] == "2026-11-27"
    assert resumed["status"] == "in_progress"
    assert resumed["is_overdue"] is True
    assert resumed["paused_business_days"] == 2


# --- Campos nuevos en las respuestas -----------------------------------------------------------


def test_post_and_patch_return_the_pause_fields(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    created = create_ok(api, cid)
    assert (created["pauses"], created["paused_business_days"]) == ([], 0)
    patched = api.patch(f"/tasks/{created['id']}", json={"title": "Otro título"}).json()
    assert (patched["pauses"], patched["paused_business_days"]) == ([], 0)

    pause_ok(api, created["id"], "2026-11-24")
    patched = api.patch(f"/tasks/{created['id']}", json={"title": "Pausada y renombrada"}).json()
    assert without_ids(patched["pauses"]) == [entry("2026-11-24", None, 3)]
    assert patched["paused_business_days"] == 3


def test_list_returns_pauses_in_order_with_their_days(admin, cid, engine, users):
    with_closed = create_ok(admin, cid, start_date="2026-11-09", category=4)["id"]
    with_open = create_ok(admin, cid, start_date="2026-11-09", category=4)["id"]
    plain = create_ok(admin, cid, start_date="2026-11-09", category=4)["id"]
    # Se insertan en desorden: el listado las ordena por fecha de pausa.
    insert_pauses(
        engine,
        with_closed,
        (date(2026, 11, 12), date(2026, 11, 16)),  # 12 y 13
        (date(2026, 11, 10), date(2026, 11, 12)),  # 10 y 11
    )
    set_status(engine, with_open, "paused")
    insert_pauses(engine, with_open, (date(2026, 11, 12), None))  # 12 y 13 (el 16 es festivo)

    by_id = {t["id"]: t for t in list_tasks(admin, status=["in_progress", "paused"])}
    assert without_ids(by_id[with_closed]["pauses"]) == [
        entry("2026-11-10", "2026-11-12", 2),
        entry("2026-11-12", "2026-11-16", 2),
    ]
    ids = [p["id"] for p in by_id[with_closed]["pauses"]]
    assert ids == sorted(ids, reverse=True)  # el id menor es la pausa de fecha posterior
    assert by_id[with_closed]["paused_business_days"] == 4
    assert without_ids(by_id[with_open]["pauses"]) == [entry("2026-11-12", None, 2)]
    assert by_id[with_open]["paused_business_days"] == 2
    assert by_id[plain]["pauses"] == []
    assert by_id[plain]["paused_business_days"] == 0


def test_the_list_loads_all_pauses_with_one_query(admin, cid, engine, users):
    dev1 = users[DEV_EMAIL]
    counts = []
    for total in (2, 8):
        with Session(engine) as db:
            db.query(Pause).delete()
            db.query(Task).delete()
            db.commit()
        for _ in range(total):
            task_id = insert_task(
                engine, cid, dev1, date(2026, 11, 9), date(2026, 11, 13), status="in_progress"
            )
            insert_pauses(engine, task_id, (date(2026, 11, 10), date(2026, 11, 11)))
        statements = []

        def record(conn, cursor, statement, parameters, context, executemany, sink=statements):
            sink.append(statement.lower())

        event.listen(engine, "before_cursor_execute", record)
        try:
            tasks = list_tasks(admin)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert len(tasks) == total
        assert all(len(t["pauses"]) == 1 for t in tasks)
        counts.append(
            sum(1 for s in statements if s.lstrip().startswith("select") and "pauses" in s)
        )
    assert counts == [1, 1]


# --- Invariantes tras una secuencia de operaciones ---------------------------------------------


def test_invariants_hold_through_a_sequence_of_operations(fake_clock, login, cid, engine):
    # Hoy es el lunes 7 de diciembre. Categoría 2 desde el 23: termina el 30 de noviembre.
    api, task = in_progress_task(fake_clock, login, cid, today="2026-12-07")
    task_id = task["id"]
    assert_invariants(engine)

    pause_ok(api, task_id, "2026-11-24")
    assert_invariants(engine)
    # Pausa 24 y 25; trabaja 23, 26, 27, 30, 1 y 2 de diciembre.
    assert resume_ok(api, task_id, "2026-11-26")["end_date"] == "2026-12-02"
    assert_invariants(engine)

    pause_ok(api, task_id, "2026-11-30")
    assert_invariants(engine)
    # Pausa 30 y 1; trabaja 23, 26, 27, 2, 3 y 4 de diciembre.
    assert resume_ok(api, task_id, "2026-12-02")["end_date"] == "2026-12-04"
    assert_invariants(engine)

    # Categoría 3 (9 días) en curso: suma 7, 9 y 10 de diciembre (el 8 es festivo).
    patched = api.patch(f"/tasks/{task_id}", json={"category": 3})
    assert patched.status_code == 200, patched.text
    assert patched.json()["end_date"] == "2026-12-10"
    assert_invariants(engine)

    pause_ok(api, task_id)  # hoy, lunes 7
    assert_invariants(engine)
    # Pausada, cambia a categoría 4 (12 días) sin fin.
    patched = api.patch(f"/tasks/{task_id}", json={"category": 4})
    assert patched.status_code == 200, patched.text
    assert (patched.json()["status"], patched.json()["end_date"]) == ("paused", None)
    assert_invariants(engine)

    api = at(fake_clock, login, "2026-12-09")
    resumed = resume_ok(api, task_id)  # pausa el 7 y el 8 (festivo): 1 día hábil
    assert_invariants(engine)
    # Trabaja 23, 26, 27, 2, 3, 4, 9, 10, 11, 14, 15 y 16 de diciembre.
    assert resumed["end_date"] == "2026-12-16"
    assert resumed["development_days"] == 12
    assert resumed["paused_business_days"] == 2 + 2 + 1
    assert pause_rows(engine, task_id) == [
        (date(2026, 11, 24), date(2026, 11, 26)),
        (date(2026, 11, 30), date(2026, 12, 2)),
        (date(2026, 12, 7), date(2026, 12, 9)),
    ]


def test_rejected_operations_change_nothing_and_leave_no_audit(
    fake_clock, login, cid, engine, users
):
    api, running = in_progress_task(fake_clock, login, cid)
    stopped = create_ok(api, cid, start_date="2026-11-23")
    pause_ok(api, stopped["id"], "2026-11-24")
    other = login(DEV2_EMAIL)
    before = snapshot(engine)

    rejected = [
        (api, pause, running["id"], {"date": "2026-11-27"}, 422),  # futura
        (api, pause, running["id"], {"date": "2026-11-20"}, 422),  # antes del inicio
        (api, pause, stopped["id"], {"date": "2026-11-25"}, 409),  # ya pausada
        (api, resume, running["id"], {}, 409),  # no está pausada
        (api, resume, stopped["id"], {"date": "2026-11-27"}, 422),  # futura
        (api, resume, stopped["id"], {"date": "2026-11-24"}, 422),  # igual a la pausa
        (other, pause, running["id"], {}, 403),  # no es el responsable
        (other, resume, stopped["id"], {}, 403),
        (api, pause, 9999, {}, 404),
    ]
    for client, operation, task_id, body, expected in rejected:
        response = operation(client, task_id, **body)
        assert response.status_code == expected, (operation.__name__, task_id, body)
    assert snapshot(engine) == before
    assert len(audit_entries(engine, "task.paused")) == 1  # la de la preparación
    assert audit_entries(engine, "task.resumed") == []


# --- Pausada: cambiar la categoría y retomar ---------------------------------------------------


def test_a_category_changed_while_paused_is_used_when_resuming(fake_clock, login, cid):
    api, task = in_progress_task(fake_clock, login, cid)
    pause_ok(api, task["id"], "2026-11-24")
    patched = api.patch(f"/tasks/{task['id']}", json={"category": 3})
    assert patched.status_code == 200, patched.text
    assert (patched.json()["status"], patched.json()["end_date"]) == ("paused", None)
    assert patched.json()["development_days"] == 9
    resumed = resume_ok(api, task["id"])  # hoy, jueves 26
    # Pausa 24 y 25; trabaja 23, 26, 27, 30, 1, 2, 3, 4 y 7 de diciembre (9 días).
    assert resumed["end_date"] == "2026-12-07"
    assert resumed["development_days"] == 9
    assert resumed["status"] == "in_progress"


# --- Auditoría ---------------------------------------------------------------------------------


def test_pause_and_resume_are_audited(fake_clock, login, cid, engine, users):
    admin_api = at(fake_clock, login, "2026-11-26", ADMIN_EMAIL)
    task = create_ok(admin_api, cid, assignee_id=users[DEV_EMAIL])
    pause_ok(admin_api, task["id"], "2026-11-24")
    resume_ok(admin_api, task["id"], "2026-11-26")

    paused = audit_entries(engine, "task.paused")
    resumed = audit_entries(engine, "task.resumed")
    assert len(paused) == len(resumed) == 1
    assert paused[0]["user_id"] == users[ADMIN_EMAIL]
    assert (paused[0]["entity_type"], paused[0]["entity_id"]) == ("task", task["id"])
    assert paused[0]["detail"] == {"date": "2026-11-24", "previous_end_date": "2026-11-30"}
    assert resumed[0]["user_id"] == users[ADMIN_EMAIL]
    assert (resumed[0]["entity_type"], resumed[0]["entity_id"]) == ("task", task["id"])
    # Pausa 24 y 25; trabaja 23, 26, 27, 30, 1 y 2 de diciembre.
    assert resumed[0]["detail"] == {
        "date": "2026-11-26",
        "end_date": "2026-12-02",
        "paused_business_days": 2,
    }
    text = str(paused + resumed).lower()
    for forbidden in ("password", "token", "secret", "hash", "csrf"):
        assert forbidden not in text, forbidden


def test_the_audit_is_visible_to_the_admin_through_the_api(fake_clock, login, cid):
    api, task = in_progress_task(fake_clock, login, cid)
    pause_ok(api, task["id"], "2026-11-24")
    admin_api = login(ADMIN_EMAIL)
    rows = admin_api.get("/audit", params={"action": "task.paused"}).json()
    assert [(r["entity_type"], r["entity_id"]) for r in rows] == [("task", task["id"])]
    assert rows[0]["detail"]["date"] == "2026-11-24"


# =================================================================================================
# Segunda ronda de pruebas (revisión de H4)
# =================================================================================================

RANGE_MESSAGE = "La fecha debe estar entre 2000-01-01 y 2100-12-31."
MSG_MAX_PAUSES = "La tarea ya tiene el máximo de 100 pausas."
MSG_ALREADY_PAUSED = "La tarea ya está pausada."
MSG_BAD_ASSIGNEE = "El responsable debe ser un desarrollador activo."

_CO = holidays.country_holidays("CO", years=range(1999, 2102))


def ref_is_business(day):
    """Referencia ingenua: lunes a viernes que no es festivo de Colombia."""
    return day.weekday() < 5 and day not in _CO


def ref_business_days(first, last):
    """Días hábiles de `first` a `last` ambos inclusive."""
    total, day = 0, first
    while day <= last:
        total += ref_is_business(day)
        day += timedelta(days=1)
    return total


def ref_end_date(start, days, pauses):
    """Referencia ingenua del fin, día por día; cada pausa cubre [paused_on, resumed_on)."""
    day, worked = start, 0
    while True:
        paused = any(p <= day < (r or date.max) for p, r in pauses)
        if ref_is_business(day) and not paused:
            worked += 1
            if worked == days:
                return day
        day += timedelta(days=1)


def leave_active(engine, task_id, status):
    """Saca una tarea de Programada/En desarrollo directamente en la base."""
    with Session(engine) as db:
        task = db.get(Task, task_id)
        task.status = status
        task.closed_on = task.start_date if status == "closed" else None
        task.closed_outcome = "delivered" if status == "closed" else None
        if status == "paused":
            task.end_date = None
            db.add(Pause(task_id=task_id, paused_on=date(2026, 12, 1), resumed_on=None))
        db.commit()


# --- A. Pausas muy antiguas --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "paused_on"),
    [("2006-11-23", "2006-11-24"), ("2000-01-03", "2000-01-04")],
    ids=["twenty-years-ago", "year-2000"],
)
def test_a_very_old_pause_does_not_break_the_server(
    fake_clock, login, cid, engine, start, paused_on
):
    api = at(fake_clock, login, "2026-11-20")
    task = api.post(
        "/tasks", json=task_body(cid, type="fix", category=None, fix_days=50, start_date=start)
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["id"]

    paused = pause(api, task_id, date=paused_on)
    assert paused.status_code == 200, paused.text
    expected = ref_business_days(date.fromisoformat(paused_on), date(2026, 11, 20))
    assert paused.json()["pauses"][0]["business_days"] == expected
    assert paused.json()["paused_business_days"] == expected

    for email in (ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL):
        listing = at(fake_clock, login, "2026-11-20", email).get("/tasks")
        assert listing.status_code == 200, (email, listing.text)
        item = [t for t in listing.json() if t["id"] == task_id][0]
        assert item["pauses"][0]["business_days"] == expected
        assert item["paused_business_days"] == expected

    api = at(fake_clock, login, "2026-11-20")
    before = snapshot(engine)
    resumed = resume(api, task_id, date="2026-11-19")
    assert resumed.status_code in (200, 422), resumed.text  # nunca 500
    if resumed.status_code == 200:
        pauses = [(date.fromisoformat(paused_on), date(2026, 11, 19))]
        assert (
            resumed.json()["end_date"]
            == ref_end_date(date.fromisoformat(start), 50, pauses).isoformat()
        )
    else:
        assert snapshot(engine) == before  # rechazada: sigue pausada, sin cambios


# --- B. Tope de 100 pausas ---------------------------------------------------------------------


def long_history_task(fake_clock, login, cid, engine, pauses):
    """Un Fix largo En desarrollo con `pauses` pausas cerradas de un día, ya insertadas."""
    api = at(fake_clock, login, "2026-11-20")
    task = create_ok(api, cid, type="fix", category=None, fix_days=3000, start_date="2026-01-05")
    first = date(2026, 1, 12)
    insert_pauses(
        engine,
        task["id"],
        *[
            (first + timedelta(days=3 * k), first + timedelta(days=3 * k + 1))
            for k in range(pauses)
        ],
    )
    return api, task["id"]


def test_the_101st_pause_is_rejected(fake_clock, login, cid, engine):
    api, task_id = long_history_task(fake_clock, login, cid, engine, 100)
    before = snapshot(engine)
    response = pause(api, task_id)
    assert response.status_code == 409
    assert response.json()["detail"] == MSG_MAX_PAUSES
    assert snapshot(engine) == before
    assert audit_entries(engine, "task.paused") == []


def test_the_100th_pause_is_accepted(fake_clock, login, cid, engine):
    api, task_id = long_history_task(fake_clock, login, cid, engine, 99)
    paused = pause_ok(api, task_id)
    assert paused["status"] == "paused"
    assert len(paused["pauses"]) == 100
    assert len(pause_rows(engine, task_id)) == 100


# --- C. Las atrasadas ocupan cupo también en días futuros --------------------------------------

LEFT = ["testing", "paused", "closed"]


def three_scheduled(api, cid):
    return [create_ok(api, cid, start_date="2026-12-09", category=1)["id"] for _ in range(3)]


DEC_9 = "miércoles 9 de diciembre de 2026"


@pytest.mark.parametrize("status", LEFT)
def test_resuming_into_an_overdue_end_still_checks_future_days(
    fake_clock, login, cid, engine, status
):
    api = at(fake_clock, login, "2026-12-01")
    # Y (categoría 1) del 17 al 19 de noviembre, pausada el 18; hoy es el 1 de diciembre.
    overdue = create_ok(api, cid, start_date="2026-11-17", category=1)
    pause_ok(api, overdue["id"], "2026-11-18")
    three = three_scheduled(api, cid)

    before = snapshot(engine)
    response = resume(api, overdue["id"], date="2026-11-24")
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-12-09"
    assert response.json()["detail"] == conflict_text("Desarrollador 1", DEC_9)
    assert snapshot(engine) == before
    assert pause_rows(engine, overdue["id"]) == [(date(2026, 11, 18), None)]
    assert audit_entries(engine, "task.resumed") == []

    leave_active(engine, three[0], status)
    resumed = resume_ok(api, overdue["id"], "2026-11-24")
    # Trabaja el 17; pausa 18, 19, 20 y 23; el 24 y el 25 completan los tres días: fin el 25.
    assert resumed["end_date"] == "2026-11-25"
    assert resumed["is_overdue"] is True


@pytest.mark.parametrize("status", LEFT)
def test_creating_an_overdue_task_still_checks_future_days(fake_clock, login, cid, engine, status):
    api = at(fake_clock, login, "2026-12-01")
    three = three_scheduled(api, cid)
    before = snapshot(engine)
    response = api.post("/tasks", json=task_body(cid, start_date="2026-11-17", category=1))
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-12-09"
    assert snapshot(engine) == before

    leave_active(engine, three[0], status)
    created = api.post("/tasks", json=task_body(cid, start_date="2026-11-17", category=1))
    assert created.status_code == 201, created.text
    assert created.json()["is_overdue"] is True


@pytest.mark.parametrize("status", LEFT)
def test_lowering_the_category_into_overdue_still_checks_future_days(
    fake_clock, login, cid, engine, status
):
    api = at(fake_clock, login, "2026-12-01")
    # Categoría 4 desde el 17 de noviembre termina el 2 de diciembre: aún no está atrasada.
    worked = create_ok(api, cid, start_date="2026-11-17", category=4)
    assert worked["end_date"] == "2026-12-02"
    three = three_scheduled(api, cid)
    before = snapshot(engine)
    response = api.patch(f"/tasks/{worked['id']}", json={"category": 1})
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-12-09"
    assert snapshot(engine) == before

    leave_active(engine, three[0], status)
    lowered = api.patch(f"/tasks/{worked['id']}", json={"category": 1})
    assert lowered.status_code == 200, lowered.text
    assert (lowered.json()["end_date"], lowered.json()["is_overdue"]) == ("2026-11-19", True)


# --- D. Promoción perezosa ---------------------------------------------------------------------


def test_a_task_whose_start_day_arrived_can_be_paused_without_listing_first(
    fake_clock, login, cid, engine
):
    api = at(fake_clock, login, "2026-11-26")
    task = create_ok(api, cid, start_date="2026-11-27")
    assert task["status"] == "scheduled"
    api = at(fake_clock, login, "2026-11-27")  # llegó el día de inicio; nadie llamó a GET /tasks
    assert db_status(engine, task["id"]) == "scheduled"
    paused = pause(api, task["id"])
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    assert paused.json()["pauses"][0]["paused_on"] == "2026-11-27"
    assert_invariants(engine)


def test_a_patch_that_keeps_the_state_works_on_a_task_that_started_today(
    fake_clock, login, cid, engine
):
    api = at(fake_clock, login, "2026-11-26")
    task = create_ok(api, cid, start_date="2026-11-27")
    api = at(fake_clock, login, "2026-11-27")
    response = api.patch(f"/tasks/{task['id']}", json={"title": "Renombrada"})
    assert response.status_code == 200, response.text
    assert response.json()["title"] == "Renombrada"
    assert list_tasks(api)[0]["status"] == "in_progress"
    assert_invariants(engine)


def db_status(engine, task_id):
    with Session(engine) as db:
        return db.get(Task, task_id).status


# --- E. Responsable desactivado ----------------------------------------------------------------


def test_resuming_with_a_deactivated_assignee_is_422_but_pausing_is_allowed(
    fake_clock, login, cid, engine, users
):
    api = at(fake_clock, login, "2026-11-26")
    stopped = create_ok(api, cid)
    running = create_ok(api, cid)
    pause_ok(api, stopped["id"], "2026-11-24")
    admin_api = at(fake_clock, login, "2026-11-26", ADMIN_EMAIL)
    deactivated = admin_api.patch(f"/users/{users[DEV_EMAIL]}", json={"is_active": False})
    assert deactivated.status_code == 200, deactivated.text

    before = snapshot(engine)
    response = resume(admin_api, stopped["id"], date="2026-11-25")
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == MSG_BAD_ASSIGNEE
    assert snapshot(engine) == before
    assert pause_rows(engine, stopped["id"]) == [(date(2026, 11, 24), None)]
    assert audit_entries(engine, "task.resumed") == []

    # Pausar sigue permitido: libera cupo y no necesita un responsable activo.
    assert pause_ok(admin_api, running["id"], "2026-11-24")["status"] == "paused"


# --- G. Fechas fuera de rango ------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["9999-12-31", "1999-12-31"])
def test_out_of_range_dates_have_a_specific_message(fake_clock, login, cid, engine, bad):
    api, task = in_progress_task(fake_clock, login, cid)
    response = pause(api, task["id"], date=bad)
    assert (response.status_code, response.json()["detail"]) == (422, RANGE_MESSAGE)
    pause_ok(api, task["id"], "2026-11-24")
    before = snapshot(engine)
    response = resume(api, task["id"], date=bad)
    assert (response.status_code, response.json()["detail"]) == (422, RANGE_MESSAGE)
    assert snapshot(engine) == before


# --- H. Huecos de la revisión ------------------------------------------------------------------


def test_pausing_with_an_inconsistent_open_pause_is_a_conflict(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    # Estado que la API no produce: En desarrollo pero con una pausa abierta.
    insert_pauses(engine, task["id"], (date(2026, 11, 24), None))
    before = snapshot(engine)
    response = pause(api, task["id"], date="2026-11-26")
    assert response.status_code == 409
    assert response.json()["detail"] == MSG_ALREADY_PAUSED
    assert snapshot(engine) == before
    assert audit_entries(engine, "task.paused") == []


def test_resuming_a_paused_task_without_an_open_pause_is_a_conflict(fake_clock, login, cid, engine):
    api, task = in_progress_task(fake_clock, login, cid)
    with Session(engine) as db:  # Pausada sin pausa abierta: tampoco la produce la API
        row = db.get(Task, task["id"])
        row.status, row.end_date = "paused", None
        db.commit()
    before = snapshot(engine)
    response = resume(api, task["id"], date="2026-11-25")
    assert response.status_code == 409
    assert response.json()["detail"] == MSG_NOT_PAUSED
    assert snapshot(engine) == before


def test_a_pause_that_crosses_new_year(fake_clock, login, cid):
    # Categoría 2 desde el lunes 28 de diciembre termina el 5 de enero (el 1 es festivo).
    api = at(fake_clock, login, "2027-01-13")
    task = create_ok(api, cid, start_date="2026-12-28")
    assert task["end_date"] == "2027-01-05"
    opened = pause_ok(api, task["id"], "2026-12-31")
    # Del 31 de diciembre al 13 de enero: 31, 4, 5, 6, 7, 8, 12 y 13 (festivos el 1 y el 11).
    assert opened["pauses"][0]["business_days"] == 8
    resumed = resume_ok(api, task["id"], "2027-01-12")
    # Trabaja 28, 29 y 30; pausa 31, 4 a 8 (6 días hábiles); retoma el 12, 13 y 14.
    assert without_ids(resumed["pauses"]) == [entry("2026-12-31", "2027-01-12", 6)]
    assert resumed["end_date"] == "2027-01-14"
    assert resumed["is_overdue"] is False
    assert resumed["paused_business_days"] == 6


def test_resuming_on_a_holiday(fake_clock, login, cid):
    # Hoy es el lunes festivo 2026-11-16. Categoría 2 desde el lunes 9 termina el 17.
    api = at(fake_clock, login, "2026-11-16")
    task = create_ok(api, cid, start_date="2026-11-09")
    assert task["end_date"] == "2026-11-17"
    pause_ok(api, task["id"], "2026-11-10")
    resumed = resume_ok(api, task["id"], "2026-11-16")
    # Trabaja el 9; pausa 10, 11, 12 y 13 (4 días hábiles); el festivo 16 no se trabaja:
    # 17, 18, 19, 20 y 23 completan los seis días.
    assert without_ids(resumed["pauses"]) == [entry("2026-11-10", "2026-11-16", 4)]
    assert resumed["end_date"] == "2026-11-23"


def test_pausing_after_the_end_does_not_move_the_end(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-12-01")
    task = create_ok(api, cid, start_date="2026-11-17", category=1)
    assert (task["end_date"], task["is_overdue"]) == ("2026-11-19", True)
    pause_ok(api, task["id"], "2026-11-23")
    resumed = resume_ok(api, task["id"], "2026-11-26")
    assert resumed["end_date"] == "2026-11-19"
    assert resumed["is_overdue"] is True
    assert without_ids(resumed["pauses"]) == [entry("2026-11-23", "2026-11-26", 3)]
    assert resumed["paused_business_days"] == 3


def test_reassigning_a_paused_task_moves_the_limit_check_to_the_new_assignee(
    fake_clock, login, cid, engine, users
):
    api, task = in_progress_task(fake_clock, login, cid)
    pause_ok(api, task["id"], "2026-11-24")
    admin_api = login(ADMIN_EMAIL)
    others = [
        create_ok(
            admin_api, cid, assignee_id=users[DEV2_EMAIL], start_date="2026-11-27", category=1
        )
        for _ in range(3)
    ]
    moved = admin_api.patch(f"/tasks/{task['id']}", json={"assignee_id": users[DEV2_EMAIL]})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["status"], moved.json()["end_date"]) == ("paused", None)

    before = snapshot(engine)
    response = resume(admin_api, task["id"])
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-11-27"
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 2", "viernes 27 de noviembre de 2026"
    )
    assert snapshot(engine) == before
    # El antiguo responsable ya no puede retomarla.
    old_owner = login(DEV_EMAIL)
    forbidden = resume(old_owner, task["id"])
    assert (forbidden.status_code, forbidden.json()["detail"]) == (403, MSG_NOT_OWNER)

    set_status(engine, others[0]["id"], "testing")
    resumed = resume_ok(admin_api, task["id"])
    assert (resumed["assignee"]["id"], resumed["status"]) == (users[DEV2_EMAIL], "in_progress")
    assert resumed["end_date"] == "2026-12-02"
    assert_invariants(engine)


# --- Documentación OpenAPI ---------------------------------------------------------------------


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_openapi_declares_the_error_responses(anonymous, action):
    response = anonymous.get("/openapi.json")
    assert response.status_code == 200
    operation = response.json()["paths"][f"/tasks/{{task_id}}/{action}"]["post"]
    assert {"200", "403", "404", "409", "422"} <= set(operation["responses"])
