"""Contrato H8, sección 1: cada fila de la tabla de cambios permitidos de `set-status`.

Calendario y escenarios base en `test_h8_contract_support.py`. Cada prueba arma el escenario con la
API (desarrollador 1) y cambia el estado como líder.
"""

# ruff: noqa: F811  (el fixture `cid` importado se pide como argumento)

from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from app.models import Task, TestRun
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_h8_contract_support import (
    MSG_BEFORE_ENTRY,
    MSG_NOT_DEVELOPER,
    MSG_REOPEN_BEFORE_RESULT,
    MSG_RESULT_OWNER,
    MSG_SEND_BEFORE_RESUME,
    MSG_SEND_BEFORE_START,
    MSG_TOO_MANY_TESTS,
    OMIT,
    REASON,
    assert_audit,
    assert_h8_invariants,
    assert_matches_listing,
    assert_rejected,
    at_utc,
    board_ids,
    change,
    change_ok,
    cid,  # noqa: F401
    clients_at,
    d,
    db_pauses,
    db_task,
    deactivate,
    gantt_ids,
    leader_at,
    listing_of,
    make_in_progress,
    make_in_state,
    make_scheduled,
    msg_not_a_business_day,
    ref_business_days_between,
    ref_end,
    run_entry,
    runs_full,
    state,
    status_changes,
    stripped_tests,
)
from tests.test_tasks_pauses_api import (
    conflict_text,
    create_ok,
    pause_ok,
    pause_rows,
    resume_ok,
)
from tests.test_testing_api import fail_ok, result, result_ok, send_ok


def new_task_body(cid_, **overrides):
    body = {
        "title": "Cuarta",
        "client_id": cid_,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    body.update(overrides)
    return body


# --- Programada -> En desarrollo («Iniciar ya») ----------------------------------------------


def test_start_now_moves_the_start_to_today_and_recomputes_the_end(
    fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    done = change_ok(leader, task["id"], "in_progress")
    # Hoy (viernes 13) es hábil: trabaja 13, 17 y 18.
    assert done["status"] == "in_progress"
    assert (done["start_date"], done["end_date"]) == ("2026-11-13", "2026-11-18")
    assert (done["type"], done["category"], done["development_days"]) == ("bot", 1, 3)
    assert done["is_overdue"] is False and done["pauses"] == [] and done["tests"] == []
    assert_matches_listing(owner, done)
    rows = status_changes(engine)
    assert len(rows) == 1
    assert_audit(
        engine,
        task["id"],
        users[ADMIN_EMAIL],
        "scheduled",
        "in_progress",
        "2026-11-13",
        changed=("start_date", "end_date"),
    )
    assert task["id"] in gantt_ids(owner, users[DEV_EMAIL])
    assert board_ids(owner) == []
    assert_h8_invariants(engine, d("2026-11-13"))


def test_start_now_with_a_past_date_starts_on_that_day(fake_clock, login, cid, engine, users):
    owner, _ = clients_at(fake_clock, login, "2026-11-12")  # creada el 12: es el piso de la fecha
    task = make_scheduled(owner, cid)
    _, leader = clients_at(fake_clock, login, "2026-11-13")
    done = change_ok(leader, task["id"], "in_progress", date="2026-11-12")
    # Jueves 12: trabaja 12, 13 y 17.
    assert (done["start_date"], done["end_date"]) == ("2026-11-12", "2026-11-17")
    assert done["status"] == "in_progress"
    assert_audit(engine, task["id"], users[ADMIN_EMAIL], "scheduled", "in_progress", "2026-11-12")


def test_start_now_with_a_weekend_date_uses_the_next_business_day(fake_clock, login, cid):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task = create_ok(owner, cid, start_date="2026-11-24", category=1)
    assert task["status"] == "scheduled"
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task["id"], "in_progress", date="2026-11-14")  # sábado
    # El sábado se corre al martes 17, que es hoy: empieza hoy (17, 18 y 19).
    assert (done["start_date"], done["end_date"], done["status"]) == (
        "2026-11-17",
        "2026-11-19",
        "in_progress",
    )


@pytest.mark.parametrize("today", ["2026-11-14", "2026-11-15", "2026-11-16"])
def test_start_now_on_a_non_business_day_is_422_and_changes_nothing(
    fake_clock, login, cid, engine, today
):
    # Sábado, domingo y lunes festivo: hoy no es hábil, la tarea empezaría el martes 17.
    owner, leader = clients_at(fake_clock, login, today)
    task = create_ok(owner, cid, start_date="2026-11-24", category=1)
    before = state(engine)
    response = change(leader, task["id"], "in_progress")
    assert_rejected(response, 422, msg_not_a_business_day("martes 17 de noviembre de 2026"))
    assert state(engine) == before


def test_start_now_cannot_start_before_the_last_test_result(fake_clock, login, cid, engine):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    send_ok(owner, task["id"], "2026-11-13")
    # El sábado 14 la prueba falla: la corrección empieza el martes 17 y queda Programada.
    owner, leader = clients_at(fake_clock, login, "2026-11-14")
    failed = fail_ok(owner, task["id"], 3)
    assert (failed["status"], failed["start_date"]) == ("scheduled", "2026-11-17")
    before = state(engine)
    # Iniciar ya con la fecha del viernes 13 dejaría el inicio antes del resultado (sábado 14).
    assert_rejected(change(leader, task["id"], "in_progress", date="2026-11-13"), 422)
    assert state(engine) == before
    # Sin fecha, hoy es sábado: no es hábil.
    assert_rejected(
        change(leader, task["id"], "in_progress"),
        422,
        msg_not_a_business_day("martes 17 de noviembre de 2026"),
    )
    assert state(engine) == before


def test_start_now_conflict_on_today_changes_nothing_and_names_the_day(
    fake_clock, login, cid, engine
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    others = [create_ok(owner, cid, start_date="2026-11-09", category=4)["id"] for _ in range(3)]
    waiting = create_ok(owner, cid, start_date="2026-11-26", category=1)
    assert waiting["status"] == "scheduled"
    before = state(engine)
    response = change(leader, waiting["id"], "in_progress")  # trabajaría 13, 17 y 18
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-11-13"
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "viernes 13 de noviembre de 2026"
    )
    assert state(engine) == before
    assert status_changes(engine) == []
    # Cabe cuando una de las tres ya no está activa.
    change_ok(leader, others[0], "closed")
    done = change_ok(leader, waiting["id"], "in_progress")
    assert (done["start_date"], done["end_date"]) == ("2026-11-13", "2026-11-18")
    assert_h8_invariants(engine, d("2026-11-13"))


def test_start_now_conflict_names_the_first_conflicting_day(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    for _ in range(3):  # tres activas del 17 al 19
        create_ok(owner, cid, start_date="2026-11-17", category=1)
    waiting = create_ok(owner, cid, start_date="2026-11-26", category=1)
    before = state(engine)
    response = change(leader, waiting["id"], "in_progress")  # el 13 cabe; el 17 no
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-11-17"
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "martes 17 de noviembre de 2026"
    )
    assert state(engine) == before


def test_a_scheduled_task_whose_start_arrived_cannot_be_started_again(
    fake_clock, login, cid, engine
):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")  # llegó el día de inicio
    response = change(leader, task["id"], "in_progress")
    assert_rejected(response, 409)
    assert status_changes(engine) == []


@pytest.mark.parametrize("target", ["testing", "closed"])
def test_a_scheduled_task_whose_start_arrived_is_treated_as_in_progress(
    fake_clock, login, cid, engine, users, target
):
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task["id"], target)
    assert done["status"] == target
    assert done["end_date"] == "2026-11-19"
    assert [r["entered_on"] for r in runs_full(engine, task["id"])] == (
        [d("2026-11-17")] if target == "testing" else []
    )
    assert status_changes(engine)[-1]["detail"]["to"] == target
    assert_h8_invariants(engine, d("2026-11-17"))


# --- Programada, En desarrollo, Pausada -> Cerrada ------------------------------------------------


@pytest.mark.parametrize("current", ["scheduled", "in_progress"])
def test_closing_keeps_the_end_and_leaves_no_trace_in_tests_or_pauses(
    fake_clock, login, cid, engine, users, current
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task_id = make_in_state(current, owner, cid)
    end_before = db_task(engine, task_id)["end_date"]
    done = change_ok(leader, task_id, "closed")
    assert done["status"] == "closed"
    assert done["end_date"] == end_before.isoformat()
    assert done["pauses"] == [] and done["tests"] == []
    assert db_pauses(engine, task_id) == [] and runs_full(engine, task_id) == []
    assert_matches_listing(leader, done)
    assert_audit(engine, task_id, users[ADMIN_EMAIL], current, "closed", "2026-11-13")
    assert task_id not in gantt_ids(leader, users[DEV_EMAIL])
    assert board_ids(leader) == []
    assert task_id not in {t["id"] for t in leader.get("/tasks").json()}
    assert_h8_invariants(engine, d("2026-11-13"))


def test_closing_with_a_past_date_does_not_move_the_end_of_an_unpaused_task(
    fake_clock, login, cid, engine
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    done = change_ok(leader, task["id"], "closed", date="2026-11-10")
    assert (done["status"], done["end_date"]) == ("closed", "2026-11-17")


@pytest.mark.parametrize("start", ["2026-11-09", "2026-11-17"], ids=["in_progress", "scheduled"])
def test_closing_frees_the_slot(fake_clock, login, cid, engine, start):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    ids = [create_ok(owner, cid, start_date=start, category=4)["id"] for _ in range(3)]
    assert owner.post("/tasks", json=new_task_body(cid)).status_code == 409
    change_ok(leader, ids[0], "closed")
    assert owner.post("/tasks", json=new_task_body(cid)).status_code == 201
    assert_h8_invariants(engine, d("2026-11-13"))


# Pausada -> Cerrada: (pausa previa cerrada, fecha, pausas que quedan, fin).
PAUSED_CLOSE_CASES = {
    "after-the-pause": (False, OMIT, [("2026-11-12", "2026-11-13")], "2026-11-13"),
    "same-day-as-the-pause": (False, "2026-11-12", [], "2026-11-12"),
    "before-the-pause": (False, "2026-11-10", [], "2026-11-10"),
    "before-the-start": (False, "2026-11-06", [], "2026-11-09"),
    "keeps-the-closed-pauses": (
        True,
        OMIT,
        [("2026-11-10", "2026-11-11"), ("2026-11-12", "2026-11-13")],
        "2026-11-13",
    ),
    "drops-only-the-zero-day-pause": (
        True,
        "2026-11-12",
        [("2026-11-10", "2026-11-11")],
        "2026-11-12",
    ),
}


@pytest.mark.parametrize("case", PAUSED_CLOSE_CASES)
def test_closing_a_paused_task_settles_its_open_pause_and_its_end(
    fake_clock, login, cid, engine, users, case
):
    earlier, day, pauses, end = PAUSED_CLOSE_CASES[case]
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    if earlier:
        pause_ok(owner, task["id"], "2026-11-10")
        resume_ok(owner, task["id"], "2026-11-11")
    # En «before-the-start» la pausa empieza el mismo día del inicio.
    pause_ok(owner, task["id"], "2026-11-09" if case == "before-the-start" else "2026-11-12")
    done = change_ok(leader, task["id"], "closed", date=day)
    assert (done["status"], done["end_date"]) == ("closed", end)
    expected = [(d(a), d(b)) for a, b in pauses]
    assert db_pauses(engine, task["id"]) == expected
    assert [(p["paused_on"], p["resumed_on"]) for p in done["pauses"]] == pauses
    assert [p["business_days"] for p in done["pauses"]] == [
        ref_business_days_between(d(a), d(b) - timedelta(days=1)) for a, b in pauses
    ]
    assert done["paused_business_days"] == sum(p["business_days"] for p in done["pauses"])
    assert db_task(engine, task["id"])["end_date"] == d(end)
    assert_audit(
        engine,
        task["id"],
        users[ADMIN_EMAIL],
        "paused",
        "closed",
        day if day is not OMIT else "2026-11-13",
        changed=("end_date",),
    )
    assert_h8_invariants(engine, d("2026-11-13"))


def test_closing_a_paused_task_on_a_later_day_counts_the_pause_until_then(
    fake_clock, login, cid, engine
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    pause_ok(owner, task["id"], "2026-11-12")
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task["id"], "closed")
    # La pausa del 12 al 17 cuenta jueves 12 y viernes 13 (el 16 es festivo): 2 días hábiles.
    assert (done["status"], done["end_date"]) == ("closed", "2026-11-17")
    assert [(p["paused_on"], p["resumed_on"], p["business_days"]) for p in done["pauses"]] == [
        ("2026-11-12", "2026-11-17", 2)
    ]
    assert done["paused_business_days"] == 2


def test_closing_with_a_future_date_is_422(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    before = state(engine)
    assert_rejected(
        change(leader, task["id"], "closed", date="2026-11-14"),
        422,
        "La fecha no puede ser futura.",
    )
    assert state(engine) == before


# --- En desarrollo -> En pruebas --------------------------------------------------------------


def test_the_leader_sends_any_task_to_testing_but_only_the_owner_registers_the_result(
    fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    done = change_ok(leader, task["id"], "testing")
    assert done["status"] == "testing"
    assert done["end_date"] == "2026-11-17"  # no cambia
    assert stripped_tests(done) == [run_entry("2026-11-13", None, None, None, 0)]
    assert_matches_listing(owner, done)
    runs = runs_full(engine, task["id"])
    assert len(runs) == 1 and runs[0]["result"] is None
    assert (runs[0]["registered_by_id"], runs[0]["registered_at"]) == (None, None)
    detail = assert_audit(
        engine, task["id"], users[ADMIN_EMAIL], "in_progress", "testing", "2026-11-13",
        extra=("test_id",),
    )  # fmt: skip
    assert detail["test_id"] == runs[0]["id"]
    assert board_ids(owner) == [task["id"]]
    assert task["id"] not in gantt_ids(owner, users[DEV_EMAIL])
    # El líder no es el responsable: no puede registrar el resultado; el responsable sí.
    assert_rejected(result(leader, task["id"], "passed"), 403, MSG_RESULT_OWNER)
    assert result_ok(owner, task["id"], "passed")["status"] == "closed"
    assert_h8_invariants(engine, d("2026-11-13"))


def test_sending_to_testing_with_a_past_date_and_frees_the_slot(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    ids = [create_ok(owner, cid, start_date="2026-11-09", category=4)["id"] for _ in range(3)]
    assert owner.post("/tasks", json=new_task_body(cid)).status_code == 409
    done = change_ok(leader, ids[0], "testing", date="2026-11-12")
    assert stripped_tests(done) == [run_entry("2026-11-12", None, None, None, 1)]
    assert owner.post("/tasks", json=new_task_body(cid)).status_code == 201


def test_sending_to_testing_rejects_the_same_dates_as_the_owner_does(
    fake_clock, login, cid, engine
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    pause_ok(owner, task["id"], "2026-11-10")
    resume_ok(owner, task["id"], "2026-11-11")
    before = state(engine)
    assert_rejected(
        change(leader, task["id"], "testing", date="2026-11-14"),
        422,
        "La fecha no puede ser futura.",
    )
    assert_rejected(
        change(leader, task["id"], "testing", date="2026-11-06"), 422, MSG_SEND_BEFORE_START
    )
    assert_rejected(
        change(leader, task["id"], "testing", date="2026-11-10"), 422, MSG_SEND_BEFORE_RESUME
    )
    assert state(engine) == before
    done = change_ok(leader, task["id"], "testing", date="2026-11-11")  # igual a la retoma: sirve
    assert stripped_tests(done)[0]["entered_on"] == "2026-11-11"


def test_sending_to_testing_cannot_enter_before_the_last_result(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    send_ok(owner, task["id"], "2026-11-13")
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    change_ok(leader, task["id"], "in_progress")  # la prueba queda cancelada el 17
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    before = state(engine)
    assert_rejected(change(leader, task["id"], "testing", date="2026-11-13"), 422)
    assert state(engine) == before
    done = change_ok(leader, task["id"], "testing", date="2026-11-17")  # igual al resultado: sirve
    assert [t["result"] for t in done["tests"]] == ["cancelled", None]


def test_sending_to_testing_respects_the_limit_of_fifty_tests(
    fake_clock, login, cid, engine, users, admin
):
    def late_task_with_runs(count):
        response = admin.post(
            "/tasks",
            json={
                "title": "t",
                "client_id": cid,
                "type": "bot",
                "category": 4,
                "start_date": "2026-01-05",
            },
        )
        assert response.status_code == 201, response.text
        task_id = response.json()["id"]
        with Session(engine) as db:
            for k in range(count):
                day = date(2026, 1, 6) + timedelta(days=k)
                db.add(
                    TestRun(
                        task_id=task_id,
                        entered_on=day,
                        result="passed",
                        resolved_on=day,
                        registered_by_id=users[ADMIN_EMAIL],
                        registered_at=fake_clock.current,
                    )
                )
            db.commit()
        return task_id

    fits = late_task_with_runs(49)
    done = change_ok(admin, fits, "testing")
    assert len(done["tests"]) == 50
    full = late_task_with_runs(50)
    before = state(engine)
    assert_rejected(change(admin, full, "testing"), 409, MSG_TOO_MANY_TESTS)
    assert state(engine) == before


def test_sending_to_testing_with_a_pending_test_already_open_is_rejected_cleanly(
    fake_clock, login, cid, engine
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    with Session(engine) as db:  # estado incoherente que la API no produce
        db.add(TestRun(task_id=task["id"], entered_on=date(2026, 11, 12)))
        db.commit()
    before = state(engine)
    response = change(leader, task["id"], "testing")
    assert_rejected(response, 409)
    assert state(engine) == before


# --- En pruebas -> En desarrollo («Sacar de pruebas») ---------------------------------------------


def scenario_in_testing(fake_clock, login, cid, with_pause=False):
    """Tarea de categoría 2 que entró a pruebas el viernes 13; devuelve (id, fin)."""
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    end = task["end_date"]
    if with_pause:
        pause_ok(owner, task["id"], "2026-11-10")
        end = resume_ok(owner, task["id"], "2026-11-11")["end_date"]
        assert end == "2026-11-18"
    send_ok(owner, task["id"], "2026-11-13")
    return task["id"], end


def test_taking_a_task_out_of_testing_cancels_the_open_test(fake_clock, login, cid, engine, users):
    task_id, end = scenario_in_testing(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task_id, "in_progress")
    assert done["status"] == "in_progress"
    assert (done["start_date"], done["end_date"]) == ("2026-11-09", end)
    assert (done["type"], done["category"], done["is_overdue"]) == ("bot", 2, False)
    # Del 13 al 17 pasa un día hábil (el 16 es festivo).
    assert stripped_tests(done) == [run_entry("2026-11-13", "2026-11-17", "cancelled", None, 1)]
    assert [t["previous_cycle"] for t in done["tests"]] == [None]
    assert_matches_listing(owner, done)
    [run] = runs_full(engine, task_id)
    assert run["result"] == "cancelled" and run["resolved_on"] == date(2026, 11, 17)
    assert run["registered_by_id"] == users[ADMIN_EMAIL]
    assert run["registered_at"] == at_utc("2026-11-17")
    assert (run["correction_days"], run["previous_cycle"]) == (None, None)
    detail = assert_audit(
        engine, task_id, users[ADMIN_EMAIL], "testing", "in_progress", "2026-11-17",
        extra=("test_id",),
    )  # fmt: skip
    assert detail["test_id"] == run["id"]
    assert board_ids(owner) == []
    assert task_id in gantt_ids(owner, users[DEV_EMAIL])
    assert_h8_invariants(engine, d("2026-11-17"))


def test_a_task_taken_out_of_testing_after_its_end_is_overdue(fake_clock, login, cid, engine):
    task_id, _ = scenario_in_testing(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    done = change_ok(leader, task_id, "in_progress")
    assert (done["end_date"], done["is_overdue"]) == ("2026-11-17", True)


def test_taking_out_of_testing_keeps_the_pauses_of_the_cycle(fake_clock, login, cid, engine):
    task_id, end = scenario_in_testing(fake_clock, login, cid, with_pause=True)
    before = db_pauses(engine, task_id)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task_id, "in_progress")
    assert db_pauses(engine, task_id) == before == [(d("2026-11-10"), d("2026-11-11"))]
    assert (done["end_date"], done["paused_business_days"]) == (end, 1)


def test_the_cancelled_test_may_be_resolved_on_the_entry_day_and_not_before_or_after_today(
    fake_clock, login, cid, engine
):
    task_id, _ = scenario_in_testing(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    before = state(engine)
    assert_rejected(
        change(leader, task_id, "in_progress", date="2026-11-12"), 422, MSG_BEFORE_ENTRY
    )
    assert_rejected(
        change(leader, task_id, "in_progress", date="2026-11-18"),
        422,
        "La fecha no puede ser futura.",
    )
    assert state(engine) == before
    done = change_ok(leader, task_id, "in_progress", date="2026-11-13")
    assert stripped_tests(done) == [run_entry("2026-11-13", "2026-11-13", "cancelled", None, 0)]
    assert done["tests"][0]["business_days"] == 0
    assert listing_of(owner, task_id)["tests"][0]["resolved_on"] == "2026-11-13"


@pytest.mark.parametrize(
    ("others_start", "conflict_day", "spanish"),
    [
        ("2026-11-09", "2026-11-13", "viernes 13 de noviembre de 2026"),
        ("2026-11-17", "2026-11-17", "martes 17 de noviembre de 2026"),
    ],
    ids=["conflict-today", "conflict-later"],
)
def test_taking_out_of_testing_revalidates_the_limit_from_today(
    fake_clock, login, cid, engine, others_start, conflict_day, spanish
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    waiting = create_ok(owner, cid, start_date="2026-11-09", category=4)  # 9 a 13, 17 a 20, 23 a 25
    send_ok(owner, waiting["id"], "2026-11-13")
    category = 4 if others_start == "2026-11-09" else 1
    others = [
        create_ok(owner, cid, start_date=others_start, category=category)["id"] for _ in range(3)
    ]
    before = state(engine)
    response = change(leader, waiting["id"], "in_progress")
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == conflict_day
    assert response.json()["detail"] == conflict_text("Desarrollador 1", spanish)
    assert state(engine) == before  # la prueba sigue abierta
    assert [r["result"] for r in runs_full(engine, waiting["id"])] == [None]
    assert status_changes(engine) == []
    change_ok(leader, others[0], "closed")
    done = change_ok(leader, waiting["id"], "in_progress")
    assert done["status"] == "in_progress"
    assert [r["result"] for r in runs_full(engine, waiting["id"])] == ["cancelled"]
    assert_h8_invariants(engine, d("2026-11-13"))


def test_taking_out_of_testing_needs_an_active_developer(fake_clock, login, cid, engine, users):
    task_id, _ = scenario_in_testing(fake_clock, login, cid)
    deactivate(engine, users[DEV_EMAIL])
    leader = leader_at(fake_clock, login, "2026-11-17")
    before = state(engine)
    assert_rejected(change(leader, task_id, "in_progress"), 422, MSG_NOT_DEVELOPER)
    assert state(engine) == before
    # Cerrarla, en cambio, no exige responsable activo ni revisa el cupo.
    assert change_ok(leader, task_id, "closed")["status"] == "closed"


def test_after_taking_a_task_out_of_testing_the_cycle_continues(fake_clock, login, cid, engine):
    task_id, _ = scenario_in_testing(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    change_ok(leader, task_id, "in_progress")
    sent = send_ok(owner, task_id)  # de nuevo a pruebas, hoy
    assert [t["result"] for t in sent["tests"]] == ["cancelled", None]
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    closed = result_ok(owner, task_id, "passed")
    assert closed["status"] == "closed"
    assert stripped_tests(closed) == [
        run_entry("2026-11-13", "2026-11-17", "cancelled", None, 1),
        run_entry("2026-11-17", "2026-11-18", "passed", None, 1),
    ]
    assert_h8_invariants(engine, d("2026-11-18"))


def test_a_test_that_fails_after_a_cancelled_one_keeps_both_in_the_history(
    fake_clock, login, cid, engine
):
    task_id, _ = scenario_in_testing(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    change_ok(leader, task_id, "in_progress")
    send_ok(owner, task_id)
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    failed = fail_ok(owner, task_id, 2)
    assert (failed["type"], failed["category"], failed["fix_days"]) == ("fix", None, 2)
    runs = runs_full(engine, task_id)
    assert [r["result"] for r in runs] == ["cancelled", "failed"]
    assert runs[0]["previous_cycle"] is None and runs[1]["previous_cycle"] is not None
    assert_h8_invariants(engine, d("2026-11-18"))


# --- En pruebas -> Cerrada --------------------------------------------------------------------


def test_closing_a_task_in_testing_cancels_the_open_test(fake_clock, login, cid, engine, users):
    task_id, end = scenario_in_testing(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    done = change_ok(leader, task_id, "closed")
    assert (done["status"], done["end_date"]) == ("closed", end)
    assert stripped_tests(done) == [run_entry("2026-11-13", "2026-11-17", "cancelled", None, 1)]
    [run] = runs_full(engine, task_id)
    assert run["result"] == "cancelled" and run["resolved_on"] == date(2026, 11, 17)
    assert run["registered_by_id"] == users[ADMIN_EMAIL]
    assert run["registered_at"] == at_utc("2026-11-17")
    assert (run["correction_days"], run["previous_cycle"]) == (None, None)
    detail = assert_audit(
        engine, task_id, users[ADMIN_EMAIL], "testing", "closed", "2026-11-17", extra=("test_id",)
    )
    assert detail["test_id"] == run["id"]
    assert board_ids(owner) == []
    assert task_id not in gantt_ids(owner, users[DEV_EMAIL])
    assert listing_of(owner, task_id)["status"] == "closed"
    assert_h8_invariants(engine, d("2026-11-17"))


def test_closing_a_task_in_testing_rejects_a_date_before_the_entry(fake_clock, login, cid, engine):
    task_id, _ = scenario_in_testing(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-17")
    before = state(engine)
    assert_rejected(change(leader, task_id, "closed", date="2026-11-12"), 422, MSG_BEFORE_ENTRY)
    assert state(engine) == before
    assert change_ok(leader, task_id, "closed", date="2026-11-13")["status"] == "closed"


def test_closing_a_task_in_testing_does_not_check_the_limit(fake_clock, login, cid, engine):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    waiting = create_ok(owner, cid, start_date="2026-11-09", category=4)
    send_ok(owner, waiting["id"], "2026-11-13")
    for _ in range(3):
        create_ok(owner, cid, start_date="2026-11-09", category=4)
    assert change_ok(leader, waiting["id"], "closed")["status"] == "closed"
    assert_h8_invariants(engine, d("2026-11-13"))


# --- Cerrada -> En desarrollo («Reabrir como Fix») ------------------------------------------------


def closed_with_result(fake_clock, login, cid, with_pause=True):
    """Tarea cerrada: aprobada el martes 17 (entró a pruebas el 13), con una pausa del 10 al 11."""
    owner, _ = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(owner, cid)
    if with_pause:
        pause_ok(owner, task["id"], "2026-11-10")
        resume_ok(owner, task["id"], "2026-11-11")
    send_ok(owner, task["id"], "2026-11-13")
    owner, _ = clients_at(fake_clock, login, "2026-11-17")
    assert result_ok(owner, task["id"], "passed")["status"] == "closed"
    return task["id"]


def test_reopening_returns_the_task_as_a_fix_and_keeps_the_old_cycle_only_in_the_audit(
    fake_clock, login, cid, engine, users
):
    task_id = closed_with_result(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    closed = listing_of(leader, task_id)
    assert closed["status"] == "closed"
    done = change_ok(leader, task_id, "in_progress", days=3)
    # Miércoles 18 es hábil: la corrección trabaja 18, 19 y 20.
    assert done["status"] == "in_progress"
    assert (done["type"], done["category"], done["fix_days"]) == ("fix", None, 3)
    assert (done["start_date"], done["end_date"], done["development_days"]) == (
        "2026-11-18",
        "2026-11-20",
        3,
    )
    assert done["pauses"] == [] and done["paused_business_days"] == 0
    assert done["is_overdue"] is False
    assert stripped_tests(done) == [run_entry("2026-11-13", "2026-11-17", "passed", None, 1)]
    assert_matches_listing(owner, done)
    assert db_pauses(engine, task_id) == []
    [run] = runs_full(engine, task_id)
    assert (run["result"], run["correction_days"], run["previous_cycle"]) == ("passed", None, None)
    detail = assert_audit(
        engine, task_id, users[ADMIN_EMAIL], "closed", "in_progress", "2026-11-18",
        changed=("type", "start_date", "end_date"), extra=("previous_cycle",),
    )  # fmt: skip
    assert detail["previous_cycle"] == {
        "type": "bot",
        "category": 2,
        "fix_days": None,
        "start_date": "2026-11-09",
        "end_date": closed["end_date"],
        "paused_business_days": 1,
        "pauses": [{"paused_on": "2026-11-10", "resumed_on": "2026-11-11"}],
    }
    assert task_id in gantt_ids(owner, users[DEV_EMAIL])
    assert board_ids(owner) == []
    assert_h8_invariants(engine, d("2026-11-18"))


# (hoy, fecha, días, inicio, fin, estado, atrasada)
REOPEN_CASES = {
    "business-day": ("2026-11-18", OMIT, 3, "2026-11-18", "2026-11-20", "in_progress", False),
    "same-day-as-the-result": (
        "2026-11-17", OMIT, 1, "2026-11-17", "2026-11-17", "in_progress", False,
    ),
    "weekend-is-scheduled": ("2026-11-21", OMIT, 3, "2026-11-23", "2026-11-25", "scheduled", False),
    "past-date-is-overdue": (
        "2026-11-24", "2026-11-17", 2, "2026-11-17", "2026-11-18", "in_progress", True,
    ),
    "past-saturday-over-a-holiday": (
        "2026-12-07", "2026-12-05", 2, "2026-12-07", "2026-12-09", "in_progress", False,
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", REOPEN_CASES)
def test_reopening_dates_follow_the_business_calendar(fake_clock, login, cid, engine, case):
    today, day, days, start, end, status, overdue = REOPEN_CASES[case]
    task_id = closed_with_result(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, today)
    assert ref_end(d(start), days) == d(end)
    done = change_ok(leader, task_id, "in_progress", days=days, date=day)
    assert (done["start_date"], done["end_date"], done["status"]) == (start, end, status)
    assert (done["fix_days"], done["is_overdue"]) == (days, overdue)
    assert_h8_invariants(engine, d(today))


def test_reopening_before_the_last_test_result_is_422(fake_clock, login, cid, engine):
    task_id = closed_with_result(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    before = state(engine)
    assert_rejected(
        change(leader, task_id, "in_progress", days=3, date="2026-11-16"),
        422,
        MSG_REOPEN_BEFORE_RESULT,
    )
    assert state(engine) == before


def test_reopening_a_task_that_never_had_tests(fake_clock, login, cid, engine, users):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    change_ok(leader, task["id"], "closed")
    done = change_ok(leader, task["id"], "in_progress", days=2)
    assert (done["type"], done["fix_days"], done["tests"]) == ("fix", 2, [])
    assert (done["start_date"], done["end_date"]) == ("2026-11-13", "2026-11-17")
    detail = assert_audit(
        engine, task["id"], users[ADMIN_EMAIL], "closed", "in_progress", "2026-11-13",
        extra=("previous_cycle",),
    )  # fmt: skip
    assert detail["previous_cycle"]["type"] == "bot" and detail["previous_cycle"]["category"] == 1
    # Sin resultados de prueba, la fecha puede ser una pasada, pero no anterior a la creación de la
    # tarea: esta se creó el 10 y se reabre el 13 con fecha del 10.
    early_owner, _ = clients_at(fake_clock, login, "2026-11-10")
    other = make_scheduled(early_owner, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    change_ok(leader, other["id"], "closed")
    past = change_ok(leader, other["id"], "in_progress", days=2, date="2026-11-10")
    assert (past["start_date"], past["end_date"], past["is_overdue"]) == (
        "2026-11-10",
        "2026-11-11",
        True,
    )


@pytest.mark.parametrize("days", [1, 3650])
def test_the_limits_of_the_reopening_days_are_valid(fake_clock, login, cid, engine, days):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    change_ok(leader, task["id"], "closed")
    done = change_ok(leader, task["id"], "in_progress", days=days)
    assert (done["type"], done["fix_days"], done["development_days"]) == ("fix", days, days)
    assert done["end_date"] == ref_end(d("2026-11-13"), days).isoformat()


def test_reopening_with_a_full_assignee_is_a_conflict_and_changes_nothing(
    fake_clock, login, cid, engine
):
    task_id = closed_with_result(fake_clock, login, cid)
    owner, leader = clients_at(fake_clock, login, "2026-11-18")
    others = [create_ok(owner, cid, start_date="2026-11-18", category=4)["id"] for _ in range(3)]
    before = state(engine)
    response = change(leader, task_id, "in_progress", days=3)  # trabajaría 18, 19 y 20
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-11-18"
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "miércoles 18 de noviembre de 2026"
    )
    assert state(engine) == before
    assert db_pauses(engine, task_id) == [(d("2026-11-10"), d("2026-11-11"))]  # no se borraron
    assert db_task(engine, task_id)["status"] == "closed"
    assert status_changes(engine) == []
    change_ok(leader, others[0], "closed")
    assert change_ok(leader, task_id, "in_progress", days=3)["status"] == "in_progress"
    assert_h8_invariants(engine, d("2026-11-18"))


def test_reopening_needs_an_active_developer(fake_clock, login, cid, engine, users):
    task_id = closed_with_result(fake_clock, login, cid)
    deactivate(engine, users[DEV_EMAIL])
    leader = leader_at(fake_clock, login, "2026-11-18")
    before = state(engine)
    assert_rejected(change(leader, task_id, "in_progress", days=3), 422, MSG_NOT_DEVELOPER)
    assert state(engine) == before


def test_a_reopened_task_can_go_through_testing_and_be_reopened_again(
    fake_clock, login, cid, engine, users
):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    change_ok(leader, task["id"], "closed")
    change_ok(leader, task["id"], "in_progress", days=2)  # fix de 2 días: 13 y 17
    change_ok(leader, task["id"], "testing")
    assert result_ok(owner, task["id"], "passed")["status"] == "closed"
    done = change_ok(leader, task["id"], "in_progress", days=1)
    assert (done["type"], done["fix_days"], done["start_date"]) == ("fix", 1, "2026-11-13")
    assert [t["result"] for t in done["tests"]] == ["passed"]
    detail = assert_audit(
        engine, task["id"], users[ADMIN_EMAIL], "closed", "in_progress", "2026-11-13",
        extra=("previous_cycle",),
    )  # fmt: skip
    assert detail["previous_cycle"]["type"] == "fix"
    assert (detail["previous_cycle"]["category"], detail["previous_cycle"]["fix_days"]) == (None, 2)
    assert_h8_invariants(engine, d("2026-11-13"))


# --- Que el desarrollador siga pudiendo lo suyo -----------------------------------------------


def test_the_task_model_stays_the_one_of_the_task_after_every_change(
    fake_clock, login, cid, engine
):
    """Tras cualquier cambio la fila de `tasks` sigue cumpliendo sus restricciones."""
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_scheduled(owner, cid)
    for target, extra in (
        ("in_progress", {}),
        ("testing", {}),
        ("in_progress", {}),
        ("closed", {}),
        ("in_progress", {"days": 2}),
        ("closed", {}),
    ):
        change_ok(leader, task["id"], target, **extra)
        with Session(engine) as db:
            row = db.get(Task, task["id"])
            assert row.status == target
        assert_h8_invariants(engine, d("2026-11-13"))
    assert len(status_changes(engine)) == 6
    assert REASON == status_changes(engine)[0]["detail"]["reason"]
    assert pause_rows(engine, task["id"]) == []
