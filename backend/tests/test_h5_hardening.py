"""Endurecimiento de H5: rango por defecto, orden de filas, texto, preview-end, tareas enormes,
navegación acotada y conteo de días hábiles aritmético.

Calendario (Colombia), calculado a mano. El reloj fijo cae en el lunes festivo 2026-11-16; el
rango por defecto del Gantt empieza el lunes de la semana anterior a la de hoy.
"""

import random
import time
from datetime import UTC, date, datetime, timedelta

import holidays
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.models import Pause, Task
from app.services.workdays import count_business_days
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.test_gantt_api import add_user, demo_tasks, gantt, row_of, seg
from tests.test_tasks_pauses_api import at, create_ok, pause_ok, set_status
from tests.test_tasks_preview_task_id import preview, preview_ok

MSG_OTHER_ASSIGNEE = "No tienes permiso para asignar tareas a otra persona."
MSG_BAD_ASSIGNEE = "El responsable debe ser un desarrollador activo."
MSG_CLOSED = "No se puede editar una tarea cerrada."
MSG_CALENDAR_LOCKED = "No se puede cambiar el calendario de una tarea en pruebas o cerrada."


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def set_clock(fake_clock, day):
    year, month, number = (int(part) for part in day.split("-"))
    fake_clock.current = datetime(year, month, number, 9, 0, tzinfo=UTC)


# --- 1. Rango por defecto ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "start"),
    [
        ("2026-11-16", "2026-11-09"),  # lunes festivo
        ("2026-12-01", "2026-11-23"),  # martes: su lunes es el 30
        ("2026-12-06", "2026-11-23"),  # domingo: su lunes es el 30
        ("2026-12-11", "2026-11-30"),  # viernes: su lunes es el 7
        ("2027-01-01", "2026-12-21"),  # viernes festivo: su lunes es el 28 de diciembre
    ],
)
def test_the_default_range_starts_on_the_monday_of_the_previous_week(
    fake_clock, login, today, start
):
    api = at(fake_clock, login, today)
    data = gantt(api)
    first = date.fromisoformat(start)
    assert data["range"] == {
        "from": start,
        "to": (first + timedelta(days=27)).isoformat(),
        "weeks": 4,
    }
    assert data["today"] == today
    assert data["navigation"] == {
        "previous": (first - timedelta(days=28)).isoformat(),
        "next": (first + timedelta(days=28)).isoformat(),
        "today": start,
    }
    # Un `from` explícito se ajusta a su propio lunes, no se desplaza.
    explicit = gantt(api, **{"from": today})
    assert date.fromisoformat(explicit["range"]["from"]).weekday() == 0
    assert date.fromisoformat(explicit["range"]["from"]) == first + timedelta(days=7)


# --- 2. Seed-demo con tres relojes -------------------------------------------------------------


@pytest.mark.parametrize("today", ["2026-11-16", "2026-12-01", "2026-12-11"])
def test_the_demo_gantt_tells_its_story_whatever_the_day(
    fake_clock, engine, monkeypatch, new_client, today
):
    set_clock(fake_clock, today)
    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    login = client.post(
        "/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD}
    )
    assert login.status_code == 200
    data = gantt(client)
    first, last, now = data["range"]["from"], data["range"]["to"], data["today"]
    tasks = demo_tasks(data)

    def inside(segment):
        return first <= segment["from"] <= segment["to"] <= last

    # Atrasada: empieza el lunes de la semana anterior y va atrasada hasta hoy.
    late = tasks["Bot de cobranzas"][1]
    assert late["is_overdue"] is True and late["status"] == "in_progress"
    assert late["segments"][0]["kind"] == "work" and late["segments"][0]["from"] == first
    assert late["segments"][-1]["kind"] == "overdue" and late["segments"][-1]["to"] == now
    assert all(inside(s) for s in late["segments"])

    # Pausa cerrada de Carla: completa dentro del rango.
    closed = tasks["Bot de nómina"][1]
    pauses = [s for s in closed["segments"] if s["kind"] == "pause"]
    assert len(pauses) == 1 and inside(pauses[0])
    assert closed["pauses"][0]["resumed_on"] is not None
    assert closed["segments"][0]["from"] >= first

    # Pausa abierta de Bruno: desde su día hasta hoy, dentro del rango.
    opened = tasks["Bot de reportes"][1]
    assert opened["status"] == "paused" and opened["end_date"] is None
    assert opened["segments"][-1]["kind"] == "pause" and opened["segments"][-1]["to"] == now
    assert all(inside(s) for s in opened["segments"])

    by_name = {row["developer"]["name"]: row for row in data["rows"]}
    assert by_name["Ana Desarrolladora"]["lanes"] == 3


# --- 3. Orden de filas sin acentos -------------------------------------------------------------


def test_rows_are_ordered_ignoring_accents_and_case_then_by_id(admin, engine):
    for name, email in (
        ("Zoe", "zoe"),
        ("Ñandú", "nandu"),
        ("Ana", "ana"),
        ("Álvaro", "alvaro"),
        ("bruno", "bruno"),
        ("Carlos", "carlos"),
        ("Pedro", "pedro1"),
        ("pedro", "pedro2"),
    ):
        add_user(engine, name, f"{email}@empresa.co", is_developer=True)
    names = [row["developer"]["name"] for row in gantt(admin)["rows"]]
    assert names == [
        "Álvaro",
        "Ana",
        "bruno",
        "Carlos",
        "Desarrollador 1",
        "Desarrollador 2",
        "Líder",
        "Ñandú",
        "Pedro",  # mismo nombre sin distinguir mayúsculas: desempata el id (se creó antes)
        "pedro",
        "Zoe",
    ]
    ids = [row["developer"]["id"] for row in gantt(admin)["rows"]]
    assert ids.index(ids[names.index("Pedro")]) < ids.index(ids[names.index("pedro")])


# --- 4. Texto ----------------------------------------------------------------------------------

BAD_TEXTS = {
    "nul": "A\x00B",
    "line-feed": "A\nB",
    "escape": "A\x1bB",
    "zero-width-space": "A​B",
    "zero-width-joiner": "A‍B",
    "bom": "A﻿B",
    "bidi-override": "A‮B",
    "bidi-isolate": "A⁦B",
    "left-to-right-mark": "A‎B",
    "only-invisible": "​‍﻿",
    "only-spaces": "     ",
}
GOOD_NAMES = ["Compañía Ñandú 🚀 S.A.", "María José Pérez", "Año 2026 ✅"]

ENDPOINTS = ["post-client", "patch-client", "post-user", "patch-user", "post-task", "patch-task"]


def send(admin, endpoint, value, cid, users):
    if endpoint == "post-client":
        return admin.post("/clients", json={"name": value})
    if endpoint == "patch-client":
        return admin.patch(f"/clients/{cid}", json={"name": value})
    if endpoint == "post-user":
        body = {"name": value, "email": "nuevo@empresa.co", "password": "otra-clave-larga-123"}
        return admin.post("/users", json=body)
    if endpoint == "patch-user":
        return admin.patch(f"/users/{users[DEV_EMAIL]}", json={"name": value})
    if endpoint == "post-task":
        body = {"title": value, "client_id": cid, "type": "bot", "category": 1}
        return admin.post("/tasks", json={**body, "start_date": "2026-11-17"})
    task_id = create_ok(admin, cid)["id"]
    return admin.patch(f"/tasks/{task_id}", json={"title": value})


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("bad", list(BAD_TEXTS.values()), ids=list(BAD_TEXTS))
def test_names_and_titles_with_unsafe_or_invisible_text_are_422(admin, cid, users, endpoint, bad):
    response = send(admin, endpoint, bad, cid, users)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail
    assert "should" not in detail.lower() and "string" not in detail.lower()  # en español


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("good", GOOD_NAMES)
def test_names_and_titles_with_accents_enye_emoji_and_inner_spaces_are_accepted(
    admin, cid, users, endpoint, good
):
    response = send(admin, endpoint, good, cid, users)
    assert response.status_code in (200, 201), response.text
    body = response.json()
    assert (body.get("name") or body.get("title")) == good


@pytest.mark.parametrize("bad", ["A\x00B", "A‮B", "A⁦B", "A‎B"])
def test_the_description_rejects_nul_and_bidi_characters(admin, cid, bad):
    base = {"title": "Bot", "client_id": cid, "type": "bot", "category": 1}
    base["start_date"] = "2026-11-17"
    assert admin.post("/tasks", json={**base, "description": bad}).status_code == 422
    task_id = create_ok(admin, cid)["id"]
    assert admin.patch(f"/tasks/{task_id}", json={"description": bad}).status_code == 422


def test_the_description_accepts_line_breaks_and_tabs(admin, cid):
    text = "uno\ndos\r\ntres\tcuatro\ry cinco"
    task = create_ok(admin, cid, description=text)
    assert "\n" in task["description"] and "\t" in task["description"]
    patched = admin.patch(f"/tasks/{task['id']}", json={"description": "otra\nlínea\tmás"})
    assert patched.status_code == 200


# --- 5. preview-end: quién puede previsualizar y para quién ------------------------------------


def test_a_developer_cannot_preview_for_somebody_else_but_the_admin_can(
    fake_clock, login, cid, users
):
    dev = at(fake_clock, login, "2026-11-26")
    for extra in ({"assignee_id": users[DEV2_EMAIL]},):
        response = preview(dev, **extra)
        assert (response.status_code, response.json()["detail"]) == (403, MSG_OTHER_ASSIGNEE)
    task = create_ok(dev, cid, start_date="2026-11-27", category=1)
    response = preview(dev, task_id=task["id"], assignee_id=users[DEV2_EMAIL])
    assert (response.status_code, response.json()["detail"]) == (403, MSG_OTHER_ASSIGNEE)
    assert preview(dev, assignee_id=users[DEV_EMAIL]).status_code == 200
    assert preview(dev, assignee_id=None).status_code == 200
    admin_api = login(ADMIN_EMAIL)
    assert preview(admin_api, assignee_id=users[DEV_EMAIL]).status_code == 200
    assert preview(admin_api, assignee_id=users[DEV2_EMAIL]).status_code == 200


def test_an_inactive_current_assignee_is_accepted_by_preview_and_patch(
    fake_clock, login, cid, users, engine
):
    admin_api = at(fake_clock, login, "2026-11-26", ADMIN_EMAIL)
    dev1 = users[DEV_EMAIL]
    task = create_ok(admin_api, cid, start_date="2026-11-27", category=1, assignee_id=dev1)
    assert admin_api.patch(f"/users/{dev1}", json={"is_active": False}).status_code == 200

    # Sin `assignee_id` se usa el responsable actual aunque esté inactivo.
    assert preview(admin_api, task_id=task["id"]).status_code == 200
    # Mandar el mismo responsable actual tampoco es un cambio.
    assert preview(admin_api, task_id=task["id"], assignee_id=dev1).status_code == 200
    assert (
        admin_api.patch(f"/tasks/{task['id']}", json={"title": "Sigue editable"}).status_code == 200
    )
    patched = admin_api.patch(f"/tasks/{task['id']}", json={"category": 2})
    assert patched.status_code == 200, patched.text
    assert patched.json()["end_date"] == "2026-12-04"  # 27, 30, 1, 2, 3 y 4 de diciembre

    # Uno distinto debe ser un desarrollador activo.
    assert preview(admin_api, task_id=task["id"], assignee_id=users[DEV2_EMAIL]).status_code == 200
    inactive = add_user(
        engine, "Inactivo", "inactivo@empresa.co", is_developer=True, is_active=False
    )
    boss = add_user(engine, "Jefe", "jefe@empresa.co", is_admin=True, is_developer=False)
    for assignee_id in (9999, inactive, boss):
        response = preview(admin_api, task_id=task["id"], assignee_id=assignee_id)
        assert response.status_code == 422, assignee_id
        assert response.json()["detail"] == MSG_BAD_ASSIGNEE


# --- 6. preview con task_id: estados y tipo ----------------------------------------------------


def test_preview_of_a_closed_task_and_of_a_task_in_testing_is_409(fake_clock, login, cid, engine):
    api = at(fake_clock, login, "2026-11-26")
    closed = create_ok(api, cid, start_date="2026-11-27", category=1)
    testing = create_ok(api, cid, start_date="2026-11-27", category=1)
    set_status(engine, closed["id"], "closed")
    set_status(engine, testing["id"], "testing")
    response = preview(api, task_id=closed["id"])
    assert (response.status_code, response.json()["detail"]) == (409, MSG_CLOSED)
    response = preview(api, task_id=testing["id"])
    assert (response.status_code, response.json()["detail"]) == (409, MSG_CALENDAR_LOCKED)


def test_preview_with_a_type_different_from_the_task_gives_the_same_422_as_the_patch(
    fake_clock, login, cid
):
    api = at(fake_clock, login, "2026-11-26")
    task = create_ok(api, cid, start_date="2026-11-27", category=1)
    fix = create_ok(api, cid, type="fix", category=None, fix_days=2, start_date="2026-12-02")

    patch_task = api.patch(f"/tasks/{task['id']}", json={"fix_days": 3})
    assert patch_task.status_code == 422
    asked = preview(api, task_id=task["id"], type="fix", category=None, fix_days=3)
    assert asked.status_code == 422
    assert asked.json()["detail"] == patch_task.json()["detail"]

    patch_fix = api.patch(f"/tasks/{fix['id']}", json={"category": 2})
    assert patch_fix.status_code == 422
    asked = preview(api, task_id=fix["id"], type="bot", category=2, start_date="2026-12-02")
    assert asked.status_code == 422
    assert asked.json()["detail"] == patch_fix.json()["detail"]


# --- 7. Nunca 500 con una tarea activa de más de 7300 días -------------------------------------


def insert_long_fix(engine, client_id, assignee_id):
    with Session(engine) as db:
        db.add(
            Task(
                title="Fix larguísimo",
                client_id=client_id,
                assignee_id=assignee_id,
                created_by_id=assignee_id,
                type="fix",
                fix_days=3650,
                category=None,
                status="scheduled",
                start_date=date(2026, 11, 18),
                end_date=date(2050, 1, 1),
            )
        )
        db.commit()


def test_a_task_of_more_than_7300_days_does_not_break_create_or_preview(login, cid, users, engine):
    dev = login(DEV_EMAIL)
    insert_long_fix(engine, cid, users[DEV_EMAIL])
    for _ in range(2):  # la larga más dos nuevas del 18 al 20 de noviembre: tres activas
        assert create_ok(dev, cid, start_date="2026-11-18", category=1)["status"] == "scheduled"
    expected = "Desarrollador 1 ya tiene 3 tareas activas el miércoles 18 de noviembre de 2026."
    response = dev.post(
        "/tasks",
        json={
            "title": "Cuarta",
            "client_id": cid,
            "type": "bot",
            "category": 1,
            "start_date": "2026-11-18",
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["conflict_day"] == "2026-11-18"
    assert response.json()["detail"] == expected
    previewed = preview_ok(dev, start_date="2026-11-18")
    assert (previewed["end_date"], previewed["conflict_day"]) == ("2026-11-20", "2026-11-18")
    # Un rango que la larga no comparte con nadie más no choca.
    free = preview_ok(dev, start_date="2026-12-01")
    assert free["conflict_day"] is None


def test_a_task_of_more_than_7300_days_does_not_break_the_calendar_patch(login, cid, users, engine):
    dev = login(DEV_EMAIL)
    insert_long_fix(engine, cid, users[DEV_EMAIL])
    for _ in range(2):
        create_ok(dev, cid, start_date="2026-11-18", category=1)  # 18, 19 y 20
    moved = create_ok(dev, cid, start_date="2026-12-01", category=1)
    longer = dev.patch(f"/tasks/{moved['id']}", json={"category": 2})
    assert longer.status_code == 200, longer.text
    assert longer.json()["end_date"] == "2026-12-09"  # 1, 2, 3, 4, 7 y 9 (el 8 es festivo)
    conflict = dev.patch(f"/tasks/{moved['id']}", json={"start_date": "2026-11-18"})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["conflict_day"] == "2026-11-18"


@pytest.mark.parametrize("others", [0, 2])
def test_a_task_of_more_than_7300_days_does_not_break_resume(
    fake_clock, login, cid, users, engine, others
):
    api = at(fake_clock, login, "2026-11-26")
    insert_long_fix(engine, cid, users[DEV_EMAIL])
    paused = create_ok(api, cid, start_date="2026-11-23", category=2)
    pause_ok(api, paused["id"], "2026-11-24")
    for _ in range(others):  # con la larga, tres activas el 27 de noviembre
        create_ok(api, cid, start_date="2026-11-27", category=1)
    response = api.post(f"/tasks/{paused['id']}/resume", json={})
    if others == 0:
        assert response.status_code == 200, response.text
        assert response.json()["end_date"] == "2026-12-02"  # 23, 26, 27, 30, 1 y 2
    else:
        assert response.status_code == 409, response.text
        assert response.json()["conflict_day"] == "2026-11-27"
        assert response.json()["detail"] == (
            "Desarrollador 1 ya tiene 3 tareas activas el viernes 27 de noviembre de 2026."
        )


# --- 8. Navegación acotada ---------------------------------------------------------------------


@pytest.mark.parametrize("start", ["2000-01-01", "2000-01-02", "2000-01-03"])
def test_a_from_before_the_first_monday_starts_on_2000_01_03(dev, start):
    data = gantt(dev, **{"from": start})
    assert data["range"]["from"] == "2000-01-03"
    assert data["days"][0]["date"] == "2000-01-03"
    assert data["navigation"]["previous"] == "2000-01-03"


@pytest.mark.parametrize("weeks", [2, 4, 8])
def test_going_back_ends_at_2000_01_03_and_stays_there(dev, weeks):
    current = "2000-06-05"
    seen = []
    for _ in range(40):
        data = gantt(dev, **{"from": current, "weeks": weeks})
        monday = date.fromisoformat(data["range"]["from"])
        expected = max(monday - timedelta(days=7 * weeks), date(2000, 1, 3))
        assert data["navigation"]["previous"] == expected.isoformat()
        seen.append(data["range"]["from"])
        if data["navigation"]["previous"] == data["range"]["from"]:
            break
        current = data["navigation"]["previous"]
    assert seen[-1] == "2000-01-03"
    assert len(seen) < 40
    again = gantt(dev, **{"from": "2000-01-03", "weeks": weeks})
    assert again["navigation"]["previous"] == "2000-01-03"


@pytest.mark.parametrize("weeks", [2, 4, 8])
def test_going_forward_ends_at_a_page_that_covers_2100_12_31(dev, weeks):
    current = "2100-08-02"
    for _ in range(40):
        data = gantt(dev, **{"from": current, "weeks": weeks})
        monday = date.fromisoformat(data["range"]["from"])
        expected = min(monday + timedelta(days=7 * weeks), date(2100, 12, 27))
        assert data["navigation"]["next"] == expected.isoformat()
        if data["navigation"]["next"] == data["range"]["from"]:
            break
        current = data["navigation"]["next"]
    assert data["range"]["from"] == "2100-12-27"
    assert "2100-12-31" in {day["date"] for day in data["days"]}
    assert (
        gantt(dev, **{"from": "2100-12-27", "weeks": weeks})["navigation"]["next"] == "2100-12-27"
    )


# --- 8. count_business_days aritmético ---------------------------------------------------------

_CO = holidays.country_holidays("CO", years=range(1999, 2102))


def naive_count(first, last):
    total, day = 0, first
    while day <= last:
        total += day.weekday() < 5 and day not in _CO
        day += timedelta(days=1)
    return total


def test_count_business_days_matches_a_day_by_day_reference_on_short_ranges():
    rng = random.Random(20261116)  # noqa: S311  (semilla fija; no es criptografía)
    for _ in range(500):
        first = date(2000, 1, 3) + timedelta(days=rng.randint(0, 9500))
        last = first + timedelta(days=rng.randint(0, 60))
        assert count_business_days(first, last) == naive_count(first, last), (first, last)


def test_count_business_days_matches_a_day_by_day_reference_over_decades():
    rng = random.Random(77)  # noqa: S311  (semilla fija; no es criptografía)
    for _ in range(40):
        first = date(2000, 1, 1) + timedelta(days=rng.randint(0, 3000))
        last = first + timedelta(days=rng.randint(1000, 7000))
        assert count_business_days(first, last) == naive_count(first, last), (first, last)


@pytest.mark.parametrize(
    ("first", "last", "expected"),
    [
        (date(2026, 11, 12), date(2026, 11, 18), 4),  # jue, vie, (lun festivo), mar, mié
        (date(2026, 11, 14), date(2026, 11, 15), 0),  # sábado y domingo
        (date(2026, 12, 8), date(2026, 12, 8), 0),  # solo un festivo
        (date(2026, 11, 17), date(2026, 11, 17), 1),  # un día hábil
        (date(2026, 11, 17), date(2026, 11, 16), 0),  # rango al revés
    ],
)
def test_count_business_days_examples_by_hand(first, last, expected):
    assert count_business_days(first, last) == expected


def test_counting_a_25_year_span_is_fast():
    first, last = date(2000, 1, 3), date(2025, 1, 3)
    count_business_days(first, last)  # calienta la caché de festivos
    started = time.perf_counter()
    result = count_business_days(first, last)
    elapsed = time.perf_counter() - started
    assert result == naive_count(first, last)
    assert elapsed < 0.05, elapsed


def test_the_gantt_with_300_paused_tasks_since_2000_answers_quickly(admin, cid, users, engine):
    dev1 = users[DEV_EMAIL]
    with Session(engine) as db:
        for number in range(300):
            task = Task(
                title=f"Pausada antigua {number}",
                client_id=cid,
                assignee_id=dev1,
                created_by_id=dev1,
                type="fix",
                fix_days=100,
                category=None,
                status="paused",
                start_date=date(2000, 1, 3),
                end_date=None,
            )
            db.add(task)
            db.flush()
            db.add(Pause(task_id=task.id, paused_on=date(2000, 1, 4), resumed_on=None))
        db.commit()
    expected_days = naive_count(date(2000, 1, 4), date(2026, 11, 16))

    started = time.perf_counter()
    data = gantt(admin)
    elapsed = time.perf_counter() - started

    tasks = row_of(data, dev1)["tasks"]
    assert len(tasks) == 300
    assert elapsed < 5, elapsed
    first = tasks[0]
    assert first["pauses"][0]["business_days"] == expected_days
    assert first["paused_business_days"] == expected_days
    assert first["segments"] == [
        seg("work", "2000-01-03", "2000-01-03"),
        seg("pause", "2000-01-04", "2026-11-16"),
    ]
    assert row_of(data, dev1)["lanes"] == 300
