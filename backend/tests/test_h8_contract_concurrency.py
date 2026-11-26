"""Contrato H8: concurrencia de `set-status` (hilos reales, un cliente HTTP por hilo).

Mismo estilo que `test_tasks_pauses_concurrency.py`: una barrera arranca todas las llamadas a la
vez y una base nueva por ronda. Si SQLite responde «database is locked» la prueba falla mostrando
la respuesta de cada hilo: no se reintenta para ocultarlo. Corre en SQLite y, con
`FLOWNER_TEST_DATABASE_URL`, en PostgreSQL.

Calendario: el reloj se fija en el viernes 2026-11-13 (ver `test_h8_contract_support.py`).
"""

# ruff: noqa: F811  (el fixture `cid` importado se pide como argumento)

from datetime import date

import pytest

from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_h8_contract_support import (
    OMIT,
    assert_h8_invariants,
    cid,  # noqa: F401
    clients_at,
    db_task,
    make_in_state,
    runs_full,
    status_changes,
)
from tests.test_tasks_pauses_api import create_ok
from tests.test_tasks_pauses_concurrency import run_simultaneously
from tests.test_testing_api import send_ok

ROUNDS = 3
THREADS = 4
TODAY = date(2026, 11, 13)

# (estado de origen, destino, días): el cambio idéntico lanzado por varios hilos a la vez. Tras el
# primero, la tarea ya está en el destino (o en otro estado desde el que ese destino no existe),
# así que el resto recibe 409.
SAME_CHANGE = [
    ("scheduled", "in_progress", OMIT),
    ("scheduled", "closed", OMIT),
    ("in_progress", "testing", OMIT),
    ("in_progress", "closed", OMIT),
    ("paused", "closed", OMIT),
    ("testing", "in_progress", OMIT),
    ("testing", "closed", OMIT),
    ("closed", "in_progress", 3),
]
FINAL_STATUS = {"in_progress": "in_progress", "testing": "testing", "closed": "closed"}


def body(target, days=OMIT, reason="Cambio concurrente de prueba"):
    payload = {"to": target, "reason": reason}
    if days is not OMIT:
        payload["days"] = days
    return payload


def leaders(login, count):
    return [login(ADMIN_EMAIL) for _ in range(count)]


@pytest.mark.parametrize("round_number", range(ROUNDS))
@pytest.mark.parametrize(
    ("current", "target", "days"), SAME_CHANGE, ids=[f"{a}-to-{b}" for a, b, _ in SAME_CHANGE]
)
def test_the_same_change_from_several_threads_only_one_wins(
    round_number, fake_clock, login, cid, engine, users, current, target, days
):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state(current, owner, cid)
    before_audits = len(status_changes(engine))
    clients = leaders(login, THREADS)

    results = run_simultaneously(
        [
            lambda c=c: c.post(f"/tasks/{task_id}/set-status", json=body(target, days))
            for c in clients
        ]
    )

    assert sorted(code for code, _ in results) == [200, 409, 409, 409], results
    assert db_task(engine, task_id)["status"] == FINAL_STATUS[target]
    assert len(status_changes(engine)) == before_audits + 1
    runs = runs_full(engine, task_id)
    assert sum(r["result"] is None for r in runs) == (1 if target == "testing" else 0)
    if current == "testing":  # exactamente una prueba cancelada
        assert [r["result"] for r in runs] == ["cancelled"]
    assert_h8_invariants(engine, TODAY)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_testing_and_closing_at_once_leave_a_consistent_task(
    round_number, fake_clock, login, cid, engine, users
):
    """Desde En desarrollo ambos cambios existen, y tras pasar a pruebas también se puede cerrar:
    pueden ganar los dos en orden (testing y luego closed) o solo uno; nunca un estado a medias.
    """
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("in_progress", owner, cid)
    clients = leaders(login, THREADS)
    targets = ["testing", "testing", "closed", "closed"]

    results = run_simultaneously(
        [
            lambda c=c, t=t: c.post(f"/tasks/{task_id}/set-status", json=body(t))
            for c, t in zip(clients, targets, strict=True)
        ]
    )

    codes = [code for code, _ in results]
    assert set(codes) <= {200, 409}, results
    assert 1 <= codes.count(200) <= 2, results
    assert len(status_changes(engine)) == codes.count(200)
    final = db_task(engine, task_id)["status"]
    runs = runs_full(engine, task_id)
    if codes.count(200) == 2:  # primero a pruebas y luego cerrada: la prueba queda cancelada
        assert final == "closed" and [r["result"] for r in runs] == ["cancelled"]
    elif final == "testing":
        assert [r["result"] for r in runs] == [None]
    else:
        assert final == "closed" and runs == []
    assert_h8_invariants(engine, TODAY)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_pausing_and_sending_to_testing_at_once_only_one_wins(
    round_number, fake_clock, login, cid, engine, users
):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("in_progress", owner, cid)
    clients = leaders(login, THREADS)
    calls = [
        lambda: clients[0].post(f"/tasks/{task_id}/pause", json={}),
        lambda: clients[1].post(f"/tasks/{task_id}/pause", json={}),
        lambda: clients[2].post(f"/tasks/{task_id}/set-status", json=body("testing")),
        lambda: clients[3].post(f"/tasks/{task_id}/set-status", json=body("testing")),
    ]

    results = run_simultaneously(calls)

    assert sorted(code for code, _ in results) == [200, 409, 409, 409], results
    assert db_task(engine, task_id)["status"] in ("paused", "testing")
    assert_h8_invariants(engine, TODAY)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_the_owner_sending_and_the_leader_sending_at_once_only_one_wins(
    round_number, fake_clock, login, cid, engine
):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("in_progress", owner, cid)
    owners = [login(DEV_EMAIL) for _ in range(2)]
    clients = leaders(login, 2)
    calls = [
        lambda: owners[0].post(f"/tasks/{task_id}/send-to-testing", json={}),
        lambda: owners[1].post(f"/tasks/{task_id}/send-to-testing", json={}),
        lambda: clients[0].post(f"/tasks/{task_id}/set-status", json=body("testing")),
        lambda: clients[1].post(f"/tasks/{task_id}/set-status", json=body("testing")),
    ]

    results = run_simultaneously(calls)

    assert sorted(code for code, _ in results) == [200, 409, 409, 409], results
    assert [r["result"] for r in runs_full(engine, task_id)] == [None]
    assert_h8_invariants(engine, TODAY)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_taking_out_of_testing_and_the_owner_registering_the_result_at_once(
    round_number, fake_clock, login, cid, engine
):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state("testing", owner, cid)
    owners = [login(DEV_EMAIL) for _ in range(2)]
    clients = leaders(login, 2)
    calls = [
        lambda: owners[0].post(f"/tasks/{task_id}/test-result", json={"result": "passed"}),
        lambda: owners[1].post(f"/tasks/{task_id}/test-result", json={"result": "passed"}),
        lambda: clients[0].post(f"/tasks/{task_id}/set-status", json=body("in_progress")),
        lambda: clients[1].post(f"/tasks/{task_id}/set-status", json=body("in_progress")),
    ]

    results = run_simultaneously(calls)

    codes = [code for code, _ in results]
    # Quien gane cierra la prueba. Si «passed» ganó, sacar de pruebas ya sería reabrir y exige días
    # (422); si ganó sacar de pruebas, el resultado recibe 409 y el otro «sacar», 409.
    assert codes.count(200) == 1, results
    assert set(codes) <= {200, 409, 422}, results
    [run] = runs_full(engine, task_id)
    assert run["result"] in ("passed", "cancelled")
    assert db_task(engine, task_id)["status"] == (
        "closed" if run["result"] == "passed" else "in_progress"
    )
    assert_h8_invariants(engine, TODAY)


# --- Nunca un cuarto activo ----------------------------------------------------------------------


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_starting_several_scheduled_tasks_now_never_gives_a_fourth_active(
    round_number, fake_clock, login, cid, engine, users
):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    for _ in range(2):  # activas del 9 al 25 de noviembre: queda un solo cupo
        create_ok(owner, cid, start_date="2026-11-09", category=4)
    # Tres Programadas que no chocan entre sí ni con las anteriores hasta que se inicien hoy.
    waiting = [
        create_ok(owner, cid, start_date=start, category=1)["id"]
        for start in ("2026-11-20", "2026-11-25", "2026-11-26")
    ]
    clients = leaders(login, len(waiting))

    results = run_simultaneously(
        [
            lambda c=c, task_id=task_id: c.post(
                f"/tasks/{task_id}/set-status", json=body("in_progress")
            )
            for c, task_id in zip(clients, waiting, strict=True)
        ]
    )

    assert sorted(code for code, _ in results) == [200, 409, 409], results
    for code, text in results:
        if code == 409:
            assert "conflict_day" in text, text  # es el límite y no otro error
    assert sorted(db_task(engine, task_id)["status"] for task_id in waiting) == [
        "in_progress",
        "scheduled",
        "scheduled",
    ]
    assert_h8_invariants(engine, TODAY)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_reopening_and_creating_race_for_the_last_slot(
    round_number, fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    closed = make_in_state("closed", owner, cid)  # aprobada hoy: se puede reabrir hoy
    for _ in range(2):  # dos activas del 9 al 25: queda un solo cupo
        create_ok(owner, cid, start_date="2026-11-09", category=4)
    new_task = {
        "title": "Compite por el cupo",
        "client_id": cid,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    reopen_client, create_client = login(ADMIN_EMAIL), login(DEV_EMAIL)
    calls = [
        # La reapertura de 3 días trabaja 13, 17 y 18; la nueva, 17, 18 y 19: comparten 17 y 18.
        lambda: reopen_client.post(f"/tasks/{closed}/set-status", json=body("in_progress", 3)),
        lambda: create_client.post("/tasks", json=new_task),
    ]

    results = run_simultaneously(calls)

    codes = sorted(code for code, _ in results)
    assert codes in ([200, 409], [201, 409]), results
    if results[0][0] == 409:  # la reapertura perdió: sigue Cerrada con sus datos
        assert "conflict_day" in results[0][1]
        assert db_task(engine, closed)["status"] == "closed"
    assert_h8_invariants(engine, TODAY)


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_taking_out_of_testing_and_creating_race_for_the_last_slot(
    round_number, fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    waiting = create_ok(owner, cid, start_date="2026-11-09", category=4)["id"]  # 9 a 13, 17 a 25
    send_ok(owner, waiting, "2026-11-13")
    for _ in range(2):  # con la tarea en pruebas caben; al volver quedan 3 con ella
        create_ok(owner, cid, start_date="2026-11-09", category=4)
    new_task = {
        "title": "Compite por el cupo",
        "client_id": cid,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    back_client, create_client = login(ADMIN_EMAIL), login(DEV_EMAIL)
    calls = [
        lambda: back_client.post(f"/tasks/{waiting}/set-status", json=body("in_progress")),
        lambda: create_client.post("/tasks", json=new_task),
    ]

    results = run_simultaneously(calls)

    codes = sorted(code for code, _ in results)
    assert codes in ([200, 409], [201, 409]), results
    if results[0][0] == 409:  # perdió sacar de pruebas: la prueba sigue abierta
        assert "conflict_day" in results[0][1]
        assert db_task(engine, waiting)["status"] == "testing"
        assert [r["result"] for r in runs_full(engine, waiting)] == [None]
    assert_h8_invariants(engine, TODAY)
