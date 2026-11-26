"""Contrato H7: tope de 30 tareas pausadas por desarrollador (409 «<Nombre> ya tiene 30 tareas
pausadas.»), también al reasignar. Escritas desde `h7-contract.md`.

Escenario: el reloj está en el jueves 2026-11-26 y las tareas (categoría 4, inicio el lunes
2026-11-23) quedan En desarrollo; cada una se pausa en cuanto se crea para no chocar con el
límite de 3 activas.
"""

from datetime import UTC, datetime

import pytest

from tests.conftest import DEV2_EMAIL, DEV_EMAIL

LIMIT = 30
DAY = "2026-11-26"
NEXT_DAY = "2026-11-27"


def msg(name: str) -> str:
    return f"{name} ya tiene 30 tareas pausadas."


def at(fake_clock, login, day, email=DEV_EMAIL):
    year, month, number = (int(part) for part in day.split("-"))
    fake_clock.current = datetime(year, month, number, 9, 0, tzinfo=UTC)
    return login(email)


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def create_in_progress(api, client_id, **overrides):
    body = {
        "title": "Bot de facturación",
        "client_id": client_id,
        "type": "bot",
        "category": 4,
        "start_date": "2026-11-23",
    }
    body.update(overrides)
    response = api.post("/tasks", json=body)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "in_progress", response.json()
    return response.json()["id"]


def fill_paused(api, client_id, count=LIMIT, **overrides):
    ids = []
    for _ in range(count):
        task_id = create_in_progress(api, client_id, **overrides)
        response = api.post(f"/tasks/{task_id}/pause", json={})
        assert response.status_code == 200, response.text
        ids.append(task_id)
    return ids


def test_the_thirty_first_pause_is_409(fake_clock, login, cid):
    api = at(fake_clock, login, DAY)
    fill_paused(api, cid)
    extra = create_in_progress(api, cid)
    response = api.post(f"/tasks/{extra}/pause", json={})
    assert response.status_code == 409
    assert response.json() == {"detail": msg("Desarrollador 1")}
    # La tarea rechazada sigue En desarrollo y sin pausa.
    listed = {t["id"]: t for t in api.get("/tasks").json()}
    assert listed[extra]["status"] == "in_progress"


def test_the_thirtieth_pause_is_allowed(fake_clock, login, cid):
    api = at(fake_clock, login, DAY)
    ids = fill_paused(api, cid, LIMIT - 1)
    last = create_in_progress(api, cid)
    assert api.post(f"/tasks/{last}/pause", json={}).status_code == 200
    assert len(ids) == LIMIT - 1


def test_the_cap_is_per_developer(fake_clock, login, cid):
    api = at(fake_clock, login, DAY)
    fill_paused(api, cid)
    other = at(fake_clock, login, DAY, DEV2_EMAIL)
    task_id = create_in_progress(other, cid)
    assert other.post(f"/tasks/{task_id}/pause", json={}).status_code == 200


def test_a_freed_slot_lets_the_developer_pause_again(fake_clock, login, cid):
    api = at(fake_clock, login, DAY)
    paused = fill_paused(api, cid)
    extra = create_in_progress(api, cid)
    assert api.post(f"/tasks/{extra}/pause", json={}).status_code == 409

    api = at(fake_clock, login, NEXT_DAY)
    resumed = api.post(f"/tasks/{paused[0]}/resume", json={})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "in_progress"

    pausing = api.post(f"/tasks/{extra}/pause", json={})
    assert pausing.status_code == 200, pausing.text
    assert pausing.json()["status"] == "paused"


def test_resuming_is_not_affected_by_the_cap(fake_clock, login, cid):
    api = at(fake_clock, login, DAY)
    paused = fill_paused(api, cid)
    api = at(fake_clock, login, NEXT_DAY)
    assert api.post(f"/tasks/{paused[-1]}/resume", json={}).status_code == 200


def test_reassigning_a_paused_task_over_the_cap_is_409(fake_clock, login, cid, users):
    dev1 = at(fake_clock, login, DAY, DEV_EMAIL)
    fill_paused(dev1, cid)
    dev2 = at(fake_clock, login, DAY, DEV2_EMAIL)
    moving = fill_paused(dev2, cid, 1)[0]

    admin = at(fake_clock, login, DAY, "lider@empresa.co")
    response = admin.patch(f"/tasks/{moving}", json={"assignee_id": users[DEV_EMAIL]})
    assert response.status_code == 409
    assert response.json() == {"detail": msg("Desarrollador 1")}
    # No se movió.
    listed = {t["id"]: t for t in admin.get("/tasks").json()}
    assert listed[moving]["assignee"]["id"] == users[DEV2_EMAIL]
    assert listed[moving]["status"] == "paused"


def test_reassigning_a_paused_task_up_to_the_cap_is_allowed(fake_clock, login, cid, users):
    dev1 = at(fake_clock, login, DAY, DEV_EMAIL)
    fill_paused(dev1, cid, LIMIT - 1)
    dev2 = at(fake_clock, login, DAY, DEV2_EMAIL)
    moving = fill_paused(dev2, cid, 1)[0]

    admin = at(fake_clock, login, DAY, "lider@empresa.co")
    response = admin.patch(f"/tasks/{moving}", json={"assignee_id": users[DEV_EMAIL]})
    assert response.status_code == 200, response.text
    assert response.json()["assignee"]["id"] == users[DEV_EMAIL]


def test_reassigning_a_task_that_is_not_paused_ignores_the_cap(fake_clock, login, cid, users):
    dev1 = at(fake_clock, login, DAY, DEV_EMAIL)
    fill_paused(dev1, cid)
    dev2 = at(fake_clock, login, DAY, DEV2_EMAIL)
    active = create_in_progress(dev2, cid)

    admin = at(fake_clock, login, DAY, "lider@empresa.co")
    response = admin.patch(f"/tasks/{active}", json={"assignee_id": users[DEV_EMAIL]})
    assert response.status_code == 200, response.text
