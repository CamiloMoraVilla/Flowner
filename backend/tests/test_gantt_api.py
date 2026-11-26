"""Pruebas del Gantt por HTTP (H5): `GET /gantt` y `GET /calendar/holidays`.

Calendario (Colombia), calculado a mano. El reloj fijo cae en el lunes festivo 2026-11-16
(04:00 en Bogotá). El rango por defecto empieza el lunes de la semana ANTERIOR a la de hoy:
va del 2026-11-09 al 2026-12-06.

- Noviembre 2026: lun 2 (festivo), 9, (16 festivo), 23, 30; martes 17 ... vie 20; lun 23 ... vie 27.
- Diciembre 2026: mar 1 ... vie 4, lun 7, (mar 8 festivo), mié 9 ... vie 11, lun 14, mar 15.
- Festivos que caen en los rangos usados: 2026-11-16, 2026-12-08, 2026-12-25, 2027-01-01.
"""

from datetime import date, timedelta

import holidays
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app import cli
from app.models import User
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.test_tasks_pauses_api import (
    at,
    create_ok,
    insert_task,
    pause_ok,
    resume_ok,
    set_status,
)

RANGE_MESSAGE = "La fecha debe estar entre 2000-01-01 y 2100-12-31."
HOLIDAY_CARTAGENA = "Independencia de Cartagena (observado)"
TASK_OUT_FIELDS = {
    "id", "title", "description", "type", "category", "fix_days", "development_days", "priority",
    "status", "start_date", "end_date", "is_overdue", "created_at", "client", "assignee",
    "pauses", "paused_business_days",
}  # fmt: skip


# --- Ayudantes ---------------------------------------------------------------------------------


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def gantt(api, **params):
    response = api.get("/gantt", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def row_of(data, user_id):
    return next(row for row in data["rows"] if row["developer"]["id"] == user_id)


def titles(data):
    return {task["title"] for row in data["rows"] for task in row["tasks"]}


def make(api, cid, title, **overrides):
    return create_ok(api, cid, title=title, **overrides)


def seg(kind, first, last):
    return {"kind": kind, "from": first, "to": last}


def add_user(engine, name, email, **flags):
    with Session(engine) as db:
        user = User(name=name, email=email, password_hash="no-se-usa", **flags)
        db.add(user)
        db.commit()
        return user.id


# --- Permisos ----------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/gantt", "/calendar/holidays?year=2026"])
def test_anonymous_users_get_401(anonymous, path):
    assert anonymous.get(path).status_code == 401


def test_any_authenticated_role_can_read(admin, dev):
    assert admin.get("/gantt").status_code == 200
    assert dev.get("/gantt").status_code == 200
    assert dev.get("/calendar/holidays", params={"year": 2026}).status_code == 200


# --- Rango, semanas y navegación ---------------------------------------------------------------


def test_default_range_starts_the_week_before_this_one_and_has_four_weeks(dev):
    data = gantt(dev)
    assert data["range"] == {"from": "2026-11-09", "to": "2026-12-06", "weeks": 4}
    assert data["today"] == "2026-11-16"
    assert data["navigation"] == {
        "previous": "2026-10-12",
        "next": "2026-12-07",
        "today": "2026-11-09",  # «Hoy» vuelve al mismo `from` por defecto
    }
    assert len(data["days"]) == 28


@pytest.mark.parametrize(
    ("start", "monday"),
    [
        ("2026-11-16", "2026-11-16"),  # ya es lunes
        ("2026-11-17", "2026-11-16"),
        ("2026-11-19", "2026-11-16"),
        ("2026-11-21", "2026-11-16"),  # sábado
        ("2026-11-22", "2026-11-16"),  # domingo
        ("2026-11-23", "2026-11-23"),
        ("2027-01-01", "2026-12-28"),  # cruza el año
    ],
)
def test_from_is_adjusted_to_the_monday_of_its_week(dev, start, monday):
    data = gantt(dev, **{"from": start})
    assert data["range"]["from"] == monday
    assert data["days"][0]["date"] == monday
    assert data["today"] == "2026-11-16"


@pytest.mark.parametrize(
    ("weeks", "last_day", "previous", "next_"),
    [
        (2, "2026-11-22", "2026-10-26", "2026-11-23"),
        (4, "2026-12-06", "2026-10-12", "2026-12-07"),
        (8, "2027-01-03", "2026-09-14", "2027-01-04"),
    ],
)
def test_weeks_2_4_and_8(dev, weeks, last_day, previous, next_):
    data = gantt(dev, weeks=weeks)
    assert data["range"] == {"from": "2026-11-09", "to": last_day, "weeks": weeks}
    assert len(data["days"]) == 7 * weeks
    assert data["navigation"] == {"previous": previous, "next": next_, "today": "2026-11-09"}


@pytest.mark.parametrize("weeks", ["3", "0", "a", "", "16", "-4"])
def test_invalid_weeks_are_422(dev, weeks):
    assert dev.get("/gantt", params={"weeks": weeks}).status_code == 422


@pytest.mark.parametrize("start", ["1999-12-31", "2101-01-01", "0001-01-01", "9999-12-31"])
def test_from_outside_2000_2100_is_422_with_the_date_message(dev, start):
    response = dev.get("/gantt", params={"from": start})
    assert response.status_code == 422
    assert response.json()["detail"] == RANGE_MESSAGE


@pytest.mark.parametrize("start", ["2026-13-45", "pronto", "17/11/2026", "2026-02-30"])
def test_malformed_from_is_422(dev, start):
    assert dev.get("/gantt", params={"from": start}).status_code == 422


def test_the_last_page_of_the_valid_range(dev):
    data = gantt(dev, **{"from": "2100-12-31", "weeks": 2})
    assert data["range"]["from"] == "2100-12-27"
    assert data["navigation"]["next"] == "2100-12-27"  # no se sale del rango válido
    assert data["navigation"]["previous"] == "2100-12-13"


def test_the_first_page_of_the_valid_range(dev):
    data = gantt(dev, **{"from": "2000-01-03", "weeks": 4})
    assert data["range"]["from"] == "2000-01-03"
    assert data["navigation"]["previous"] == "2000-01-03"
    assert data["navigation"]["next"] == "2000-01-31"


@pytest.mark.parametrize("weeks", [2, 4, 8])
def test_the_navigation_values_give_contiguous_ranges(dev, weeks):
    current = gantt(dev, weeks=weeks)
    following = gantt(dev, **{"from": current["navigation"]["next"], "weeks": weeks})
    previous = gantt(dev, **{"from": current["navigation"]["previous"], "weeks": weeks})
    assert date.fromisoformat(following["range"]["from"]) == date.fromisoformat(
        current["range"]["to"]
    ) + timedelta(days=1)
    assert date.fromisoformat(previous["range"]["to"]) + timedelta(days=1) == date.fromisoformat(
        current["range"]["from"]
    )
    # Desde otra página, «hoy» sigue siendo el `from` por defecto (el lunes de la semana anterior).
    assert following["navigation"]["today"] == "2026-11-09"
    back_home = gantt(dev, **{"from": following["navigation"]["today"], "weeks": weeks})
    assert back_home["range"] == current["range"]


def test_navigation_from_a_later_page(dev):
    data = gantt(dev, **{"from": "2026-12-14", "weeks": 4})
    assert data["navigation"] == {
        "previous": "2026-11-16",
        "next": "2027-01-11",
        "today": "2026-11-09",
    }


# --- days --------------------------------------------------------------------------------------


def test_days_flag_weekends_and_the_holiday(dev):
    data = gantt(dev)
    days = data["days"]
    for index, day in enumerate(days):
        expected = date(2026, 11, 9) + timedelta(days=index)
        assert day["date"] == expected.isoformat()
        assert day["weekday"] == expected.weekday() == index % 7
        weekend = expected.weekday() >= 5
        assert day["business"] == (not weekend and expected.isoformat() not in HOLIDAYS_IN_28_DAYS)
    by_date = {day["date"]: day for day in days}
    assert by_date["2026-11-16"]["business"] is False
    assert by_date["2026-11-16"]["holiday"] == HOLIDAY_CARTAGENA
    assert by_date["2026-11-21"]["business"] is False  # sábado
    assert by_date["2026-11-22"]["business"] is False  # domingo
    assert by_date["2026-11-17"]["business"] is True
    # Solo los festivos tienen nombre; los fines de semana no festivos van con `null`.
    assert {d["date"] for d in days if d["holiday"] is not None} == HOLIDAYS_IN_28_DAYS
    assert by_date["2026-11-21"]["holiday"] is None
    assert by_date["2026-11-17"]["holiday"] is None


HOLIDAYS_IN_28_DAYS = {"2026-11-16"}  # el 8 de diciembre queda fuera (el rango acaba el 6)


def test_days_over_eight_weeks_name_every_holiday(dev):
    days = gantt(dev, weeks=8)["days"]
    named = {d["date"]: d["holiday"] for d in days if d["holiday"] is not None}
    assert named == {
        "2026-11-16": HOLIDAY_CARTAGENA,
        "2026-12-08": "La Inmaculada Concepción",
        "2026-12-25": "Navidad",
        "2027-01-01": "Año Nuevo",
    }
    # 8 semanas = 40 días entre semana; 4 son festivos.
    assert sum(d["business"] for d in days) == 36
    assert all(not d["business"] for d in days if d["holiday"] is not None)


# --- Filas -------------------------------------------------------------------------------------


def test_rows_list_every_active_developer_ordered_by_name(admin, users):
    data = gantt(admin)
    assert [row["developer"]["name"] for row in data["rows"]] == [
        "Desarrollador 1",
        "Desarrollador 2",
        "Líder",
    ]
    for row in data["rows"]:
        assert row["tasks"] == []
        assert row["lanes"] == 1
    leader = row_of(data, users[ADMIN_EMAIL])["developer"]
    assert leader == {"id": users[ADMIN_EMAIL], "name": "Líder", "is_admin": True}
    assert row_of(data, users[DEV_EMAIL])["developer"]["is_admin"] is False


def test_rows_are_ordered_ignoring_case(admin, engine):
    add_user(engine, "bruno", "bruno@empresa.co", is_developer=True)
    add_user(engine, "Ana", "ana@empresa.co", is_developer=True)
    names = [row["developer"]["name"] for row in gantt(admin)["rows"]]
    assert names == ["Ana", "bruno", "Desarrollador 1", "Desarrollador 2", "Líder"]


def test_inactive_and_non_developer_users_only_appear_with_tasks(admin, cid, engine, users):
    inactive = add_user(engine, "Zoe", "zoe@empresa.co", is_developer=True, is_active=False)
    boss = add_user(engine, "Jefe", "jefe@empresa.co", is_admin=True, is_developer=False)
    without_tasks = {row["developer"]["id"] for row in gantt(admin)["rows"]}
    assert inactive not in without_tasks and boss not in without_tasks

    insert_task(engine, cid, inactive, date(2026, 11, 17), date(2026, 11, 19), "scheduled")
    insert_task(engine, cid, boss, date(2026, 11, 18), date(2026, 11, 20), "scheduled")
    data = gantt(admin)
    assert len(row_of(data, inactive)["tasks"]) == 1
    assert len(row_of(data, boss)["tasks"]) == 1


def test_a_developer_deactivated_through_the_api(admin, cid, users):
    leader_api = admin
    task = make(leader_api, cid, "Tarea de Desarrollador 2", assignee_id=users[DEV2_EMAIL])
    assert (
        leader_api.patch(f"/users/{users[DEV2_EMAIL]}", json={"is_active": False}).status_code
        == 200
    )
    data = gantt(leader_api)
    assert [t["id"] for t in row_of(data, users[DEV2_EMAIL])["tasks"]] == [task["id"]]
    assert users[DEV_EMAIL] in {row["developer"]["id"] for row in data["rows"]}


# --- Qué tareas se incluyen --------------------------------------------------------------------


def test_only_scheduled_in_progress_and_paused_tasks_crossing_the_range_are_included(
    admin, cid, engine, users
):
    dev1, dev2, leader = users[DEV_EMAIL], users[DEV2_EMAIL], users[ADMIN_EMAIL]
    # Incluidas: una Programada, una que toca el último día del rango y una Pausada.
    make(admin, cid, "Programada", assignee_id=dev1, start_date="2026-11-17", category=1)
    make(admin, cid, "Toca el final", assignee_id=dev1, start_date="2026-12-11", category=1)
    paused = make(admin, cid, "Pausada", assignee_id=dev2, start_date="2026-11-09", category=2)
    pause_ok(admin, paused["id"], "2026-11-12")
    # Excluidas por el rango (de la líder para no chocar con el límite de 3).
    make(admin, cid, "Muy antes", assignee_id=leader, start_date="2026-10-05", category=1)
    make(
        admin, cid, "Termina el viernes 13", assignee_id=leader, start_date="2026-11-11", category=1
    )
    make(admin, cid, "Empieza el lunes 14", assignee_id=leader, start_date="2026-12-14", category=1)
    make(admin, cid, "Muy después", assignee_id=leader, start_date="2027-02-01", category=1)
    # Excluidas por el estado.
    testing = make(admin, cid, "En pruebas", assignee_id=dev2, start_date="2026-11-18", category=1)
    closed = make(admin, cid, "Cerrada", assignee_id=dev2, start_date="2026-11-19", category=1)
    set_status(engine, testing["id"], "testing")
    set_status(engine, closed["id"], "closed")

    # Una atrasada se dibuja hasta hoy (el 16): las dos de la líder, que terminaron antes, entran.
    data = gantt(admin)
    # (El rango por defecto acaba el 6 de diciembre: «Toca el final», del 11 al 15, queda fuera.)
    assert titles(data) == {"Programada", "Pausada", "Muy antes", "Termina el viernes 13"}
    leader_titles = {t["title"] for t in row_of(data, leader)["tasks"]}
    assert leader_titles == {"Muy antes", "Termina el viernes 13"}
    assert [t["title"] for t in row_of(data, dev2)["tasks"]] == ["Pausada"]
    assert {t["status"] for row in data["rows"] for t in row["tasks"]} == {
        "scheduled",
        "paused",
        "in_progress",
    }
    # Una página posterior a hoy ya no las toca: solo entran las que llegan a esas fechas.
    later = gantt(admin, **{"from": "2026-12-14", "weeks": 2})
    assert titles(later) == {"Toca el final", "Empieza el lunes 14"}
    december = gantt(admin, **{"from": "2026-12-07", "weeks": 2})
    assert titles(december) == {"Toca el final", "Empieza el lunes 14"}
    # Una página anterior (2 al 15 de noviembre) toca la pausada y las dos atrasadas.
    earlier = gantt(admin, **{"from": "2026-11-02", "weeks": 2})
    assert titles(earlier) == {"Pausada", "Muy antes", "Termina el viernes 13"}


def test_each_task_has_the_task_out_fields_plus_lane_and_segments(admin, cid, users):
    created = make(
        admin,
        cid,
        "Completa",
        assignee_id=users[DEV_EMAIL],
        description="Detalle",
        priority="high",
        start_date="2026-11-17",
        category=1,
    )
    item = row_of(gantt(admin), users[DEV_EMAIL])["tasks"][0]
    assert TASK_OUT_FIELDS <= set(item)
    assert {"lane", "segments"} <= set(item)
    for field in ("id", "title", "description", "start_date", "end_date", "priority", "status"):
        assert item[field] == created[field], field
    assert item["client"] == {"id": cid, "name": "Cliente 1"}
    assert item["assignee"] == {"id": users[DEV_EMAIL], "name": "Desarrollador 1"}
    assert item["pauses"] == [] and item["paused_business_days"] == 0
    assert item["lane"] == 0
    assert item["segments"] == [seg("work", "2026-11-17", "2026-11-19")]


# --- Segmentos ---------------------------------------------------------------------------------


def only_task(api, user_id, **params):
    tasks = row_of(gantt(api, **params), user_id)["tasks"]
    assert len(tasks) == 1
    return tasks[0]


def test_segments_of_the_design_example(fake_clock, login, cid, users):
    # Categoría 2 desde el lunes 23: trabaja 23, 24 y 25, pausa el 26 y 27 (hasta el domingo 29)
    # y retoma el lunes 30: 30 de noviembre, 1 y 2 de diciembre.
    api = at(fake_clock, login, "2026-12-01")
    task = make(api, cid, "Ejemplo", start_date="2026-11-23")
    pause_ok(api, task["id"], "2026-11-26")
    resumed = resume_ok(api, task["id"], "2026-11-30")
    assert resumed["end_date"] == "2026-12-02"
    item = only_task(api, users[DEV_EMAIL], **{"from": "2026-11-23", "weeks": 2})
    assert item["segments"] == [
        seg("work", "2026-11-23", "2026-11-25"),
        seg("pause", "2026-11-26", "2026-11-29"),
        seg("work", "2026-11-30", "2026-12-02"),
    ]
    assert item["segments"][-1]["to"] == item["end_date"]
    assert item["is_overdue"] is False
    assert item["paused_business_days"] == 2


def test_segments_with_several_closed_pauses(fake_clock, login, cid, users):
    # Categoría 3 desde el 23, creada el lunes 7 de diciembre; termina el viernes 11.
    api = at(fake_clock, login, "2026-12-07")
    task = make(api, cid, "Varias pausas", start_date="2026-11-23", category=3)
    pause_ok(api, task["id"], "2026-11-25")
    resume_ok(api, task["id"], "2026-11-30")
    pause_ok(api, task["id"], "2026-12-02")
    resumed = resume_ok(api, task["id"], "2026-12-04")
    assert resumed["end_date"] == "2026-12-11"
    item = only_task(api, users[DEV_EMAIL], **{"from": "2026-11-23", "weeks": 4})
    assert item["segments"] == [
        seg("work", "2026-11-23", "2026-11-24"),
        seg("pause", "2026-11-25", "2026-11-29"),
        seg("work", "2026-11-30", "2026-12-01"),
        seg("pause", "2026-12-02", "2026-12-03"),
        seg("work", "2026-12-04", "2026-12-11"),
    ]


def test_an_open_pause_lasts_until_today(fake_clock, login, cid, users):
    api = at(fake_clock, login, "2026-11-26")
    task = make(api, cid, "Pausada", start_date="2026-11-23")
    pause_ok(api, task["id"], "2026-11-24")
    item = only_task(api, users[DEV_EMAIL], **{"from": "2026-11-23", "weeks": 2})
    assert (item["status"], item["end_date"]) == ("paused", None)
    assert item["segments"] == [
        seg("work", "2026-11-23", "2026-11-23"),
        seg("pause", "2026-11-24", "2026-11-26"),
    ]
    api = at(fake_clock, login, "2026-11-30")
    item = only_task(api, users[DEV_EMAIL], **{"from": "2026-11-23", "weeks": 2})
    assert item["segments"][-1] == seg("pause", "2026-11-24", "2026-11-30")


def test_segments_are_not_cut_to_the_visible_range(fake_clock, login, cid, users):
    api = at(fake_clock, login, "2026-12-01")
    task = make(api, cid, "Larga", start_date="2026-11-23", category=2)
    pause_ok(api, task["id"], "2026-11-26")
    resume_ok(api, task["id"], "2026-11-30")
    # La página 30 de noviembre al 13 de diciembre toca la tarea, pero los segmentos vienen enteros.
    item = only_task(api, users[DEV_EMAIL], **{"from": "2026-11-30", "weeks": 2})
    assert item["segments"][0] == seg("work", "2026-11-23", "2026-11-25")
    assert item["segments"][-1]["to"] == "2026-12-02"


def test_an_overdue_task_is_shown_as_overdue_until_today(fake_clock, login, cid, users):
    api = at(fake_clock, login, "2026-12-01")
    make(api, cid, "Atrasada", start_date="2026-11-17", category=1)
    data = gantt(api, **{"from": "2026-11-16", "weeks": 4})
    item = row_of(data, users[DEV_EMAIL])["tasks"][0]
    assert (item["status"], item["end_date"], item["is_overdue"]) == (
        "in_progress",
        "2026-11-19",
        True,
    )
    # Trabaja del 17 al 19; del 20 de noviembre a hoy (1 de diciembre) va atrasada.
    assert item["segments"] == [
        seg("work", "2026-11-17", "2026-11-19"),
        seg("overdue", "2026-11-20", "2026-12-01"),
    ]
    assert item["segments"][-1]["to"] == data["today"]


def test_an_overdue_task_that_ended_weeks_ago_is_in_the_default_gantt(
    fake_clock, login, cid, users
):
    api = at(fake_clock, login, "2026-12-14")
    make(api, cid, "Muy atrasada", start_date="2026-11-17", category=1)  # terminó el 19
    item = only_task(api, users[DEV_EMAIL])  # rango por defecto: desde el lunes 14 de diciembre
    assert item["is_overdue"] is True
    assert item["segments"][-1] == seg("overdue", "2026-11-20", "2026-12-14")


def test_an_overdue_task_with_a_closed_pause_ends_with_an_overdue_segment(
    fake_clock, login, cid, users
):
    api = at(fake_clock, login, "2026-12-01")
    task = make(api, cid, "Atrasada con pausa", start_date="2026-11-17", category=1)
    pause_ok(api, task["id"], "2026-11-18")
    resumed = resume_ok(api, task["id"], "2026-11-20")
    assert resumed["end_date"] == "2026-11-23"  # trabaja 17, 20 y 23
    item = only_task(api, users[DEV_EMAIL], **{"from": "2026-11-16", "weeks": 4})
    assert item["is_overdue"] is True
    assert item["segments"] == [
        seg("work", "2026-11-17", "2026-11-17"),
        seg("pause", "2026-11-18", "2026-11-19"),
        seg("work", "2026-11-20", "2026-11-23"),
        seg("overdue", "2026-11-24", "2026-12-01"),
    ]


def test_a_task_with_an_open_pause_has_no_overdue_segment(fake_clock, login, cid, users):
    api = at(fake_clock, login, "2026-12-01")
    task = make(api, cid, "Pausada atrasada", start_date="2026-11-17", category=1)
    pause_ok(api, task["id"], "2026-11-24")  # después de su fin (el 19)
    item = only_task(api, users[DEV_EMAIL], **{"from": "2026-11-16", "weeks": 4})
    assert (item["status"], item["is_overdue"]) == ("paused", False)
    assert item["segments"] == [
        seg("work", "2026-11-17", "2026-11-23"),
        seg("pause", "2026-11-24", "2026-12-01"),
    ]


# --- Carriles ----------------------------------------------------------------------------------


def test_three_simultaneous_tasks_use_three_lanes(dev, cid, users):
    ids = [make(dev, cid, f"Simultánea {n}", start_date="2026-11-17")["id"] for n in range(3)]
    row = row_of(gantt(dev), users[DEV_EMAIL])
    assert row["lanes"] == 3
    lanes = {t["id"]: t["lane"] for t in row["tasks"]}
    assert lanes == {ids[0]: 0, ids[1]: 1, ids[2]: 2}


def test_chained_tasks_share_one_lane(dev, cid, users):
    for title, start in (("Uno", "2026-11-17"), ("Dos", "2026-11-20"), ("Tres", "2026-11-25")):
        make(dev, cid, title, start_date=start, category=1)  # 17-19, 20-24 y 25-27
    row = row_of(gantt(dev), users[DEV_EMAIL])
    assert row["lanes"] == 1
    assert [t["lane"] for t in row["tasks"]] == [0, 0, 0]
    assert [t["title"] for t in row["tasks"]] == ["Uno", "Dos", "Tres"]  # por inicio


def test_a_paused_task_overlapping_another_takes_its_own_lane(fake_clock, login, cid, users):
    api = at(fake_clock, login, "2026-11-18")
    paused = make(api, cid, "Pausada", start_date="2026-11-09", category=2)
    pause_ok(api, paused["id"], "2026-11-12")  # tramo del 9 al 18 (hoy)
    overlapping = make(api, cid, "Solapada", start_date="2026-11-13")  # 13, 17 y 18
    row = row_of(gantt(api), users[DEV_EMAIL])
    lanes = {t["title"]: t["lane"] for t in row["tasks"]}
    assert lanes == {"Pausada": 0, "Solapada": 1}
    assert row["lanes"] == 2
    assert overlapping["status"] == "in_progress"


def test_a_row_can_have_more_than_three_lanes_because_of_paused_tasks(
    fake_clock, login, cid, users
):
    api = at(fake_clock, login, "2026-11-18")
    paused = make(api, cid, "Pausada", start_date="2026-11-09", category=2)
    pause_ok(api, paused["id"], "2026-11-12")  # el tramo llega hasta hoy, el 18
    for number in range(3):  # tres activas el 17, 18 y 19: caben porque la pausada no cuenta
        make(api, cid, f"Activa {number}", start_date="2026-11-17")
    row = row_of(gantt(api), users[DEV_EMAIL])
    assert row["lanes"] == 4
    assert sorted(t["lane"] for t in row["tasks"]) == [0, 1, 2, 3]
    assert {t["title"]: t["lane"] for t in row["tasks"]}["Pausada"] == 0


def test_an_overdue_task_occupies_its_lane_until_today(dev, cid, users):
    # Atrasada del 9 al 11 (hoy es el 16): su tramo llega al 16 y choca con otra que empieza el 13.
    make(dev, cid, "Atrasada", start_date="2026-11-09", category=1)
    make(dev, cid, "Empieza antes de hoy", start_date="2026-11-13", category=1)  # 13, 17 y 18
    row = row_of(gantt(dev), users[DEV_EMAIL])
    assert {t["title"]: t["lane"] for t in row["tasks"]} == {
        "Atrasada": 0,
        "Empieza antes de hoy": 1,
    }
    assert row["lanes"] == 2


def test_lanes_are_assigned_per_developer(admin, cid, users):
    for developer in (DEV_EMAIL, DEV2_EMAIL):
        for number in range(2):
            make(admin, cid, f"{developer} {number}", assignee_id=users[developer])
    data = gantt(admin)
    assert row_of(data, users[DEV_EMAIL])["lanes"] == 2
    assert row_of(data, users[DEV2_EMAIL])["lanes"] == 2
    assert row_of(data, users[ADMIN_EMAIL])["lanes"] == 1


# --- Rendimiento -------------------------------------------------------------------------------


def select_statements(engine, call):
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany, sink=statements):
        sink.append(statement.lower())

    event.listen(engine, "before_cursor_execute", record)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return statements


def test_the_number_of_queries_does_not_grow_with_the_tasks(admin, cid, engine, users):
    starts = ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20", "2026-11-23", "2026-11-24"]
    starts += ["2026-11-25", "2026-11-26"]
    counts = []
    for batch in (starts[:2], starts[2:]):
        for start in batch:
            make(
                admin, cid, f"Fix {start}", type="fix", category=None, fix_days=1, start_date=start
            )
        statements = select_statements(engine, lambda: gantt(admin))
        selects = [s for s in statements if s.lstrip().startswith("select")]
        counts.append(
            (
                len(statements),
                sum(1 for s in selects if "from tasks" in s),
                sum(1 for s in selects if "from pauses" in s and "from tasks" not in s),
            )
        )
    assert len(titles(gantt(admin))) == 8
    assert counts[0] == counts[1], counts
    assert counts[1][1] == 1 and counts[1][2] == 1, counts  # una consulta de tareas y una de pausas


# --- GET /calendar/holidays --------------------------------------------------------------------


def expected_holidays(year):
    library = holidays.country_holidays("CO", years=year)
    return [{"date": day.isoformat(), "name": name} for day, name in sorted(library.items())]


@pytest.mark.parametrize("year", [2026, 2027])
def test_holidays_of_the_year(dev, year):
    response = dev.get("/calendar/holidays", params={"year": year})
    assert response.status_code == 200
    listed = response.json()
    assert len(listed) == 19
    assert listed == expected_holidays(year)
    assert [h["date"] for h in listed] == sorted(h["date"] for h in listed)
    assert listed[0] == {"date": f"{year}-01-01", "name": "Año Nuevo"}
    assert listed[-1] == {"date": f"{year}-12-25", "name": "Navidad"}


def test_holidays_include_the_observed_names_by_hand(dev):
    in_2026 = dev.get("/calendar/holidays", params={"year": 2026}).json()
    assert {"date": "2026-11-16", "name": HOLIDAY_CARTAGENA} in in_2026
    assert {"date": "2026-11-02", "name": "Día de Todos los Santos (observado)"} in in_2026
    assert {"date": "2026-12-08", "name": "La Inmaculada Concepción"} in in_2026
    in_2027 = dev.get("/calendar/holidays", params={"year": 2027}).json()
    assert {"date": "2027-01-11", "name": "Día de los Reyes Magos (observado)"} in in_2027


@pytest.mark.parametrize("year", ["1999", "2101", "abc", "0", "-5", "2026.5", ""])
def test_invalid_holiday_years_are_422(dev, year):
    assert dev.get("/calendar/holidays", params={"year": year}).status_code == 422


@pytest.mark.parametrize("year", [2000, 2100])
def test_the_limit_years_are_valid(dev, year):
    response = dev.get("/calendar/holidays", params={"year": year})
    assert response.status_code == 200
    assert len(response.json()) > 10


# --- seed-demo ---------------------------------------------------------------------------------


@pytest.fixture
def demo(engine, monkeypatch, new_client):
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    response = client.post(
        "/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD}
    )
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def demo_tasks(data):
    return {t["title"]: (row, t) for row in data["rows"] for t in row["tasks"]}


def test_the_demo_gantt_shows_simultaneous_tasks_both_pauses_and_the_holiday(demo):
    data = gantt(demo)
    assert any(day["holiday"] == HOLIDAY_CARTAGENA for day in data["days"])
    by_name = {row["developer"]["name"]: row for row in data["rows"]}
    assert by_name["Ana Desarrolladora"]["lanes"] == 3
    tasks = demo_tasks(data)

    _, carla = tasks["Bot de nómina"]  # pausa cerrada del 12 al 15 (retomó el lunes 16)
    assert [s["kind"] for s in carla["segments"]] == ["work", "pause", "work"]
    assert carla["segments"][1] == seg("pause", "2026-11-12", "2026-11-15")
    assert carla["segments"][-1]["to"] == carla["end_date"] == "2026-11-24"

    _, bruno = tasks["Bot de reportes"]  # pausa abierta desde el 11 hasta hoy, el 16
    assert bruno["status"] == "paused" and bruno["end_date"] is None
    assert [s["kind"] for s in bruno["segments"]] == ["work", "pause"]
    assert bruno["segments"][-1] == seg("pause", "2026-11-11", "2026-11-16")

    assert any(t["type"] == "fix" for _, t in tasks.values())


def test_the_demo_gantt_shows_the_overdue_task_until_today(demo):
    for params in ({}, {"from": "2026-11-02", "weeks": 2}):
        row, late = demo_tasks(gantt(demo, **params))["Bot de cobranzas"]
        assert late["is_overdue"] is True and late["status"] == "in_progress"
        assert row["developer"]["name"] == "Carla Desarrolladora"
        assert late["client"]["name"] == "Cliente Gamma"
        # Empieza el lunes 9 (semana anterior): trabaja 9 a 11 y va atrasada del 12 al 16 (hoy).
        assert late["segments"] == [
            seg("work", "2026-11-09", "2026-11-11"),
            seg("overdue", "2026-11-12", "2026-11-16"),
        ]


def test_the_demo_users_exist_for_the_gantt_rows(demo, engine):
    with Session(engine) as db:
        names = set(db.scalars(select(User.name)))
    assert {row["developer"]["name"] for row in gantt(demo)["rows"]} <= names
