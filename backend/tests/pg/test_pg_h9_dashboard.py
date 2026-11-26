"""Dashboard y tareas cerradas en PostgreSQL: zona horaria de la sesión, número de consultas y el
rol de la app (sin ser dueño de nada).
"""

import pytest
from sqlalchemy import text

from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.pg.test_pg_app_role_flow import api_as_app_role  # noqa: F401  (fixture)
from tests.test_h9_backend_support import (
    TODAY,
    QueryCounter,
    build_world,
    naive_dashboard,
    set_today,
)


@pytest.mark.parametrize("zone", ["America/Bogota", "UTC", "Pacific/Auckland", "Asia/Kolkata"])
@pytest.mark.parametrize("range_key", ["30d", "all"])
def test_the_dashboard_does_not_depend_on_the_session_time_zone(
    engine, users, fake_clock, login, zone, range_key
):
    """`created_at` es `timestamptz`: el día de Bogotá lo decide el backend, no la sesión."""
    set_today(fake_clock, TODAY)
    build_world(engine, users)
    with engine.connect() as conn:
        conn.execute(text(f"ALTER DATABASE {conn.engine.url.database} SET timezone TO '{zone}'"))  # noqa: S608
        conn.commit()
    engine.dispose()  # las conexiones nuevas toman la zona de la base
    api = login(DEV_EMAIL)
    with engine.connect() as conn:
        assert conn.execute(text("SHOW timezone")).scalar_one() == zone
    response = api.get("/dashboard", params={"range": range_key})
    assert response.status_code == 200, response.text
    assert response.json() == naive_dashboard(engine, TODAY, range_key, None)


def test_the_closed_list_and_the_dashboard_work_with_the_app_role(api_as_app_role, fake_clock):  # noqa: F811
    login, _app_engine = api_as_app_role
    set_today(fake_clock, TODAY)
    admin = login(ADMIN_EMAIL)
    client_id = admin.post("/clients", json={"name": "Cliente"}).json()["id"]
    dev_id = 2  # el desarrollador que crea `api_as_app_role`
    created = admin.post(
        "/tasks",
        json={
            "title": "Bot",
            "client_id": client_id,
            "assignee_id": dev_id,
            "type": "bot",
            "category": 1,
            "start_date": "2026-11-17",
        },
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]
    closed = admin.post(
        f"/tasks/{task_id}/set-status",
        json={"to": "closed", "reason": "Cancelada por el cliente", "outcome": "cancelled"},
    )
    assert closed.status_code == 200, closed.text
    assert (closed.json()["closed_on"], closed.json()["closed_outcome"]) == (
        "2026-11-24",
        "cancelled",
    )
    page = admin.get("/tasks/closed").json()
    assert page["total"] == 1 and page["items"][0]["closed_outcome"] == "cancelled"
    body = admin.get("/dashboard", params={"range": "all"}).json()
    assert body["totals"]["cancelled"] == 1 and body["totals"]["all"] == 0
    reopened = admin.post(
        f"/tasks/{task_id}/set-status",
        json={"to": "in_progress", "reason": "Se retoma el trabajo", "days": 2},
    )
    assert reopened.status_code == 200, reopened.text
    assert (reopened.json()["closed_on"], reopened.json()["closed_outcome"]) == (None, None)


def test_the_dashboard_query_count_is_bounded_on_postgresql(engine, users, fake_clock, login):
    set_today(fake_clock, TODAY)
    build_world(engine, users)
    api = login(DEV_EMAIL)
    with QueryCounter(engine) as counter:
        assert api.get("/dashboard", params={"range": "all"}).status_code == 200
    assert counter.count <= 18
