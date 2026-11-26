"""`GET /dashboard/due-soon` (H12): tareas En desarrollo atrasadas o que vencen hoy o en a lo sumo
2 días hábiles. El líder ve las de todos y un desarrollador solo las suyas.

Calendario (Colombia): nov. 2026: lun 2 y lun 16 festivos; dic. 2026: mar 8 (Inmaculada) y vie 25.
Los casos fijan a mano el conteo `count_business_days(hoy + 1, fin)` y una referencia ingenua
(`business_days_naive`, día por día) lo verifica contra muchos «hoy».
"""

from datetime import date, timedelta

import pytest

from app.services import workdays
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.test_h9_backend_support import (
    QueryCounter,
    add_client,
    add_task,
    business_days_naive,
    set_today,
)

THURSDAY = date(2026, 11, 26)


@pytest.fixture
def client_id(engine):
    return add_client(engine, "Allianz")


def get_due_soon(api, **params):
    response = api.get("/dashboard/due-soon", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def seed_ends(engine, client_id, assignee_id, ends: list[date], **kwargs) -> dict[date, int]:
    """Una tarea En desarrollo por cada fecha de fin; devuelve {fin: id}."""
    return {
        end: add_task(
            engine,
            title=f"T {end.isoformat()}",
            client_id=client_id,
            assignee_id=assignee_id,
            start=end - timedelta(days=10),
            end=end,
            **kwargs,
        )
        for end in ends
    }


def as_pairs(body) -> dict[str, tuple[str, int | None, int | None]]:
    return {
        item["end_date"]: (
            item["state"],
            item["business_days_left"],
            item["overdue_business_days"],
        )
        for item in body["items"]
    }


# --- Ventana de 2 días hábiles -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        # Jueves: hoy es 0; viernes 1; lunes 2; el martes es el tercer día hábil y no sale.
        (
            date(2026, 11, 26),
            {"2026-11-26": 0, "2026-11-27": 1, "2026-11-30": 2},
        ),
        # Viernes: el lunes cuenta 1 y el martes 2; el miércoles ya no.
        (
            date(2026, 11, 27),
            {"2026-11-27": 0, "2026-11-30": 1, "2026-12-01": 2},
        ),
        # Martes (hoy hábil, lunes 23 antes): hoy, miércoles y jueves.
        (
            date(2026, 11, 24),
            {"2026-11-24": 0, "2026-11-25": 1, "2026-11-26": 2},
        ),
        # Sábado: el conteo parte del domingo; el lunes vale 1 y el martes 2.
        (
            date(2026, 11, 28),
            {"2026-11-28": 0, "2026-11-30": 1, "2026-12-01": 2},
        ),
        # Domingo: igual que el sábado.
        (
            date(2026, 11, 29),
            {"2026-11-29": 0, "2026-11-30": 1, "2026-12-01": 2},
        ),
        # Viernes 4-dic: lunes 7 vale 1; el martes 8 es festivo; el miércoles 9 vale 2; el jueves 10
        # sería el tercero y no sale.
        (
            date(2026, 12, 4),
            {"2026-12-04": 0, "2026-12-07": 1, "2026-12-09": 2},
        ),
        # Lunes 7-dic: el martes 8 es festivo y no cuenta: miércoles 9 vale 1 y jueves 10 vale 2.
        (
            date(2026, 12, 7),
            {"2026-12-07": 0, "2026-12-09": 1, "2026-12-10": 2},
        ),
        # Hoy festivo (martes 8-dic): el conteo parte del miércoles.
        (
            date(2026, 12, 8),
            {"2026-12-08": 0, "2026-12-09": 1, "2026-12-10": 2},
        ),
    ],
)
def test_the_window_is_today_plus_two_business_days(
    engine, users, fake_clock, login, client_id, today, expected
):
    """Cada caso crea una tarea por cada día hábil de hoy-3 a hoy+8: solo salen las de `expected`
    (las demás o ya pasaron, o están a 3 o más días hábiles) y con el conteo fijado a mano.
    """
    set_today(fake_clock, today)
    dev = users[DEV_EMAIL]
    candidates = [
        today + timedelta(days=offset)
        for offset in range(0, 9)
        if workdays.is_business_day(today + timedelta(days=offset)) or offset == 0
    ]
    ends = sorted(set(candidates) | {date.fromisoformat(d) for d in expected})
    seed_ends(engine, client_id, dev, ends)
    body = get_due_soon(login(ADMIN_EMAIL))

    assert body["today"] == today.isoformat()
    assert body["window_business_days"] == 2
    got = {end: pair[1] for end, pair in as_pairs(body).items()}
    assert got == expected
    assert body["total"] == len(expected)
    assert all(item["state"] == "due" for item in body["items"])
    assert all(item["overdue_business_days"] is None for item in body["items"])


def test_the_third_business_day_is_out(engine, users, fake_clock, login, client_id):
    set_today(fake_clock, THURSDAY)
    seed_ends(engine, client_id, users[DEV_EMAIL], [date(2026, 12, 1), date(2026, 12, 2)])
    body = get_due_soon(login(ADMIN_EMAIL))
    assert body == {"today": "2026-11-26", "window_business_days": 2, "total": 0, "items": []}


def test_a_holiday_in_between_is_not_a_business_day(engine, users, fake_clock, login, client_id):
    assert not workdays.is_business_day(date(2026, 12, 8))
    set_today(fake_clock, date(2026, 12, 4))
    ids = seed_ends(engine, client_id, users[DEV_EMAIL], [date(2026, 12, 9), date(2026, 12, 10)])
    body = get_due_soon(login(ADMIN_EMAIL))
    assert [item["id"] for item in body["items"]] == [ids[date(2026, 12, 9)]]
    assert body["items"][0]["business_days_left"] == 2


@pytest.mark.parametrize(
    "today",
    [
        date(2026, 11, 16),  # lunes festivo
        date(2026, 11, 18),
        date(2026, 11, 22),  # domingo
        date(2026, 11, 26),
        date(2026, 11, 27),
        date(2026, 11, 28),  # sábado
        date(2026, 12, 4),
        date(2026, 12, 8),  # martes festivo
        date(2026, 12, 23),  # antes del viernes 25 festivo
        date(2026, 12, 31),  # cambio de año
        date(2027, 1, 1),
    ],
)
def test_every_day_around_today_matches_the_naive_reference(
    engine, users, fake_clock, login, client_id, today
):
    set_today(fake_clock, today)
    ends = [today + timedelta(days=offset) for offset in range(-12, 12)]
    ids = seed_ends(engine, client_id, users[DEV_EMAIL], ends)
    body = get_due_soon(login(ADMIN_EMAIL))

    expected = []
    for end in ends:  # ya en orden de fecha (y de id)
        if end < today:
            expected.append(
                {
                    "id": ids[end],
                    "end_date": end.isoformat(),
                    "state": "overdue",
                    "business_days_left": None,
                    "overdue_business_days": business_days_naive(end + timedelta(days=1), today),
                }
            )
        elif business_days_naive(today + timedelta(days=1), end) <= 2:
            expected.append(
                {
                    "id": ids[end],
                    "end_date": end.isoformat(),
                    "state": "due",
                    "business_days_left": business_days_naive(today + timedelta(days=1), end),
                    "overdue_business_days": None,
                }
            )
    got = [
        {
            key: item[key]
            for key in (
                "id",
                "end_date",
                "state",
                "business_days_left",
                "overdue_business_days",
            )
        }
        for item in body["items"]
    ]
    assert got == expected[:20]
    assert body["total"] == len(expected)


# --- Atrasadas ---------------------------------------------------------------------------------


def test_overdue_tasks_carry_their_business_days_late(engine, users, fake_clock, login, client_id):
    set_today(fake_clock, THURSDAY)
    ends = [date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 25)]
    ids = seed_ends(engine, client_id, users[DEV_EMAIL], ends)
    body = get_due_soon(login(ADMIN_EMAIL))
    # Viernes 20 -> lunes 23, martes, miércoles y jueves (4); lunes 23 -> 3; miércoles 25 -> 1.
    assert [(i["id"], i["state"], i["overdue_business_days"]) for i in body["items"]] == [
        (ids[date(2026, 11, 20)], "overdue", 4),
        (ids[date(2026, 11, 23)], "overdue", 3),
        (ids[date(2026, 11, 25)], "overdue", 1),
    ]
    assert all(i["business_days_left"] is None for i in body["items"])


def test_overdue_days_skip_holidays(engine, users, fake_clock, login, client_id):
    # El lunes 16-nov es festivo: viernes 13 -> martes 17 y miércoles 18 = 2 días hábiles.
    set_today(fake_clock, date(2026, 11, 18))
    seed_ends(engine, client_id, users[DEV_EMAIL], [date(2026, 11, 13)])
    item = get_due_soon(login(ADMIN_EMAIL))["items"][0]
    assert (item["state"], item["overdue_business_days"]) == ("overdue", 2)


def test_overdue_come_first_then_due_each_by_end_date_and_id(
    engine, users, fake_clock, login, client_id
):
    set_today(fake_clock, THURSDAY)
    dev = users[DEV_EMAIL]
    due_late = seed_ends(engine, client_id, dev, [date(2026, 11, 30)])[date(2026, 11, 30)]
    due_a = add_task(
        engine, title="A", client_id=client_id, assignee_id=dev,
        start=date(2026, 11, 20), end=date(2026, 11, 27),
    )  # fmt: skip
    due_b = add_task(
        engine, title="B", client_id=client_id, assignee_id=dev,
        start=date(2026, 11, 20), end=date(2026, 11, 27),
    )  # fmt: skip
    recent_overdue = seed_ends(engine, client_id, dev, [date(2026, 11, 25)])[date(2026, 11, 25)]
    old_overdue = seed_ends(engine, client_id, dev, [date(2026, 11, 18)])[date(2026, 11, 18)]
    body = get_due_soon(login(ADMIN_EMAIL))
    assert [i["id"] for i in body["items"]] == [
        old_overdue,
        recent_overdue,
        due_a,
        due_b,
        due_late,
    ]
    assert [i["state"] for i in body["items"]] == ["overdue", "overdue", "due", "due", "due"]


def test_the_list_is_cut_to_20_and_total_is_real(engine, users, fake_clock, login, client_id):
    set_today(fake_clock, THURSDAY)
    dev = users[DEV_EMAIL]
    overdue = [
        add_task(
            engine, title=f"Atrasada {n}", client_id=client_id, assignee_id=dev,
            start=date(2026, 11, 2), end=date(2026, 11, 20) + timedelta(days=n),
        )
        for n in range(3)
    ]  # fmt: skip
    due = [
        add_task(
            engine, title=f"Por vencer {n}", client_id=client_id, assignee_id=dev,
            start=date(2026, 11, 20), end=date(2026, 11, 27),
        )
        for n in range(22)
    ]  # fmt: skip
    body = get_due_soon(login(ADMIN_EMAIL))
    assert body["total"] == 25
    assert len(body["items"]) == 20
    assert [i["id"] for i in body["items"]] == overdue + due[:17]
    assert [i["state"] for i in body["items"][:3]] == ["overdue"] * 3


# --- Qué estados entran ------------------------------------------------------------------------


def test_only_effective_in_development_tasks_come_out(engine, users, fake_clock, login, client_id):
    set_today(fake_clock, THURSDAY)
    dev = users[DEV_EMAIL]
    end = date(2026, 11, 27)

    def add(title, status, *, start=date(2026, 11, 20), end_=end, **kwargs):
        return add_task(
            engine, title=title, client_id=client_id, assignee_id=dev,
            start=start, end=end_, status=status, **kwargs,
        )  # fmt: skip

    in_progress = add("En desarrollo", "in_progress")
    started = add("Programada que ya empezó", "scheduled", start=date(2026, 11, 25))
    overdue = add("Atrasada", "in_progress", end_=date(2026, 11, 24))
    add("Pausada", "paused")
    add("En pruebas", "testing")
    add("Cerrada entregada", "closed", closed_on=date(2026, 11, 25), outcome="delivered")
    add("Cerrada cancelada", "closed", closed_on=date(2026, 11, 25), outcome="cancelled")
    add("Programada futura", "scheduled", start=date(2026, 11, 27))
    add("Sin fecha de fin", "in_progress", end_=None)
    add("Lejos", "in_progress", end_=date(2026, 12, 15))

    body = get_due_soon(login(ADMIN_EMAIL))
    assert [i["id"] for i in body["items"]] == [overdue, in_progress, started]
    assert body["total"] == 3


# --- Alcance por rol y datos de salida ---------------------------------------------------------


@pytest.fixture
def team(engine, users, fake_clock, client_id):
    """Una tarea por vencer de cada persona (el líder también es desarrollador)."""
    set_today(fake_clock, THURSDAY)
    end = date(2026, 11, 27)
    return {
        email: seed_ends(engine, client_id, users[email], [end])[end]
        for email in (ADMIN_EMAIL, DEV_EMAIL, DEV2_EMAIL)
    }


def test_the_leader_sees_everyones_tasks(login, team):
    body = get_due_soon(login(ADMIN_EMAIL))
    assert sorted(i["id"] for i in body["items"]) == sorted(team.values())
    assert body["total"] == 3
    assert {i["assignee"] for i in body["items"]} == {"Líder", "Desarrollador 1", "Desarrollador 2"}


@pytest.mark.parametrize("email", [DEV_EMAIL, DEV2_EMAIL])
def test_a_developer_only_sees_their_own(login, team, email):
    body = get_due_soon(login(email))
    assert [i["id"] for i in body["items"]] == [team[email]]
    assert body["total"] == 1


def test_a_developer_cannot_widen_the_scope_with_extra_parameters(login, users, team):
    api = login(DEV_EMAIL)
    body = get_due_soon(api, developer_id=users[DEV2_EMAIL], assignee_id=users[DEV2_EMAIL], all=1)
    assert [i["id"] for i in body["items"]] == [team[DEV_EMAIL]]
    assert body["total"] == 1


def test_a_developer_without_tasks_gets_an_empty_list(engine, users, fake_clock, login):
    set_today(fake_clock, THURSDAY)
    body = get_due_soon(login(DEV_EMAIL))
    assert body == {"today": "2026-11-26", "window_business_days": 2, "total": 0, "items": []}


def test_only_names_come_out_never_emails_or_user_ids(login, team):
    response = login(DEV_EMAIL).get("/dashboard/due-soon")
    item = response.json()["items"][0]
    assert set(item) == {
        "id",
        "title",
        "client",
        "assignee",
        "end_date",
        "state",
        "business_days_left",
        "overdue_business_days",
    }
    assert (item["client"], item["assignee"]) == ("Allianz", "Desarrollador 1")
    assert "@" not in response.text
    leader = login(ADMIN_EMAIL).get("/dashboard/due-soon")
    assert "@" not in leader.text


def test_anonymous_gets_401(anonymous):
    response = anonymous.get("/dashboard/due-soon")
    assert response.status_code == 401
    assert response.json() == {"detail": "Debes iniciar sesión."}


def test_it_is_read_only(login, team, engine):
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from app.models import AuditLog, Task

    def snapshot():
        with Session(engine) as db:
            return (
                db.scalar(select(func.count()).select_from(AuditLog)),
                [(t.id, t.status, t.end_date) for t in db.scalars(select(Task).order_by(Task.id))],
            )

    api = login(ADMIN_EMAIL)  # el ingreso sí escribe en la auditoría
    before = snapshot()
    get_due_soon(api)
    assert snapshot() == before


# --- Número de consultas -----------------------------------------------------------------------


def test_the_query_count_does_not_depend_on_the_number_of_tasks(
    engine, users, fake_clock, login, client_id
):
    set_today(fake_clock, THURSDAY)
    dev = users[DEV_EMAIL]
    api = login(ADMIN_EMAIL)
    seed_ends(engine, client_id, dev, [date(2026, 11, 20), date(2026, 11, 27)])
    with QueryCounter(engine) as few:
        assert api.get("/dashboard/due-soon").status_code == 200
    for n in range(30):
        add_task(
            engine, title=f"Más {n}", client_id=client_id, assignee_id=dev,
            start=date(2026, 11, 20), end=date(2026, 11, 20) + timedelta(days=n % 8),
        )  # fmt: skip
    with QueryCounter(engine) as many:
        body = api.get("/dashboard/due-soon").json()
    assert body["total"] > 20 and len(body["items"]) == 20
    assert many.count == few.count
