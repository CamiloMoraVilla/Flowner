"""Endurecimiento de H6: reasignar en pruebas, límite con «hoy» no hábil, Programadas vencidas,
`previous_cycle`, topes, fechas encadenadas, responsable inválido y datos de demostración.

Calendario (Colombia), calculado a mano. Noviembre 2026: lun 9, mar 10, mié 11, jue 12, vie 13,
(sáb 14, dom 15), lun 16 festivo, mar 17, mié 18, jue 19, vie 20, (sáb 21, dom 22), lun 23, mar 24,
mié 25, jue 26. Octubre 2026: jue 1, vie 2, lun 5, mar 6, mié 7 (el lunes 12 es festivo).
"""

from datetime import UTC, date, datetime, timedelta

import holidays
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.models import TestRun, User
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.test_gantt_api import add_user, gantt, row_of
from tests.test_tasks_pauses_api import (
    at,
    audit_entries,
    conflict_text,
    create_ok,
    pause_ok,
    resume,
    resume_ok,
)
from tests.test_testing_api import (
    assert_invariants,
    fail_ok,
    list_tasks,
    result,
    result_ok,
    runs_of,
    send,
    send_ok,
    snapshot,
)

MSG_BAD_ASSIGNEE = "El responsable debe ser un desarrollador activo."
MSG_OTHER_ASSIGNEE = "No tienes permiso para asignar tareas a otra persona."
MSG_CALENDAR_LOCKED = "No se puede cambiar el calendario de una tarea en pruebas o cerrada."
MSG_MAX_TESTS = "La tarea ya tiene el máximo de 50 pruebas."
MSG_START_BEFORE_RESULT = (
    "La fecha de inicio no puede ser anterior al resultado de la última prueba."
)
MSG_SEND_BEFORE_RESULT = (
    "La fecha de ingreso a pruebas no puede ser anterior al resultado de la prueba anterior."
)

SPANISH = {
    "2026-11-17": "martes 17 de noviembre de 2026",
    "2026-11-18": "miércoles 18 de noviembre de 2026",
    "2026-11-23": "lunes 23 de noviembre de 2026",
    "2026-11-26": "jueves 26 de noviembre de 2026",
}


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def patch(api, task_id, **body):
    return api.patch(f"/tasks/{task_id}", json=body)


# --- 1. El líder reasigna una tarea en pruebas -------------------------------------------------


def test_the_leader_recovers_tasks_in_testing_of_a_deactivated_assignee(
    fake_clock, login, cid, engine, users
):
    dev1, dev2, leader = users[DEV_EMAIL], users[DEV2_EMAIL], users[ADMIN_EMAIL]
    api = at(fake_clock, login, "2026-11-13")
    admin_api = login(ADMIN_EMAIL)
    first = create_ok(api, cid, start_date="2026-11-09", category=2)
    second = create_ok(api, cid, start_date="2026-11-09", category=2)
    fix = create_ok(api, cid, type="fix", category=None, fix_days=3, start_date="2026-11-09")
    for task in (first, second, fix):
        send_ok(api, task["id"])

    # Un desarrollador no reasigna ni siquiera su propia tarea.
    forbidden = patch(api, first["id"], assignee_id=dev2)
    assert (forbidden.status_code, forbidden.json()["detail"]) == (403, MSG_OTHER_ASSIGNEE)
    # El resto de campos de calendario siguen bloqueados, también junto a `assignee_id`.
    for task_id, body in (
        (first["id"], {"start_date": "2026-11-12"}),
        (first["id"], {"category": 3}),
        (fix["id"], {"fix_days": 5}),
        (first["id"], {"assignee_id": dev2, "category": 3}),
    ):
        locked = patch(admin_api, task_id, **body)
        assert (locked.status_code, locked.json()["detail"]) == (409, MSG_CALENDAR_LOCKED), body
    assert list_tasks(admin_api)[0]["assignee"]["id"] == dev1

    # El nuevo responsable (dev2) ya tiene tres tareas simultáneas: el límite no se revisa.
    for _ in range(3):
        create_ok(admin_api, cid, assignee_id=dev2, start_date="2026-11-09", category=4)
    assert admin_api.patch(f"/users/{dev1}", json={"is_active": False}).status_code == 200

    inactive = add_user(
        engine, "Inactivo", "inactivo@empresa.co", is_developer=True, is_active=False
    )
    boss = add_user(engine, "Jefe", "jefe@empresa.co", is_admin=True, is_developer=False)
    before = snapshot(engine)
    for assignee_id in (9999, inactive, boss):
        response = patch(admin_api, first["id"], assignee_id=assignee_id)
        assert (response.status_code, response.json()["detail"]) == (422, MSG_BAD_ASSIGNEE)
    assert snapshot(engine) == before

    moved = patch(admin_api, first["id"], assignee_id=dev2)
    assert moved.status_code == 200, moved.text
    assert moved.json()["assignee"]["id"] == dev2
    assert moved.json()["status"] == "testing" and moved.json()["end_date"] == first["end_date"]
    updates = audit_entries(engine, "task.updated")
    assert updates[-1]["entity_id"] == first["id"]
    assert updates[-1]["detail"]["changes"]["assignee_id"] == [dev1, dev2]

    # El nuevo responsable registra el resultado y el líder recupera las demás.
    assert result_ok(login(DEV2_EMAIL), first["id"], "passed")["status"] == "closed"
    assert patch(admin_api, second["id"], assignee_id=leader).status_code == 200
    failed = fail_ok(admin_api, second["id"], 2)  # la líder es ahora la responsable
    assert failed["type"] == "fix" and failed["assignee"]["id"] == leader
    assert patch(admin_api, fix["id"], assignee_id=leader).status_code == 200
    assert result_ok(admin_api, fix["id"], "passed")["status"] == "closed"
    assert_invariants(engine)


# --- 2 y 3. Límite con «hoy» no hábil y Programadas vencidas -----------------------------------

OLD = {"start": "2026-10-01", "sent": "2026-10-05", "paused": "2026-10-02", "resumed": "2026-10-06",
       "failed": "2026-10-06"}  # fmt: skip
PROGRAMMED = {"start": "2026-11-09", "sent": "2026-11-12", "paused": "2026-11-10",
              "resumed": "2026-11-11", "failed": "2026-11-13"}  # fmt: skip


def crowded(fake_clock, login, cid, users, today, dates, group_start, later=None):
    """Ana con tres tareas que ocupan el cupo, más una en pruebas, una pausada y una de Beto."""
    api = at(fake_clock, login, today)
    admin_api = login(ADMIN_EMAIL)
    waiting = create_ok(api, cid, start_date=dates["start"], category=1)["id"]
    send_ok(api, waiting, dates["sent"])
    stopped = create_ok(api, cid, start_date=dates["start"], category=1)["id"]
    pause_ok(api, stopped, dates["paused"])
    other = create_ok(
        admin_api, cid, assignee_id=users[DEV2_EMAIL], start_date=dates["start"], category=1
    )["id"]
    for _ in range(3):
        create_ok(api, cid, start_date=group_start, category=1)
    if later is not None:
        api = at(fake_clock, login, later)
        admin_api = login(ADMIN_EMAIL)
    return api, admin_api, {"waiting": waiting, "stopped": stopped, "other": other}


def attempt(operation, api, admin_api, ids, users, cid, dates, new_start):
    if operation == "create":
        body = {
            "title": "Cuarta",
            "client_id": cid,
            "type": "bot",
            "category": 1,
            "start_date": new_start,
        }
        return api.post("/tasks", json=body)
    if operation == "resume":
        return resume(api, ids["stopped"], date=dates["resumed"])
    if operation == "patch":
        return patch(admin_api, ids["other"], assignee_id=users[DEV_EMAIL])
    return result(api, ids["waiting"], "failed", correction_days=1, date=dates["failed"])


OPERATIONS = ["create", "resume", "patch", "fail"]


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize(
    ("today", "conflict_day"),
    [
        ("2026-11-18", "2026-11-18"),  # miércoles hábil
        ("2026-11-22", "2026-11-23"),  # domingo: el primer día hábil es el lunes 23
        ("2026-11-16", "2026-11-17"),  # lunes festivo: el primero hábil es el martes 17
    ],
)
def test_overdue_tasks_fill_the_slot_from_the_first_business_day_on_or_after_today(
    fake_clock, login, cid, engine, users, operation, today, conflict_day
):
    api, admin_api, ids = crowded(fake_clock, login, cid, users, today, OLD, OLD["start"])
    before = snapshot(engine)
    response = attempt(operation, api, admin_api, ids, users, cid, OLD, OLD["start"])
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == conflict_day
    assert response.json()["detail"] == conflict_text("Desarrollador 1", SPANISH[conflict_day])
    assert response.json()["conflict_day"] >= today
    assert snapshot(engine) == before


@pytest.mark.parametrize("operation", OPERATIONS)
def test_scheduled_tasks_whose_start_passed_still_fill_the_slot_without_a_promotion(
    fake_clock, login, cid, engine, users, operation
):
    # El miércoles 18 Ana crea tres Programadas desde el jueves 19 (fin el 23); nadie lista
    # nada y el reloj salta al jueves 26: siguen ocupando el cupo del día de hoy.
    api, admin_api, ids = crowded(
        fake_clock, login, cid, users, "2026-11-18", PROGRAMMED, "2026-11-19", later="2026-11-26"
    )
    before = snapshot(engine)
    response = attempt(operation, api, admin_api, ids, users, cid, PROGRAMMED, "2026-11-26")
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-11-26"
    assert response.json()["detail"] == conflict_text("Desarrollador 1", SPANISH["2026-11-26"])
    assert snapshot(engine) == before


# --- 4. previous_cycle en TaskOut.tests --------------------------------------------------------

SUMMARY_KEYS = {"type", "category", "fix_days", "start_date", "end_date", "paused_business_days"}


def cycle_with_a_three_day_pause(fake_clock, login, cid):
    """Categoría 2 desde el lunes 9, pausada del 10 al 12 (retoma el 13): termina el 20."""
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    pause_ok(api, task["id"], "2026-11-10")
    resumed = resume_ok(api, task["id"], "2026-11-13")
    assert resumed["end_date"] == "2026-11-20"  # trabaja 9, 13, 17, 18, 19 y 20
    assert resumed["paused_business_days"] == 3  # 10, 11 y 12
    send_ok(api, task["id"], "2026-11-13")
    return task["id"]


def summary():
    return {
        "type": "bot",
        "category": 2,
        "fix_days": None,
        "start_date": "2026-11-09",
        "end_date": "2026-11-20",
        "paused_business_days": 3,
    }


def previous_cycles(task):
    return [t["previous_cycle"] for t in task["tests"]]


def test_previous_cycle_is_null_for_open_and_passed_tests_and_a_summary_for_failed_ones(
    fake_clock, login, cid, engine
):
    task_id = cycle_with_a_three_day_pause(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-13")
    assert previous_cycles(list_tasks(api)[0]) == [None]  # prueba abierta

    api = at(fake_clock, login, "2026-11-17")
    failed = fail_ok(api, task_id, 3)
    assert previous_cycles(failed) == [summary()]
    assert set(failed["tests"][0]["previous_cycle"]) == SUMMARY_KEYS  # sin lista de pausas

    api = at(fake_clock, login, "2026-11-18")
    again = send_ok(api, task_id)
    assert previous_cycles(again) == [summary(), None]
    api = at(fake_clock, login, "2026-11-19")
    closed = result_ok(api, task_id, "passed")
    assert previous_cycles(closed) == [summary(), None]  # la aprobada no lleva resumen


def test_previous_cycle_appears_in_every_route(fake_clock, login, cid, engine, users):
    task_id = cycle_with_a_three_day_pause(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-17")
    fail_ok(api, task_id, 3)
    api = at(fake_clock, login, "2026-11-18")
    send_ok(api, task_id)  # de nuevo en pruebas: ahora hay una fallida y una abierta
    expected = [summary(), None]

    assert previous_cycles(list_tasks(api)[0]) == expected
    board = api.get("/testing").json()
    assert previous_cycles(board[0]["task"]) == expected
    assert patch(api, task_id, title="Renombrada").status_code == 200
    assert previous_cycles(patch(api, task_id, title="Otra").json()) == expected

    api = at(fake_clock, login, "2026-11-19")
    closed = result_ok(api, task_id, "passed")
    assert previous_cycles(closed) == expected
    in_gantt = [
        t for t in row_of(gantt(api, weeks=4), users[DEV_EMAIL])["tasks"] if t["id"] == task_id
    ]
    assert in_gantt == []  # cerrada: ya no se dibuja


def test_previous_cycle_in_the_gantt_and_the_pause_routes(fake_clock, login, cid, users):
    task_id = cycle_with_a_three_day_pause(fake_clock, login, cid)
    api = at(fake_clock, login, "2026-11-17")
    fail_ok(api, task_id, 5)  # corrección: 17, 18, 19, 20 y 23
    api = at(fake_clock, login, "2026-11-19")
    in_gantt = [t for t in row_of(gantt(api), users[DEV_EMAIL])["tasks"] if t["id"] == task_id][0]
    assert previous_cycles(in_gantt) == [summary()]
    assert previous_cycles(pause_ok(api, task_id, "2026-11-18")) == [summary()]
    assert previous_cycles(resume_ok(api, task_id, "2026-11-19")) == [summary()]


# --- 5. Tope de 50 pruebas por tarea -----------------------------------------------------------


def task_with_closed_tests(fake_clock, login, cid, engine, users, count):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=4)
    with Session(engine) as db:
        for _ in range(count):
            db.add(
                TestRun(
                    task_id=task["id"],
                    entered_on=date(2026, 11, 2),
                    result="passed",
                    resolved_on=date(2026, 11, 2),
                    registered_by_id=users[DEV_EMAIL],
                    registered_at=datetime(2026, 11, 2, 15, 0, tzinfo=UTC),
                )
            )
        db.commit()
    return api, task["id"]


def test_the_51st_test_is_rejected(fake_clock, login, cid, engine, users):
    api, task_id = task_with_closed_tests(fake_clock, login, cid, engine, users, 50)
    before = snapshot(engine)
    response = send(api, task_id)
    assert (response.status_code, response.json()["detail"]) == (409, MSG_MAX_TESTS)
    assert snapshot(engine) == before
    assert audit_entries(engine, "task.sent_to_testing") == []


def test_the_50th_test_is_accepted(fake_clock, login, cid, engine, users):
    api, task_id = task_with_closed_tests(fake_clock, login, cid, engine, users, 49)
    sent = send_ok(api, task_id)
    assert sent["status"] == "testing" and len(sent["tests"]) == 50
    assert len(runs_of(engine, task_id)) == 50


# --- 6. Fechas encadenadas con el resultado anterior -------------------------------------------


def test_the_start_date_cannot_precede_the_last_result(fake_clock, login, cid, engine):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    send_ok(api, task["id"], "2026-11-11")
    api = at(fake_clock, login, "2026-11-17")
    failed = fail_ok(api, task["id"], 2, day="2026-11-12")  # corrección desde el jueves 12
    assert (failed["start_date"], failed["end_date"]) == ("2026-11-12", "2026-11-13")

    before = snapshot(engine)
    early = patch(api, task["id"], start_date="2026-11-11")
    assert (early.status_code, early.json()["detail"]) == (422, MSG_START_BEFORE_RESULT)
    assert snapshot(engine) == before
    later = patch(api, task["id"], start_date="2026-11-13")
    assert later.status_code == 200, later.text
    assert (later.json()["start_date"], later.json()["end_date"]) == ("2026-11-13", "2026-11-17")
    equal = patch(api, task["id"], start_date="2026-11-12")  # igual al resultado: vale
    assert equal.status_code == 200, equal.text
    assert equal.json()["start_date"] == "2026-11-12"


def test_the_entry_cannot_precede_the_result_of_the_previous_test(
    fake_clock, login, cid, engine, users
):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=4)
    with Session(engine) as db:  # una prueba anterior resuelta el 12 (dato que la API no produce)
        db.add(
            TestRun(
                task_id=task["id"],
                entered_on=date(2026, 11, 10),
                result="passed",
                resolved_on=date(2026, 11, 12),
                registered_by_id=users[DEV_EMAIL],
                registered_at=datetime(2026, 11, 12, 15, 0, tzinfo=UTC),
            )
        )
        db.commit()
    before = snapshot(engine)
    response = send(api, task["id"], date="2026-11-11")
    assert (response.status_code, response.json()["detail"]) == (422, MSG_SEND_BEFORE_RESULT)
    assert snapshot(engine) == before
    assert send_ok(api, task["id"], "2026-11-12")["status"] == "testing"  # igual: vale


# --- 7. Fallar con un responsable inválido -----------------------------------------------------


def waiting_task(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, start_date="2026-11-09", category=2)
    send_ok(api, task["id"])
    return api, task["id"]


@pytest.mark.parametrize("change", ["inactive", "no-developer-role"])
def test_failing_with_an_invalid_assignee_is_422_but_passing_is_allowed(
    fake_clock, login, cid, engine, users, change
):
    api, task_id = waiting_task(fake_clock, login, cid)
    second = create_ok(api, cid, start_date="2026-11-09", category=2)["id"]
    send_ok(api, second)
    with Session(engine) as db:  # se cambia el estado directamente en la base
        user = db.get(User, users[DEV_EMAIL])
        if change == "inactive":
            user.is_active = False
        else:
            user.is_admin, user.is_developer = True, False
        db.commit()
    before = snapshot(engine)
    response = result(api, task_id, "failed", correction_days=2)
    if change == "inactive":
        # Un desactivado ya no tiene sesión válida: ni siquiera llega a la regla de negocio.
        assert response.status_code == 401, response.text
    else:
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == MSG_BAD_ASSIGNEE
    assert snapshot(engine) == before
    assert audit_entries(engine, "task.test_failed") == []
    if change == "no-developer-role":  # el desactivado ya no puede llamar; este sí
        assert result_ok(api, second, "passed")["status"] == "closed"
        assert_invariants(engine)


def test_reassigning_with_the_leader_makes_failing_and_passing_work_again(
    fake_clock, login, cid, engine, users
):
    api, task_id = waiting_task(fake_clock, login, cid)
    other = create_ok(api, cid, start_date="2026-11-09", category=2)["id"]
    send_ok(api, other)
    admin_api = login(ADMIN_EMAIL)
    assert (
        admin_api.patch(f"/users/{users[DEV_EMAIL]}", json={"is_active": False}).status_code == 200
    )
    for task in (task_id, other):
        assert patch(admin_api, task, assignee_id=users[DEV2_EMAIL]).status_code == 200
    new_owner = login(DEV2_EMAIL)
    assert fail_ok(new_owner, task_id, 2)["type"] == "fix"
    assert result_ok(new_owner, other, "passed")["status"] == "closed"
    assert_invariants(engine)


# --- 8. seed-demo: ingresos en días hábiles y conteos en tres relojes --------------------------

_CO = holidays.country_holidays("CO", years=range(2025, 2028))


@pytest.mark.parametrize("today", ["2026-11-16", "2026-11-18", "2026-11-21"])
def test_the_demo_testing_board_has_business_day_entries_and_4_2_0_counts(
    fake_clock, engine, monkeypatch, new_client, today
):
    year, month, number = (int(part) for part in today.split("-"))
    fake_clock.current = datetime(year, month, number, 9, 0, tzinfo=UTC)
    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    login = client.post(
        "/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD}
    )
    assert login.status_code == 200
    board = client.get("/testing").json()
    assert [i["business_days_in_testing"] for i in board] == [4, 2, 0]
    for item in board:
        entered = date.fromisoformat(item["entered_on"])
        assert entered.weekday() < 5 and entered not in _CO, item["entered_on"]
        assert entered <= date(year, month, number)
        assert (date(year, month, number) - entered) <= timedelta(days=14)
    assert len({i["task"]["assignee"]["id"] for i in board}) == 3
    assert sorted(i["task"]["title"] for i in board) == ["Bot G", "Bot H", "Bot I"]
