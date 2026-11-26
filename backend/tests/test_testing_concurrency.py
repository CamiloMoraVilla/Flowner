"""Concurrencia de pasar a pruebas y registrar resultados (H6).

Mismo estilo que `tests/test_tasks_pauses_concurrency.py`: un `TestClient` por hilo con la
sesión ya iniciada, una barrera para arrancar a la vez y una base nueva por ronda. Si SQLite
responde «database is locked», la prueba falla mostrando la respuesta de cada hilo: no se
reintenta para ocultarlo.

Calendario: el reloj se fija en el viernes 2026-11-13. Una tarea de categoría 4 con inicio el
lunes 9 trabaja 9 a 13, 17 a 20 y 23 a 25 de noviembre; una de categoría 1 con ese inicio
termina el miércoles 11.
"""

from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Task, TestRun
from tests.conftest import DEV_EMAIL
from tests.test_tasks_pauses_concurrency import (
    assert_never_more_than_three_active,
    make_task,
    run_simultaneously,
    set_clock,
)
from tests.test_testing_api import assert_invariants

ROUNDS = 3
THREADS = 4
TODAY = "2026-11-13"


@pytest.fixture
def client_id(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def open_runs(engine, task_id):
    with Session(engine) as db:
        return db.scalar(
            select(func.count())
            .select_from(TestRun)
            .where(TestRun.task_id == task_id, TestRun.result.is_(None))
        )


def status_of(engine, task_id):
    with Session(engine) as db:
        return db.get(Task, task_id).status


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_simultaneous_sends_of_the_same_task_only_one_wins(
    round_number, fake_clock, login, engine, users, client_id
):
    set_clock(fake_clock, TODAY)
    owner = login(DEV_EMAIL)
    task_id = make_task(owner, client_id, users[DEV_EMAIL], start="2026-11-09", category=2)
    clients = [login(DEV_EMAIL) for _ in range(THREADS)]

    results = run_simultaneously(
        [lambda c=c: c.post(f"/tasks/{task_id}/send-to-testing", json={}) for c in clients]
    )

    assert sorted(code for code, _ in results) == [200, 409, 409, 409], results
    assert status_of(engine, task_id) == "testing"
    assert open_runs(engine, task_id) == 1
    assert_invariants(engine)


@pytest.mark.parametrize("round_number", range(ROUNDS))
@pytest.mark.parametrize("outcome", ["passed", "failed"])
def test_simultaneous_results_of_the_same_test_only_one_wins(
    round_number, outcome, fake_clock, login, engine, users, client_id
):
    set_clock(fake_clock, TODAY)
    owner = login(DEV_EMAIL)
    task_id = make_task(owner, client_id, users[DEV_EMAIL], start="2026-11-09", category=2)
    assert owner.post(f"/tasks/{task_id}/send-to-testing", json={}).status_code == 200
    body = {"result": outcome}
    if outcome == "failed":
        body["correction_days"] = 3
    clients = [login(DEV_EMAIL) for _ in range(THREADS)]

    results = run_simultaneously(
        [lambda c=c: c.post(f"/tasks/{task_id}/test-result", json=body) for c in clients]
    )

    assert sorted(code for code, _ in results) == [200, 409, 409, 409], results
    assert open_runs(engine, task_id) == 0
    assert status_of(engine, task_id) == ("closed" if outcome == "passed" else "in_progress")
    with Session(engine) as db:
        runs = db.scalars(select(TestRun).where(TestRun.task_id == task_id)).all()
        assert [r.result for r in runs] == [outcome]
    assert_invariants(engine)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_failing_a_test_while_another_thread_takes_the_last_slot(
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
    fail_client, create_client = login(DEV_EMAIL), login(DEV_EMAIL)
    calls = [
        # La corrección de 3 días empieza hoy (13) y trabaja 13, 17 y 18.
        lambda: fail_client.post(
            f"/tasks/{waiting}/test-result", json={"result": "failed", "correction_days": 3}
        ),
        # La nueva trabaja 17, 18 y 19: comparte el 17 y el 18 con la corrección.
        lambda: create_client.post("/tasks", json=new_task),
    ]

    results = run_simultaneously(calls)

    codes = sorted(code for code, _ in results)
    assert codes in ([200, 409], [201, 409]), results  # cada una cabe sola; juntas no
    assert_never_more_than_three_active(engine, dev1, date(2026, 11, 13))
    assert_invariants(engine)
    if results[0][0] == 409:  # la corrección perdió: la prueba sigue abierta
        assert status_of(engine, waiting) == "testing"
        assert open_runs(engine, waiting) == 1
