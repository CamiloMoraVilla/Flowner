"""Concurrencia del cambio manual de estado (H8).

Mismo estilo que `tests/test_testing_concurrency.py`: un `TestClient` por hilo con la sesión ya
iniciada, una barrera para arrancar a la vez y una base nueva por ronda. Si SQLite responde
«database is locked», la prueba falla mostrando la respuesta de cada hilo: no se reintenta.

Calendario: el reloj se fija en el viernes 2026-11-13. Una tarea de categoría 4 con inicio el
lunes 9 trabaja 9 a 13, 17 a 20 y 23 a 25 de noviembre.
"""

from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Task, TestRun
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_h8_status_api import assert_h8_invariants
from tests.test_tasks_pauses_concurrency import (
    assert_never_more_than_three_active,
    make_task,
    run_simultaneously,
    set_clock,
)

ROUNDS = 3
THREADS = 4
TODAY = "2026-11-13"
REASON = "Cambio simultáneo"


@pytest.fixture
def client_id(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def post(api, task_id, to, **body):
    return lambda: api.post(
        f"/tasks/{task_id}/set-status", json={"to": to, "reason": REASON, **body}
    )


def status_of(engine, task_id):
    with Session(engine) as db:
        return db.get(Task, task_id).status


def runs_of(engine, task_id):
    with Session(engine) as db:
        rows = db.scalars(select(TestRun).where(TestRun.task_id == task_id).order_by(TestRun.id))
        return [r.result for r in rows]


@pytest.mark.parametrize("round_number", range(ROUNDS))
@pytest.mark.parametrize("to", ["closed", "testing"])
def test_simultaneous_changes_of_the_same_task_only_one_wins(
    round_number, to, fake_clock, login, engine, users, client_id
):
    set_clock(fake_clock, TODAY)
    task_id = make_task(login(DEV_EMAIL), client_id, users[DEV_EMAIL], start="2026-11-09")
    clients = [login(ADMIN_EMAIL) for _ in range(THREADS)]

    results = run_simultaneously([post(c, task_id, to) for c in clients])

    assert sorted(code for code, _ in results) == [200, 409, 409, 409], results
    assert status_of(engine, task_id) == to
    assert_h8_invariants(engine)
    if to == "testing":
        assert runs_of(engine, task_id) == [None]


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_simultaneous_exits_from_testing_only_one_wins(
    round_number, fake_clock, login, engine, users, client_id
):
    set_clock(fake_clock, TODAY)
    owner = login(DEV_EMAIL)
    task_id = make_task(owner, client_id, users[DEV_EMAIL], start="2026-11-09")
    assert owner.post(f"/tasks/{task_id}/send-to-testing", json={}).status_code == 200
    clients = [login(ADMIN_EMAIL) for _ in range(THREADS)]

    results = run_simultaneously([post(c, task_id, "in_progress") for c in clients])

    assert sorted(code for code, _ in results) == [200, 409, 409, 409], results
    assert status_of(engine, task_id) == "in_progress"
    assert runs_of(engine, task_id) == ["cancelled"]
    assert_h8_invariants(engine)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_taking_a_task_out_of_testing_while_another_thread_takes_the_last_slot(
    round_number, fake_clock, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    set_clock(fake_clock, TODAY)
    owner = login(DEV_EMAIL)
    waiting = make_task(owner, client_id, dev1, start="2026-11-09", category=1)
    assert owner.post(f"/tasks/{waiting}/send-to-testing", json={}).status_code == 200
    for _ in range(2):  # dos activas del 9 al 25 de noviembre: queda un solo cupo
        make_task(owner, client_id, dev1, start="2026-11-09", category=4)
    new_task = {
        "title": "Compite por el cupo",
        "client_id": client_id,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    leave_client, create_client = login(ADMIN_EMAIL), login(DEV_EMAIL)
    calls = [
        # Vuelve atrasada: ocupa un cupo cada día hábil desde hoy hasta que terminen las demás.
        post(leave_client, waiting, "in_progress"),
        lambda: create_client.post("/tasks", json=new_task),
    ]

    results = run_simultaneously(calls)

    assert sorted(code for code, _ in results) in ([200, 409], [201, 409]), results
    assert_never_more_than_three_active(engine, dev1, date(2026, 11, 13))
    assert_h8_invariants(engine)
    if results[0][0] == 409:  # perdió la salida de pruebas: la prueba sigue abierta
        assert status_of(engine, waiting) == "testing"
        assert runs_of(engine, waiting) == [None]


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_reopening_three_tasks_at_once_fits_only_one_in_the_last_slot(
    round_number, fake_clock, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    set_clock(fake_clock, TODAY)
    owner, api = login(DEV_EMAIL), login(ADMIN_EMAIL)
    closed = [make_task(owner, client_id, dev1, start="2026-11-13", category=1) for _ in range(3)]
    for task_id in closed:
        assert (
            api.post(
                f"/tasks/{task_id}/set-status", json={"to": "closed", "reason": REASON}
            ).status_code
            == 200
        )
    for _ in range(2):  # dos activas: queda un solo cupo
        make_task(owner, client_id, dev1, start="2026-11-13", category=4)
    clients = [login(ADMIN_EMAIL) for _ in range(len(closed))]

    results = run_simultaneously(
        [
            post(c, task_id, "in_progress", days=5)
            for c, task_id in zip(clients, closed, strict=True)
        ]
    )

    assert sorted(code for code, _ in results) == [200, 409, 409], results
    reopened = [t for t in closed if status_of(engine, t) == "in_progress"]
    assert len(reopened) == 1
    assert_never_more_than_three_active(engine, dev1, date(2026, 11, 13))
    assert_h8_invariants(engine)
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Task).where(Task.status == "closed")) == 2
