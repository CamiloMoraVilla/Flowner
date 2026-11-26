"""Concurrencia real contra PostgreSQL: el límite de 3 tareas activas y los bloqueos.

Cada hilo usa su propio cliente HTTP (con su sesión) y su propia conexión del pool. El bloqueo del
responsable (`UPDATE users SET id = id`) es una fila bloqueada hasta el commit: dos peticiones sobre
el mismo responsable se turnan, y dos reasignaciones cruzadas toman los bloqueos en orden de id
para no interbloquearse. Aquí se comprueba con más hilos y más rondas que en la suite normal, y que
ninguna respuesta sea 500 (un interbloqueo de PostgreSQL aborta una transacción con error).
"""

import threading
import time
from collections import Counter
from datetime import date, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import Task
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.pgutil import run_simultaneously

ACTIVE = ("scheduled", "in_progress")
ROUNDS = 4


def codes(results):
    """Estado de cada respuesta; una excepción en un hilo hace fallar la prueba con su texto."""
    for result in results:
        assert not isinstance(result, Exception), repr(result)
    return Counter(response.status_code for response in results)


def make_task(api, client_id, assignee_id=None, start="2026-11-17", category=1):
    body = {
        "title": "Bot de facturación",
        "client_id": client_id,
        "type": "bot",
        "category": category,
        "start_date": start,
    }
    if assignee_id is not None:
        body["assignee_id"] = assignee_id
    response = api.post("/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def assert_never_more_than_three_active(engine):
    """Barrido por responsable y día: nunca más de 3 tareas activas a la vez (invariante dura)."""
    with Session(engine) as db:
        tasks = db.scalars(select(Task).where(Task.status.in_(ACTIVE))).all()
    by_user: dict[int, list[Task]] = {}
    for task in tasks:
        by_user.setdefault(task.assignee_id, []).append(task)
    for user_id, items in by_user.items():
        first = min(t.start_date for t in items)
        last = max(t.end_date or t.start_date for t in items)
        day = first
        while day <= last:
            active = sum(1 for t in items if t.start_date <= day <= (t.end_date or t.start_date))
            assert active <= 3, f"el responsable {user_id} tiene {active} tareas activas el {day}"
            day += timedelta(days=1)


@pytest.fixture
def client_id(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_eight_simultaneous_posts_get_exactly_three_slots(
    round_number, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    clients = [login(DEV_EMAIL) for _ in range(8)]
    body = {
        "title": "Competencia",
        "client_id": client_id,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    results = run_simultaneously([lambda c=c: c.post("/tasks", json=body) for c in clients])
    assert codes(results) == Counter({201: 3, 409: 5}), [r.text for r in results]
    for response in results:
        if response.status_code == 409:  # el 409 dice el día en conflicto
            assert "2026-11-17" in response.text or "17" in response.text
    assert_never_more_than_three_active(engine)
    with Session(engine) as db:
        assert len(db.scalars(select(Task).where(Task.assignee_id == dev1)).all()) == 3


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_crossed_reassignments_do_not_deadlock(
    round_number, admin, login, engine, users, client_id
):
    """A→B y B→A a la vez, muchas veces: los bloqueos se toman por id ascendente."""
    dev1, dev2 = users[DEV_EMAIL], users[DEV2_EMAIL]
    mine = [make_task(admin, client_id, dev1) for _ in range(2)]
    theirs = [make_task(admin, client_id, dev2) for _ in range(2)]
    admins = [login(ADMIN_EMAIL) for _ in range(4)]
    calls = [
        lambda c=admins[0]: c.patch(f"/tasks/{mine[0]}", json={"assignee_id": dev2}),
        lambda c=admins[1]: c.patch(f"/tasks/{theirs[0]}", json={"assignee_id": dev1}),
        lambda c=admins[2]: c.patch(f"/tasks/{mine[1]}", json={"assignee_id": dev2}),
        lambda c=admins[3]: c.patch(f"/tasks/{theirs[1]}", json={"assignee_id": dev1}),
    ]
    results = run_simultaneously(calls)
    counted = codes(results)
    assert set(counted) <= {200, 409}, [r.text for r in results]  # ningún 500 por interbloqueo
    assert not any("deadlock" in r.text.lower() for r in results)
    assert_never_more_than_three_active(engine)
    with Session(engine) as db:
        assert len(db.scalars(select(Task)).all()) == 4  # no se perdió ni se duplicó nada


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_three_way_rotation_does_not_deadlock(round_number, admin, login, engine, users, client_id):
    """A→B, B→C y C→A a la vez (un ciclo de tres bloqueos posibles)."""
    ids = [users[DEV_EMAIL], users[DEV2_EMAIL], users[ADMIN_EMAIL]]
    tasks = [[make_task(admin, client_id, owner) for _ in range(2)] for owner in ids]
    admins = [login(ADMIN_EMAIL) for _ in range(6)]
    moves = [
        (task_id, ids[(index + 1) % 3]) for index, owned in enumerate(tasks) for task_id in owned
    ]
    calls = [
        lambda c=c, t=task_id, a=target: c.patch(f"/tasks/{t}", json={"assignee_id": a})
        for c, (task_id, target) in zip(admins, moves, strict=True)
    ]
    results = run_simultaneously(calls)
    assert set(codes(results)) <= {200, 409}, [r.text for r in results]
    assert_never_more_than_three_active(engine)


def test_a_storm_of_mixed_operations_keeps_the_limit_and_never_500s(
    admin, login, engine, users, client_id
):
    """Altas, reasignaciones, cambios de fecha y de categoría sobre los mismos responsables."""
    dev1, dev2 = users[DEV_EMAIL], users[DEV2_EMAIL]
    seed = [make_task(admin, client_id, dev1) for _ in range(2)]
    seed += [make_task(admin, client_id, dev2) for _ in range(2)]
    clients = [login(ADMIN_EMAIL) for _ in range(8)]  # con menos de 10 sesiones del líder
    calls = []
    for index, c in enumerate(clients):
        if index % 4 == 0:
            calls.append(
                lambda c=c: c.post(
                    "/tasks",
                    json={
                        "title": "Nueva",
                        "client_id": client_id,
                        "assignee_id": dev1,
                        "type": "bot",
                        "category": 1,
                        "start_date": "2026-11-17",
                    },
                )
            )
        elif index % 4 == 1:
            calls.append(
                lambda c=c, t=seed[index % 4]: c.patch(f"/tasks/{t}", json={"assignee_id": dev2})
            )
        elif index % 4 == 2:
            calls.append(lambda c=c, t=seed[2]: c.patch(f"/tasks/{t}", json={"assignee_id": dev1}))
        else:
            calls.append(lambda c=c, t=seed[3]: c.patch(f"/tasks/{t}", json={"category": 2}))
    results = run_simultaneously(calls)
    assert set(codes(results)) <= {200, 201, 409}, [(r.status_code, r.text) for r in results]
    assert_never_more_than_three_active(engine)


def test_a_held_lock_on_the_assignee_makes_the_request_wait_not_fail(
    admin, login, engine, users, client_id
):
    """Mientras otra transacción tiene bloqueado al responsable, la petición espera; al soltarlo
    termina bien. Es el comportamiento de PostgreSQL que SQLite resolvía con «database is locked».
    """
    dev1, dev2 = users[DEV_EMAIL], users[DEV2_EMAIL]
    task_id = make_task(admin, client_id, dev1)
    api = login(ADMIN_EMAIL)
    holder = engine.connect()
    holder.execute(text("UPDATE users SET id = id WHERE id = :u"), {"u": dev2})  # sin commit
    outcome: dict[str, object] = {}

    def request() -> None:
        outcome["response"] = api.patch(f"/tasks/{task_id}", json={"assignee_id": dev2})
        outcome["done_at"] = time.monotonic()

    thread = threading.Thread(target=request)
    started = time.monotonic()
    thread.start()
    try:
        time.sleep(1.5)
        assert thread.is_alive(), "la petición debió esperar al bloqueo del responsable"
        assert "response" not in outcome
    finally:
        holder.commit()
        holder.close()
    thread.join(timeout=30)
    assert not thread.is_alive()
    response = outcome["response"]
    assert response.status_code == 200, response.text
    assert outcome["done_at"] - started >= 1.4
    with Session(engine) as db:
        assert db.get(Task, task_id).assignee_id == dev2


def test_a_second_writer_on_the_same_assignee_sees_the_first_ones_task(
    admin, login, engine, users, client_id
):
    """El segundo en turno lee la tarea del primero ya guardada (por eso respeta el límite)."""
    dev1 = users[DEV_EMAIL]
    for _ in range(2):
        make_task(admin, client_id, dev1)
    holder = engine.connect()
    holder.execute(text("UPDATE users SET id = id WHERE id = :u"), {"u": dev1})
    # Mientras el bloqueo está tomado, otra conexión inserta la tercera tarea y confirma.
    outcome: dict[str, object] = {}
    api = login(ADMIN_EMAIL)

    def request() -> None:
        outcome["response"] = api.post(
            "/tasks",
            json={
                "title": "Cuarta",
                "client_id": client_id,
                "assignee_id": dev1,
                "type": "bot",
                "category": 1,
                "start_date": "2026-11-17",
            },
        )

    thread = threading.Thread(target=request)
    thread.start()
    time.sleep(1.0)
    assert thread.is_alive()
    with Session(engine) as other:
        other.execute(
            text(
                "INSERT INTO tasks (title, client_id, assignee_id, created_by_id, type, category, "
                "status, start_date, end_date, created_at) "
                "VALUES ('Tercera', :c, :u, :u, 'bot', 1, 'scheduled', :s, :e, now())"
            ),
            {"c": client_id, "u": dev1, "s": date(2026, 11, 17), "e": date(2026, 11, 19)},
        )
        other.commit()
    holder.commit()
    holder.close()
    thread.join(timeout=30)
    assert outcome["response"].status_code == 409, outcome["response"].text
    assert_never_more_than_three_active(engine)
