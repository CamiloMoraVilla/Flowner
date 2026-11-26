"""`GET /dashboard/due-soon` en PostgreSQL: alcance por rol, orden con recorte, número de consultas,
zona horaria de la sesión y rol de la app (solo lectura).
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.pg.test_pg_app_role_flow import api_as_app_role  # noqa: F401  (fixture)
from tests.test_h9_backend_support import QueryCounter, add_client, add_task, set_today

THURSDAY = date(2026, 11, 26)


def _seed(engine, users):
    client_id = add_client(engine, "Allianz")
    ids = {}
    for email in (ADMIN_EMAIL, DEV_EMAIL, DEV2_EMAIL):
        ids[email] = add_task(
            engine,
            title=f"Por vencer {email}",
            client_id=client_id,
            assignee_id=users[email],
            start=date(2026, 11, 20),
            end=date(2026, 11, 27),
        )
    return client_id, ids


def test_scope_by_role_order_and_cut_on_postgresql(engine, users, fake_clock, login):
    set_today(fake_clock, THURSDAY)
    client_id, ids = _seed(engine, users)
    overdue = [
        add_task(
            engine,
            title=f"Atrasada {n}",
            client_id=client_id,
            assignee_id=users[DEV_EMAIL],
            start=date(2026, 11, 2),
            end=date(2026, 11, 20) + timedelta(days=n),
        )
        for n in range(3)
    ]
    extra = [
        add_task(
            engine,
            title=f"Más {n}",
            client_id=client_id,
            assignee_id=users[DEV_EMAIL],
            start=date(2026, 11, 20),
            end=date(2026, 11, 27),
        )
        for n in range(20)
    ]
    leader = login(ADMIN_EMAIL).get("/dashboard/due-soon")
    assert leader.status_code == 200, leader.text
    body = leader.json()
    assert body["total"] == 3 + 3 + 20
    assert len(body["items"]) == 20
    assert [i["id"] for i in body["items"][:3]] == overdue  # primero las atrasadas
    assert [i["state"] for i in body["items"][:3]] == ["overdue"] * 3
    assert [i["id"] for i in body["items"][3:]] == [
        ids[ADMIN_EMAIL],
        ids[DEV_EMAIL],
        ids[DEV2_EMAIL],
        *extra[:14],
    ]

    other = (
        login(DEV2_EMAIL)
        .get("/dashboard/due-soon", params={"developer_id": users[DEV_EMAIL]})
        .json()
    )
    assert [i["id"] for i in other["items"]] == [ids[DEV2_EMAIL]]
    assert other["total"] == 1


def test_calendar_counts_on_postgresql(engine, users, fake_clock, login):
    """Viernes 4-dic-2026: lunes 7 vale 1, martes 8 (festivo) no cuenta y miércoles 9 vale 2."""
    set_today(fake_clock, date(2026, 12, 4))
    client_id = add_client(engine, "Allianz")
    for end in (date(2026, 12, 7), date(2026, 12, 9), date(2026, 12, 10)):
        add_task(
            engine,
            title=str(end),
            client_id=client_id,
            assignee_id=users[DEV_EMAIL],
            start=date(2026, 11, 20),
            end=end,
        )
    items = login(DEV_EMAIL).get("/dashboard/due-soon").json()["items"]
    assert [(i["end_date"], i["business_days_left"]) for i in items] == [
        ("2026-12-07", 1),
        ("2026-12-09", 2),
    ]


@pytest.mark.parametrize("zone", ["America/Bogota", "UTC", "Pacific/Auckland"])
def test_it_does_not_depend_on_the_session_time_zone(engine, users, fake_clock, login, zone):
    """«Hoy» sale del reloj de Bogotá del backend, no de la zona de la base."""
    set_today(fake_clock, THURSDAY)
    _seed(engine, users)
    with engine.connect() as conn:
        conn.execute(text(f"ALTER DATABASE {conn.engine.url.database} SET timezone TO '{zone}'"))  # noqa: S608
        conn.commit()
    engine.dispose()  # las conexiones nuevas toman la zona de la base
    body = login(ADMIN_EMAIL).get("/dashboard/due-soon").json()
    assert body["today"] == "2026-11-26"
    assert body["total"] == 3


def test_the_query_count_is_bounded_on_postgresql(engine, users, fake_clock, login):
    set_today(fake_clock, THURSDAY)
    client_id, _ = _seed(engine, users)
    api = login(ADMIN_EMAIL)
    with QueryCounter(engine) as few:
        assert api.get("/dashboard/due-soon").status_code == 200
    for n in range(30):
        add_task(
            engine,
            title=f"Más {n}",
            client_id=client_id,
            assignee_id=users[DEV_EMAIL],
            start=date(2026, 11, 20),
            end=date(2026, 11, 20) + timedelta(days=n % 8),
        )
    with QueryCounter(engine) as many:
        assert api.get("/dashboard/due-soon").status_code == 200
    assert many.count == few.count


def test_it_works_with_the_app_role(api_as_app_role, fake_clock):  # noqa: F811
    login, _app_engine = api_as_app_role
    set_today(fake_clock, THURSDAY)
    admin = login(ADMIN_EMAIL)
    client_id = admin.post("/clients", json={"name": "Cliente"}).json()["id"]
    created = admin.post(
        "/tasks",
        json={
            "title": "Bot",
            "client_id": client_id,
            "assignee_id": 2,  # el desarrollador que crea `api_as_app_role`
            "type": "bot",
            "category": 1,
            "start_date": "2026-11-25",
        },
    )
    assert created.status_code == 201, created.text
    body = admin.get("/dashboard/due-soon")
    assert body.status_code == 200, body.text
    assert [i["id"] for i in body.json()["items"]] == [created.json()["id"]]
