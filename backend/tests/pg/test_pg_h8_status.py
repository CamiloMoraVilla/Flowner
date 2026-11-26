"""Cambio manual de estado (H8) contra PostgreSQL real: bloqueos, rondas con más hilos y la columna
`result` ya ensanchada (`cancelled` tiene 9 caracteres: con `String(8)` PostgreSQL lo rechazaría).

Calendario: el reloj se fija en el viernes 2026-11-13. Una tarea de categoría 4 con inicio ese día
trabaja 13, 17 a 20, 23 a 27 y 30 de noviembre y el 1 de diciembre.
"""

import threading
import time
from collections import Counter
from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import Task, TestRun
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.pgutil import run_simultaneously
from tests.test_h8_status_api import assert_h8_invariants
from tests.test_tasks_pauses_concurrency import (
    assert_never_more_than_three_active,
    make_task,
    set_clock,
)

ROUNDS = 4
TODAY = "2026-11-13"
REASON = "Cambio simultáneo"


@pytest.fixture
def client_id(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def codes(results):
    """Estado de cada respuesta; una excepción en un hilo hace fallar la prueba con su texto."""
    for result in results:
        assert not isinstance(result, Exception), repr(result)
    return Counter(response.status_code for response in results)


def set_status(api, task_id, to, **body):
    return lambda: api.post(
        f"/tasks/{task_id}/set-status", json={"to": to, "reason": REASON, **body}
    )


def test_the_result_column_accepts_cancelled_in_postgresql(
    fake_clock, login, engine, users, client_id
):
    """La prueba cancelada se guarda de verdad (9 caracteres) y la columna mide 16."""
    set_clock(fake_clock, TODAY)
    owner, api = login(DEV_EMAIL), login(ADMIN_EMAIL)
    task_id = make_task(owner, client_id, users[DEV_EMAIL], start="2026-11-09")
    assert owner.post(f"/tasks/{task_id}/send-to-testing", json={}).status_code == 200

    response = set_status(api, task_id, "closed")()

    assert response.status_code == 200, response.text
    assert [t["result"] for t in response.json()["tests"]] == ["cancelled"]
    with engine.connect() as conn:
        width = conn.execute(
            text(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_name = 'test_runs' AND column_name = 'result'"
            )
        ).scalar_one()
        stored = conn.execute(text("SELECT result FROM test_runs")).scalars().all()
    assert width == 16 and stored == ["cancelled"]


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_a_storm_of_status_changes_keeps_the_limit_and_never_500s(
    round_number, fake_clock, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    set_clock(fake_clock, TODAY)
    owner, api = login(DEV_EMAIL), login(ADMIN_EMAIL)
    t1, t2, t3 = (
        make_task(owner, client_id, dev1, start="2026-11-13", category=1) for _ in range(3)
    )
    for task_id in (t1, t2):
        assert owner.post(f"/tasks/{task_id}/send-to-testing", json={}).status_code == 200
    assert set_status(api, t3, "closed")().status_code == 200
    t4, t5 = (make_task(owner, client_id, dev1, start="2026-11-13", category=4) for _ in range(2))
    t6 = make_task(owner, client_id, dev1, start="2026-11-24", category=1)
    admins = [login(ADMIN_EMAIL) for _ in range(7)]
    new_task = {
        "title": "Nueva",
        "client_id": client_id,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    creator = login(DEV_EMAIL)
    calls = [
        set_status(admins[0], t1, "in_progress"),
        set_status(admins[1], t2, "in_progress"),
        set_status(admins[2], t3, "in_progress", days=5),
        set_status(admins[3], t6, "in_progress"),
        set_status(admins[4], t4, "closed"),
        set_status(admins[5], t5, "testing"),
        set_status(admins[6], t1, "closed"),
        lambda: creator.post("/tasks", json=new_task),
    ]

    results = run_simultaneously(calls)

    counted = codes(results)
    assert set(counted) <= {200, 201, 409, 422}, [(r.status_code, r.text) for r in results]
    assert not any("deadlock" in r.text.lower() for r in results)
    assert_never_more_than_three_active(engine, dev1, date(2026, 11, 13))
    assert_h8_invariants(engine)
    with Session(engine) as db:
        assert len(db.scalars(select(Task).where(Task.id.in_([t1, t2, t3]))).all()) == 3
        open_runs = db.scalars(select(TestRun).where(TestRun.result.is_(None))).all()
        testing = db.scalars(select(Task).where(Task.status == "testing")).all()
        assert {r.task_id for r in open_runs} == {t.id for t in testing}


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_six_simultaneous_reopenings_fill_only_the_free_slots(
    round_number, fake_clock, login, engine, users, client_id
):
    dev1 = users[DEV_EMAIL]
    set_clock(fake_clock, TODAY)
    owner, api = login(DEV_EMAIL), login(ADMIN_EMAIL)
    closed = []
    for _ in range(2):  # se crean y se cierran de a tres para no pasar el límite al crearlas
        batch = [
            make_task(owner, client_id, dev1, start="2026-11-13", category=1) for _ in range(3)
        ]
        for task_id in batch:
            assert set_status(api, task_id, "closed")().status_code == 200
        closed += batch
    make_task(owner, client_id, dev1, start="2026-11-13", category=4)  # una activa: caben dos más
    admins = [login(ADMIN_EMAIL) for _ in range(len(closed))]

    results = run_simultaneously(
        [
            set_status(c, task_id, "in_progress", days=5)
            for c, task_id in zip(admins, closed, strict=True)
        ]
    )

    assert codes(results) == Counter({200: 2, 409: 4}), [(r.status_code, r.text) for r in results]
    assert_never_more_than_three_active(engine, dev1, date(2026, 11, 13))
    assert_h8_invariants(engine)


def test_a_held_lock_on_the_assignee_makes_set_status_wait_not_fail(
    fake_clock, login, engine, users, client_id
):
    """Mientras otra transacción tiene bloqueado al responsable, la petición espera; al soltarlo
    termina bien (es lo que SQLite resolvía con «database is locked»).
    """
    dev1 = users[DEV_EMAIL]
    set_clock(fake_clock, TODAY)
    owner, api = login(DEV_EMAIL), login(ADMIN_EMAIL)
    task_id = make_task(owner, client_id, dev1, start="2026-11-09")
    holder = engine.connect()
    holder.execute(text("UPDATE users SET id = id WHERE id = :u"), {"u": dev1})  # sin commit
    outcome: dict[str, object] = {}

    def request() -> None:
        outcome["response"] = set_status(api, task_id, "closed")()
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
        assert db.get(Task, task_id).status == "closed"
