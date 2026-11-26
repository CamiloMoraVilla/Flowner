"""Contrato H8: lo que ven `GET /testing`, `/gantt` y `TaskOut.tests` tras cada cambio de estado,
las restricciones de la base para las pruebas canceladas y las invariantes tras una secuencia larga.

Calendario y escenarios base en `test_h8_contract_support.py`.
"""

# ruff: noqa: F811  (el fixture `cid` importado se pide como argumento)

from datetime import UTC, date, datetime

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import TestRun
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_gantt_api import gantt, row_of
from tests.test_h8_contract_support import (
    OMIT,
    assert_h8_invariants,
    board_ids,
    change_ok,
    cid,  # noqa: F401
    clients_at,
    d,
    db_pauses,
    gantt_ids,
    listing_of,
    make_in_progress,
    make_in_state,
    make_scheduled,
    run_entry,
    runs_full,
    status_changes,
    stripped_tests,
)
from tests.test_tasks_pauses_api import create_ok, pause_ok, resume_ok
from tests.test_testing_api import result_ok, send_ok

ALL_CHANGES = [
    ("scheduled", "in_progress", OMIT),
    ("scheduled", "closed", OMIT),
    ("in_progress", "testing", OMIT),
    ("in_progress", "closed", OMIT),
    ("paused", "closed", OMIT),
    ("testing", "in_progress", OMIT),
    ("testing", "closed", OMIT),
    ("closed", "in_progress", 2),
]


# --- GET /testing, /gantt y GET /tasks después de cada cambio -----------------------------------


@pytest.mark.parametrize(
    ("current", "target", "days"), ALL_CHANGES, ids=[f"{a}-to-{b}" for a, b, _ in ALL_CHANGES]
)
def test_the_board_the_gantt_and_the_list_follow_every_change(
    fake_clock, login, cid, engine, users, current, target, days
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state(current, owner, cid)
    done = change_ok(leader, task_id, target, days=days)
    status = done["status"]
    dev = users[DEV_EMAIL]
    assert (task_id in gantt_ids(leader, dev)) == (status in ("scheduled", "in_progress", "paused"))
    assert (task_id in board_ids(leader)) == (status == "testing")
    assert (task_id in {t["id"] for t in leader.get("/tasks").json()}) == (status != "closed")
    assert (listing_of(leader, task_id) is not None) and listing_of(leader, task_id) == done
    # Ningún otro desarrollador ni el líder (otra fila) ven la tarea en su fila del Gantt.
    other_rows = [r for r in gantt(owner)["rows"] if r["developer"]["id"] != dev]
    assert all(task_id not in {t["id"] for t in row["tasks"]} for row in other_rows)
    assert_h8_invariants(engine, d("2026-11-13"))


def test_the_board_after_taking_a_task_out_and_sending_it_again(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    send_ok(owner, task["id"], "2026-11-12")
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    change_ok(leader, task["id"], "in_progress")
    send_ok(owner, task["id"])
    [item] = leader.get("/testing").json()
    assert (item["task"]["id"], item["entered_on"]) == (task["id"], "2026-11-17")
    assert item["business_days_in_testing"] == 0  # cuenta desde la prueba abierta, no la cancelada
    assert [t["result"] for t in item["task"]["tests"]] == ["cancelled", None]
    assert [t["business_days"] for t in item["task"]["tests"]] == [2, 0]  # 12 -> 17: 13 y 17


# --- TaskOut.tests con `cancelled` -------------------------------------------------------------


def cancelled_task(fake_clock, login, cid):
    """Entró a pruebas el 13 y el líder la sacó el 17 (un día hábil después)."""
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    send_ok(owner, task["id"], "2026-11-13")
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    change_ok(leader, task["id"], "in_progress")
    return task["id"]


EXPECTED_CANCELLED = [run_entry("2026-11-13", "2026-11-17", "cancelled", None, 1)]


def test_the_cancelled_test_appears_in_every_route_that_returns_the_task(
    fake_clock, login, cid, engine, users
):
    task_id = cancelled_task(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    assert stripped_tests(listing_of(owner, task_id)) == EXPECTED_CANCELLED
    patched = owner.patch(f"/tasks/{task_id}", json={"title": "Otro título"})
    assert patched.status_code == 200, patched.text
    assert stripped_tests(patched.json()) == EXPECTED_CANCELLED
    assert stripped_tests(pause_ok(owner, task_id, "2026-11-18")) == EXPECTED_CANCELLED
    owner, _ = clients_at(fake_clock, login, "2026-11-19")
    assert stripped_tests(resume_ok(owner, task_id, "2026-11-19")) == EXPECTED_CANCELLED
    in_gantt = [t for t in row_of(gantt(owner), users[DEV_EMAIL])["tasks"] if t["id"] == task_id]
    assert [stripped_tests(t) for t in in_gantt] == [EXPECTED_CANCELLED]


def test_a_cancelled_test_exposes_the_same_fields_as_any_other(fake_clock, login, cid):
    task_id = cancelled_task(fake_clock, login, cid)
    owner, _ = clients_at(fake_clock, login, "2026-11-18")
    [test] = listing_of(owner, task_id)["tests"]
    assert {"id", "entered_on", "resolved_on", "result", "correction_days", "business_days"} <= set(
        test
    )
    assert isinstance(test["id"], int)
    assert test["result"] == "cancelled" and test["correction_days"] is None
    assert test.get("previous_cycle") is None


def test_a_cancelled_test_keeps_its_business_days_as_the_clock_moves(fake_clock, login, cid):
    task_id = cancelled_task(fake_clock, login, cid)
    for day in ("2026-11-17", "2026-11-20", "2026-11-25", "2026-12-09"):
        owner, _ = clients_at(fake_clock, login, day)
        [test] = listing_of(owner, task_id)["tests"]
        assert (test["resolved_on"], test["business_days"]) == ("2026-11-17", 1), day


def test_business_days_of_a_cancelled_test_count_until_its_resolution(
    fake_clock, login, cid, engine
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    ids = {}
    for name in ("same-day", "over-the-weekend", "after-a-week"):
        task = make_in_progress(owner, cid)
        send_ok(owner, task["id"], "2026-11-12")
        ids[name] = task["id"]
    owner, leader = clients_at(fake_clock, login, "2026-11-20")
    change_ok(leader, ids["same-day"], "in_progress", date="2026-11-12")
    change_ok(
        leader, ids["over-the-weekend"], "closed", date="2026-11-16"
    )  # sábado, domingo, festivo
    change_ok(leader, ids["after-a-week"], "in_progress", date="2026-11-20")
    got = {
        name: listing_of(leader, task_id)["tests"][0]["business_days"]
        for name, task_id in ids.items()
    }
    # Ingreso el jueves 12: mismo día = 0; hasta el festivo 16 = viernes 13 = 1; hasta el 20 =
    # 13, 17, 18, 19 y 20 = 5.
    assert got == {"same-day": 0, "over-the-weekend": 1, "after-a-week": 5}


# --- Restricciones de la base para `cancelled` ---------------------------------------------------


def cancelled_row(task_id, user_id, **overrides):
    row = {
        "task_id": task_id,
        "entered_on": date(2026, 11, 13),
        "result": "cancelled",
        "registered_by_id": user_id,
        "registered_at": datetime(2026, 11, 17, 9, 0, tzinfo=UTC),
        "resolved_on": date(2026, 11, 17),
    }
    row.update(overrides)
    return row


def insert_rejected(engine, **row):
    with Session(engine) as db:
        db.add(TestRun(**row))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_the_database_accepts_complete_cancelled_runs_and_rejects_incoherent_ones(
    admin, cid, engine, users
):
    task = create_ok(admin, cid, start_date="2026-11-09", category=2)
    admin_id = users[ADMIN_EMAIL]
    with Session(engine) as db:  # dos canceladas completas en la misma tarea (no hay límite)
        db.add(TestRun(**cancelled_row(task["id"], admin_id)))
        db.add(TestRun(**cancelled_row(task["id"], admin_id, entered_on=date(2026, 11, 14))))
        db.commit()
    assert [r["result"] for r in runs_full(engine, task["id"])] == ["cancelled", "cancelled"]
    incoherent = {
        "without-who": {"registered_by_id": None},
        "without-when": {"registered_at": None},
        "without-resolution": {"resolved_on": None},
        "with-correction-days": {"correction_days": 3},
        "with-previous-cycle": {"previous_cycle": {"type": "bot"}},
        "resolved-before-entry": {"resolved_on": date(2026, 11, 12)},
        "unknown-result": {"result": "otro"},
    }
    for overrides in incoherent.values():
        insert_rejected(engine, **cancelled_row(task["id"], admin_id, **overrides))
    assert len(runs_full(engine, task["id"])) == 2


def test_a_pending_test_is_still_unique_per_task_next_to_cancelled_ones(admin, cid, engine, users):
    task = create_ok(admin, cid, start_date="2026-11-09", category=2)
    with Session(engine) as db:
        db.add(TestRun(**cancelled_row(task["id"], users[ADMIN_EMAIL])))
        db.add(TestRun(task_id=task["id"], entered_on=date(2026, 11, 18)))
        db.commit()
    insert_rejected(engine, task_id=task["id"], entered_on=date(2026, 11, 19))


# --- Secuencias largas ---------------------------------------------------------------------------


def test_invariants_hold_through_a_long_sequence_of_manual_changes(
    fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    today = d("2026-11-13")
    steps = [
        ("in_progress", {}),  # Iniciar ya: 13, 17 y 18
        ("testing", {}),
        ("in_progress", {}),  # la prueba del 13 queda cancelada el mismo día
        ("closed", {}),
        ("in_progress", {"days": 2}),  # Reabrir como Fix: 13 y 17
        ("testing", {}),
        ("closed", {}),  # segunda prueba cancelada
        ("in_progress", {"days": 1}),
        ("closed", {}),
    ]
    for target, extra in steps:
        change_ok(leader, task["id"], target, **extra)
        assert_h8_invariants(engine, today)
    assert len(status_changes(engine)) == len(steps)
    runs = runs_full(engine, task["id"])
    assert [r["result"] for r in runs] == ["cancelled", "cancelled"]
    assert all(r["registered_by_id"] == users[ADMIN_EMAIL] for r in runs)
    assert db_pauses(engine, task["id"]) == []
    final = listing_of(leader, task["id"])
    assert (final["status"], final["type"], final["category"], final["fix_days"]) == (
        "closed",
        "fix",
        None,
        1,
    )


def test_the_manual_changes_mix_with_the_developers_own_actions(
    fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    pause_ok(owner, task["id"], "2026-11-10")
    resume_ok(owner, task["id"], "2026-11-11")
    change_ok(leader, task["id"], "testing")
    assert_h8_invariants(engine, d("2026-11-13"))
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    change_ok(leader, task["id"], "in_progress")  # cancelada
    pause_ok(owner, task["id"], "2026-11-17")  # el responsable puede pausar y retomar
    assert_h8_invariants(engine, d("2026-11-17"))
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    change_ok(leader, task["id"], "closed", date="2026-11-18")  # cierra la pausa abierta
    assert_h8_invariants(engine, d("2026-11-18"))
    change_ok(leader, task["id"], "in_progress", days=3)  # reabrir: borra todas las pausas
    assert db_pauses(engine, task["id"]) == []
    send_ok(owner, task["id"])
    assert result_ok(owner, task["id"], "passed")["status"] == "closed"
    assert_h8_invariants(engine, d("2026-11-18"))
    assert [r["result"] for r in runs_full(engine, task["id"])] == ["cancelled", "passed"]
