"""Concurrencia de pausar y retomar (H4).

Mismo estilo que `tests/test_tasks_concurrency.py`: un `TestClient` por hilo con la sesión ya
iniciada, una barrera para arrancar a la vez y una base nueva por ronda (la fixture `engine`).
Si SQLite responde «database is locked», la prueba falla mostrando la respuesta de cada hilo:
no se reintenta para ocultarlo.

Calendario: el reloj se fija en el jueves 2026-11-26 (09:00 UTC, 04:00 en Bogotá). Una tarea de
categoría 2 con inicio el lunes 23 está En desarrollo y, sin pausas, termina el lunes 30.
"""

import threading
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Pause, Task
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_tasks_pauses_api import assert_invariants, ref_is_business

THREADS = 4
ROUNDS = 3
TODAY = "2026-11-26"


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


def set_clock(fake_clock, day=TODAY):
    year, month, number = (int(part) for part in day.split("-"))
    fake_clock.current = datetime(year, month, number, 9, 0, tzinfo=UTC)


@pytest.fixture
def client_id(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def make_task(api, client_id, assignee_id, start="2026-11-23", category=2):
    response = api.post(
        "/tasks",
        json={
            "title": "Bot de facturación",
            "client_id": client_id,
            "assignee_id": assignee_id,
            "type": "bot",
            "category": category,
            "start_date": start,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def task_state(engine, task_id):
    with Session(engine) as db:
        task = db.get(Task, task_id)
        opened = db.scalar(
            select(func.count())
            .select_from(Pause)
            .where(Pause.task_id == task_id, Pause.resumed_on.is_(None))
        )
        total = db.scalar(select(func.count()).select_from(Pause).where(Pause.task_id == task_id))
        return task.status, task.end_date, opened, total


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_simultaneous_pauses_of_the_same_task_only_one_wins(
    round_number, fake_clock, login, engine, users, client_id
):
    set_clock(fake_clock)
    admin = login(ADMIN_EMAIL)
    task_id = make_task(admin, client_id, users[DEV_EMAIL])
    clients = [login(ADMIN_EMAIL) for _ in range(THREADS)]

    results = run_simultaneously(
        [
            lambda c=c: c.post(f"/tasks/{task_id}/pause", json={"date": "2026-11-24"})
            for c in clients
        ]
    )

    codes = sorted(code for code, _ in results)
    assert codes == [200, 409, 409, 409], results
    assert task_state(engine, task_id) == ("paused", None, 1, 1)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_simultaneous_resumes_of_the_same_task_only_one_wins(
    round_number, fake_clock, login, engine, users, client_id
):
    set_clock(fake_clock)
    admin = login(ADMIN_EMAIL)
    task_id = make_task(admin, client_id, users[DEV_EMAIL])
    assert admin.post(f"/tasks/{task_id}/pause", json={"date": "2026-11-24"}).status_code == 200
    clients = [login(ADMIN_EMAIL) for _ in range(THREADS)]

    results = run_simultaneously(
        [
            lambda c=c: c.post(f"/tasks/{task_id}/resume", json={"date": "2026-11-25"})
            for c in clients
        ]
    )

    codes = sorted(code for code, _ in results)
    assert codes == [200, 409, 409, 409], results
    # Pausa el 24; trabaja 23, 25, 26, 27, 30 y 1 de diciembre.
    assert task_state(engine, task_id) == ("in_progress", date(2026, 12, 1), 0, 1)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_resuming_different_tasks_with_a_single_slot_left_only_one_wins(
    round_number, fake_clock, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    set_clock(fake_clock)
    admin = login(ADMIN_EMAIL)
    # Cuatro tareas del mismo desarrollador, todas pausadas el 24 (una a la vez, para no pasar
    # del límite mientras se preparan).
    paused_ids = []
    for _ in range(THREADS):
        task_id = make_task(admin, client_id, dev1)
        assert admin.post(f"/tasks/{task_id}/pause", json={"date": "2026-11-24"}).status_code == 200
        paused_ids.append(task_id)
    # Dos tareas activas del 27 de noviembre al 1 de diciembre: queda un solo cupo.
    for _ in range(2):
        make_task(admin, client_id, dev1, start="2026-11-27", category=1)
    clients = [login(ADMIN_EMAIL) for _ in range(THREADS)]

    results = run_simultaneously(
        [
            lambda c=c, task_id=task_id: c.post(f"/tasks/{task_id}/resume", json={})
            for c, task_id in zip(clients, paused_ids, strict=True)
        ]
    )

    codes = sorted(code for code, _ in results)
    assert codes == [200, 409, 409, 409], results
    for status, text in results:
        if status == 409:
            assert "conflict_day" in text, text  # es el límite, no otro error
    states = [task_state(engine, task_id) for task_id in paused_ids]
    assert sorted(state[0] for state in states) == ["in_progress", "paused", "paused", "paused"]
    for status, end_date, opened, total in states:
        assert total == 1
        if status == "paused":
            assert (end_date, opened) == (None, 1)
        else:
            assert (end_date, opened) == (date(2026, 12, 2), 0)
    with Session(engine) as db:
        active = db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.assignee_id == dev1, Task.status.in_(("scheduled", "in_progress")))
        )
    assert active == 3


def assert_never_more_than_three_active(engine, dev_id, from_day):
    """Con una referencia ingenua: ningún día hábil desde `from_day` tiene más de 3 activas."""
    per_day = {}
    with Session(engine) as db:
        tasks = db.scalars(
            select(Task).where(
                Task.assignee_id == dev_id, Task.status.in_(("scheduled", "in_progress"))
            )
        ).all()
        for task in tasks:
            closed = [
                (p.paused_on, p.resumed_on)
                for p in db.scalars(select(Pause).where(Pause.task_id == task.id))
                if p.resumed_on is not None
            ]
            day = task.start_date
            while day <= task.end_date:
                paused = any(a <= day < b for a, b in closed)
                if ref_is_business(day) and not paused and day >= from_day:
                    per_day[day] = per_day.get(day, 0) + 1
                day += timedelta(days=1)
    assert all(count <= 3 for count in per_day.values()), per_day


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_resume_patch_and_create_race_for_the_last_slot(
    round_number, fake_clock, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    set_clock(fake_clock)
    admin = login(ADMIN_EMAIL)
    paused_id = make_task(admin, client_id, dev1)  # categoría 2 desde el lunes 23
    assert admin.post(f"/tasks/{paused_id}/pause", json={"date": "2026-11-24"}).status_code == 200
    # Dos activas del 2 al 4 de diciembre: el 2 de diciembre queda un solo cupo.
    for _ in range(2):
        make_task(admin, client_id, dev1, start="2026-12-02", category=1)
    # Q (27, 30 y 1 de dic.) llegaría al 2 de diciembre al pasar a categoría 2.
    q_id = make_task(admin, client_id, dev1, start="2026-11-27", category=1)
    new_task = {
        "title": "Competencia por el cupo",
        "client_id": client_id,
        "assignee_id": dev1,
        "type": "bot",
        "category": 1,
        "start_date": "2026-12-02",
    }
    clients = [login(ADMIN_EMAIL) for _ in range(3)]
    calls = [
        lambda: clients[0].post(f"/tasks/{paused_id}/resume", json={}),
        lambda: clients[1].patch(f"/tasks/{q_id}", json={"category": 2}),
        lambda: clients[2].post("/tasks", json=new_task),
    ]

    results = run_simultaneously(calls)

    codes = [code for code, _ in results]
    assert codes.count(409) == 2, results
    assert sum(code in (200, 201) for code in codes) == 1, results
    assert_never_more_than_three_active(engine, dev1, date(2026, 11, 26))
    assert_invariants(engine)
