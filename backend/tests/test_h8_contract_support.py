"""Ayudantes de las pruebas de contrato de H8 (cambio manual de estado, solo el líder).

Escritas desde `h8-contract.md`, sin mirar la implementación. Este módulo no tiene pruebas: lo
importan `test_h8_contract_transitions.py`, `..._validation.py`, `..._concurrency.py` y
`..._views.py`.

Calendario (Colombia) que usan todas, calculado a mano:

- Noviembre 2026: lun 9, mar 10, mié 11, jue 12, vie 13, (sáb 14, dom 15), lun 16 FESTIVO,
  mar 17, mié 18, jue 19, vie 20, (sáb 21, dom 22), lun 23, mar 24, mié 25, jue 26, vie 27.
- Diciembre 2026: mar 1 ... vie 4, lun 7, mar 8 FESTIVO, mié 9.
- Escenarios base (creados el viernes 2026-11-13 por el desarrollador 1):
  * Programada: categoría 1 (3 días) con inicio el martes 17 -> fin el jueves 19.
  * En desarrollo: categoría 2 (6 días) con inicio el lunes 9 -> trabaja 9, 10, 11, 12, 13 y 17,
    fin el martes 2026-11-17.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Pause, Task, TestRun, User
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_gantt_api import gantt, row_of
from tests.test_tasks_pauses_api import (
    at,
    audit_entries,
    create_ok,
    pause_ok,
    ref_is_business,
)
from tests.test_testing_api import result_ok, send_ok

OMIT = object()  # «no mandar el campo»
REASON = "El líder lo decidió en la reunión"

ES = {
    "scheduled": "Programada",
    "in_progress": "En desarrollo",
    "paused": "Pausada",
    "testing": "En pruebas",
    "closed": "Cerrada",
}
STATES = list(ES)

MSG_NOT_FOUND = "Tarea no encontrada."
MSG_LEADER_ONLY = "Solo el líder puede cambiar el estado a mano."
MSG_FUTURE = "La fecha no puede ser futura."
MSG_DAYS_REQUIRED = "Los días son obligatorios al reabrir una tarea cerrada."
MSG_DAYS_ONLY_REOPEN = "Los días solo se indican al reabrir una tarea cerrada."
MSG_BEFORE_ENTRY = "La fecha no puede ser anterior al ingreso a pruebas."
MSG_REOPEN_BEFORE_RESULT = (
    "La fecha de reapertura no puede ser anterior al último resultado de prueba."
)
MSG_NOT_DEVELOPER = "El responsable debe ser un desarrollador activo."
MSG_SEND_BEFORE_START = "La fecha de ingreso a pruebas no puede ser anterior al inicio de la tarea."
MSG_SEND_BEFORE_RESUME = "La fecha de ingreso a pruebas no puede ser anterior a la última retoma."
MSG_RESULT_OWNER = "Solo el responsable puede registrar el resultado de la prueba."
MSG_TOO_MANY_TESTS = "La tarea ya tiene el máximo de 50 pruebas."
RANGE_MESSAGE = "La fecha debe estar entre 2000-01-01 y 2100-12-31."


def msg_transition(current: str, target: str) -> str:
    return f"No se puede pasar de {ES[current]} a {ES[target]}."


def msg_not_a_business_day(spanish_date: str) -> str:
    return (
        f"Hoy no es día hábil: la tarea empezaría el {spanish_date}. "
        "Usa Editar para cambiar el inicio."
    )


def d(text: str) -> date:
    return date.fromisoformat(text)


# --- Llamadas ----------------------------------------------------------------------------------


def change(api, task_id, to, reason=REASON, **body):
    """POST /tasks/{id}/set-status; `to`/`reason` y cualquier campo en `OMIT` no se mandan."""
    payload = {"to": to, "reason": reason, **body}
    payload = {key: value for key, value in payload.items() if value is not OMIT}
    return api.post(f"/tasks/{task_id}/set-status", json=payload)


def change_ok(api, task_id, to, reason=REASON, **body):
    response = change(api, task_id, to, reason, **body)
    assert response.status_code == 200, response.text
    return response.json()


def assert_rejected(response, status, message=None):
    assert response.status_code == status, (response.status_code, response.text)
    if message is not None:
        assert response.json()["detail"] == message, response.text


def clients_at(fake_clock, login, day):
    """Fija el reloj en `day` (09:00 UTC) y devuelve (desarrollador 1, líder) con sesión nueva."""
    owner = at(fake_clock, login, day, DEV_EMAIL)
    return owner, login(ADMIN_EMAIL)


def leader_at(fake_clock, login, day):
    """Como `clients_at`, pero solo el líder (por si el responsable ya no puede iniciar sesión)."""
    return at(fake_clock, login, day, ADMIN_EMAIL)


def listing_of(api, task_id):
    for params in ({}, {"status": "closed"}):
        response = api.get("/tasks", params=params)
        assert response.status_code == 200, response.text
        for item in response.json():
            if item["id"] == task_id:
                return item
    return None


def assert_matches_listing(api, body):
    """La respuesta del cambio es la misma vista de tarea que devuelve el listado."""
    assert listing_of(api, body["id"]) == body


def gantt_ids(api, user_id):
    return {task["id"] for task in row_of(gantt(api), user_id)["tasks"]}


def board_ids(api):
    response = api.get("/testing")
    assert response.status_code == 200, response.text
    return [item["task"]["id"] for item in response.json()]


def stripped_tests(task):
    """`tests` sin los campos que no se pueden predecir (id) ni afectan (previous_cycle)."""
    assert all(isinstance(t["id"], int) for t in task["tests"])
    return [
        {k: v for k, v in t.items() if k not in ("id", "previous_cycle")} for t in task["tests"]
    ]


def run_entry(entered_on, resolved_on, result, correction_days, business_days):
    return {
        "entered_on": entered_on,
        "resolved_on": resolved_on,
        "result": result,
        "correction_days": correction_days,
        "business_days": business_days,
    }


# --- Base de datos -----------------------------------------------------------------------------


def runs_full(engine, task_id):
    with Session(engine) as db:
        rows = db.scalars(select(TestRun).where(TestRun.task_id == task_id).order_by(TestRun.id))
        return [
            {
                "id": r.id,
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


def db_pauses(engine, task_id):
    with Session(engine) as db:
        rows = db.scalars(select(Pause).where(Pause.task_id == task_id).order_by(Pause.id))
        return [(p.paused_on, p.resumed_on) for p in rows]


def db_task(engine, task_id):
    with Session(engine) as db:
        task = db.get(Task, task_id)
        return {
            "status": task.status,
            "type": task.type,
            "category": task.category,
            "fix_days": task.fix_days,
            "start_date": task.start_date,
            "end_date": task.end_date,
            "assignee_id": task.assignee_id,
        }


def state(engine):
    """Todo lo que una operación rechazada no debe tocar: tareas, pausas, pruebas y auditoría."""
    with Session(engine) as db:
        tasks = [
            (
                t.id,
                t.title,
                t.status,
                t.assignee_id,
                t.type,
                t.category,
                t.fix_days,
                t.start_date,
                t.end_date,
                t.priority,
            )
            for t in db.scalars(select(Task).order_by(Task.id))
        ]
        pauses = [
            (p.id, p.task_id, p.paused_on, p.resumed_on)
            for p in db.scalars(select(Pause).order_by(Pause.id))
        ]
        runs = [
            (
                r.id,
                r.task_id,
                r.entered_on,
                r.result,
                r.resolved_on,
                r.correction_days,
                r.registered_by_id,
                r.registered_at,
                r.previous_cycle,
            )
            for r in db.scalars(select(TestRun).order_by(TestRun.id))
        ]
        audits = [(a.id, a.action) for a in db.scalars(select(AuditLog).order_by(AuditLog.id))]
    return tasks, pauses, runs, audits


def deactivate(engine, user_id):
    with Session(engine) as db:
        db.get(User, user_id).is_active = False
        db.commit()


def status_changes(engine):
    return audit_entries(engine, "task.status_changed")


FORBIDDEN_KEY_PARTS = ("password", "token", "secret", "hash")


def all_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from all_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_keys(item)


def assert_audit(
    engine, task_id, actor_id, current, target, day, reason=REASON, changed=(), extra=(), index=-1
):
    """Comprueba la fila `task.status_changed` (la última por omisión) y devuelve su detalle."""
    rows = [r for r in status_changes(engine) if r["entity_id"] == task_id]
    assert rows, "no hay auditoría task.status_changed"
    row = rows[index]
    assert row["user_id"] == actor_id
    assert row["entity_type"] == "task"
    detail = row["detail"]
    assert detail["from"] == current, detail
    assert detail["to"] == target, detail
    assert detail["reason"] == reason, detail
    assert detail["date"] == day, detail
    assert isinstance(detail["changes"], dict), detail
    for field in changed:
        assert field in detail["changes"], (field, detail["changes"])
    for key in extra:
        assert key in detail, (key, detail)
    for key in all_keys(detail):
        assert not any(part in key.lower() for part in FORBIDDEN_KEY_PARTS), key
    return detail


# --- Referencias ingenuas ----------------------------------------------------------------------


def ref_business_days_between(first: date, last: date) -> int:
    total, day = 0, first
    while day <= last:
        total += ref_is_business(day)
        day += timedelta(days=1)
    return total


def ref_end(start: date, days: int) -> date:
    """Día hábil número `days` contando `start` (ya ajustado) como el 1."""
    day, worked = start, 0
    while True:
        if ref_is_business(day):
            worked += 1
            if worked == days:
                return day
        day += timedelta(days=1)


def assert_never_more_than_three_active(engine, from_day: date):
    """Ningún responsable tiene más de 3 tareas activas en un día hábil desde `from_day`."""
    per_day: dict[tuple[int, date], int] = {}
    with Session(engine) as db:
        for task in db.scalars(select(Task).where(Task.status.in_(("scheduled", "in_progress")))):
            closed = [
                (p.paused_on, p.resumed_on)
                for p in db.scalars(select(Pause).where(Pause.task_id == task.id))
                if p.resumed_on is not None
            ]
            assert task.end_date is not None, task.id
            day = task.start_date
            while day <= task.end_date:
                paused = any(a <= day < b for a, b in closed)
                if ref_is_business(day) and not paused and day >= from_day:
                    key = (task.assignee_id, day)
                    per_day[key] = per_day.get(key, 0) + 1
                day += timedelta(days=1)
    assert all(count <= 3 for count in per_day.values()), per_day


def assert_h8_invariants(engine, today: date | None = None):
    """Invariantes del contrato sobre todas las tareas, pausas y pruebas de la base."""
    with Session(engine) as db:
        for task in db.scalars(select(Task)):
            runs = db.scalars(select(TestRun).where(TestRun.task_id == task.id)).all()
            opened = [r for r in runs if r.result is None]
            assert len(opened) <= 1, task.id
            assert (len(opened) == 1) == (task.status == "testing"), (task.id, task.status)
            pauses = db.scalars(select(Pause).where(Pause.task_id == task.id)).all()
            open_pauses = [p for p in pauses if p.resumed_on is None]
            assert (len(open_pauses) == 1) == (task.status == "paused"), (task.id, task.status)
            if task.status == "closed":
                assert not opened and not open_pauses, task.id
            assert (task.end_date is None) == (task.status == "paused"), (task.id, task.status)
            if task.type == "fix":
                assert task.category is None and task.fix_days is not None, task.id
            for run in runs:
                if run.result is None:
                    continue
                assert run.resolved_on is not None and run.resolved_on >= run.entered_on
                assert run.registered_by_id is not None and run.registered_at is not None
                if run.result == "cancelled":
                    assert run.correction_days is None and run.previous_cycle is None
                if run.result == "passed":
                    assert run.correction_days is None and run.previous_cycle is None
                if run.result == "failed":
                    assert run.correction_days and run.previous_cycle is not None
    if today is not None:
        assert_never_more_than_three_active(engine, today)


# --- Escenarios (todos el viernes 2026-11-13, con `clients_at(..., "2026-11-13")`) ---------------


def make_scheduled(owner, cid, **overrides):
    task = create_ok(owner, cid, **{"start_date": "2026-11-17", "category": 1, **overrides})
    assert (task["status"], task["end_date"]) == ("scheduled", "2026-11-19"), task
    return task


def make_in_progress(owner, cid, **overrides):
    task = create_ok(owner, cid, **{"start_date": "2026-11-09", "category": 2, **overrides})
    assert (task["status"], task["end_date"]) == ("in_progress", "2026-11-17"), task
    return task


def make_in_state(current, owner, cid):
    """Una tarea del desarrollador 1 en el estado pedido (hoy es el 2026-11-13)."""
    if current == "scheduled":
        return make_scheduled(owner, cid)["id"]
    task_id = make_in_progress(owner, cid)["id"]
    if current == "paused":
        pause_ok(owner, task_id, "2026-11-12")
    elif current in ("testing", "closed"):
        send_ok(owner, task_id, "2026-11-13")
        if current == "closed":
            result_ok(owner, task_id, "passed")
    return task_id


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def at_utc(day: str, hour: int = 9) -> datetime:
    year, month, number = (int(part) for part in day.split("-"))
    return datetime(year, month, number, hour, 0, tzinfo=UTC)
