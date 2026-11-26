"""Concurrencia del límite de 3 tareas activas.

Varias peticiones simultáneas no deben poder colarse todas por el último cupo. Cada hilo usa su
propio `TestClient` con la sesión ya iniciada y todos arrancan a la vez con una barrera. Cada
ronda trabaja con una base nueva (la fixture `engine` entrega una copia de las migraciones).

Si SQLite responde «database is locked» de forma intermitente, la prueba falla y muestra la
respuesta de cada hilo: no se reintenta para ocultarlo.
"""

import threading

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Task
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL

THREADS = 4
ROUNDS = 3
ACTIVE = ("scheduled", "in_progress")


def run_simultaneously(calls):
    """Ejecuta cada llamada en su hilo, todas a la vez; devuelve (estado, texto) de cada una."""
    barrier = threading.Barrier(len(calls))
    results = [None] * len(calls)

    def worker(index, call):
        try:
            barrier.wait(timeout=30)
            response = call()
            results[index] = (response.status_code, response.text)
        except Exception as exc:  # se informa tal cual: no se silencia
            results[index] = ("exception", repr(exc))

    threads = [threading.Thread(target=worker, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert all(result is not None for result in results), results
    return results


def active_count(engine, assignee_id):
    with Session(engine) as db:
        return db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.assignee_id == assignee_id, Task.status.in_(ACTIVE))
        )


def make_task(api, client_id, assignee_id=None, start="2026-11-17"):
    body = {
        "title": "Bot de facturación",
        "client_id": client_id,
        "type": "bot",
        "category": 1,
        "start_date": start,
    }
    if assignee_id is not None:
        body["assignee_id"] = assignee_id
    response = api.post("/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture
def client_id(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_simultaneous_posts_take_only_the_last_slot(
    round_number, admin, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    for _ in range(2):  # quedan 2 de 3 cupos ocupados del 17 al 19
        make_task(admin, client_id, assignee_id=dev1)
    clients = [login(DEV_EMAIL) for _ in range(THREADS)]
    body = {
        "title": "Competencia por el cupo",
        "client_id": client_id,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }

    results = run_simultaneously([lambda c=c: c.post("/tasks", json=body) for c in clients])

    codes = sorted(code for code, _ in results)
    assert codes == [201, 409, 409, 409], results
    assert active_count(engine, dev1) == 3
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Task)) == 3


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_simultaneous_reassignments_take_only_the_last_slot(
    round_number, admin, login, engine, users, client_id
):
    dev1, dev2, leader = users[DEV_EMAIL], users[DEV2_EMAIL], users[ADMIN_EMAIL]
    for _ in range(2):  # dev2 tiene 2 de 3 cupos del 17 al 19
        make_task(admin, client_id, assignee_id=dev2)
    # Cuatro tareas del mismo tramo, de otros responsables (tres de dev1 y una del líder).
    movable = [make_task(admin, client_id, assignee_id=dev1) for _ in range(3)]
    movable.append(make_task(admin, client_id, assignee_id=leader))
    admins = [login(ADMIN_EMAIL) for _ in range(THREADS)]

    calls = [
        lambda c=c, task_id=task_id: c.patch(f"/tasks/{task_id}", json={"assignee_id": dev2})
        for c, task_id in zip(admins, movable, strict=True)
    ]
    results = run_simultaneously(calls)

    codes = sorted(code for code, _ in results)
    assert codes == [200, 409, 409, 409], results
    assert active_count(engine, dev2) == 3
