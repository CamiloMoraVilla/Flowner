"""`POST /tasks/preview-end` con `task_id`: previsualizar al EDITAR una tarea existente (H5).

Calendario (el reloj de cada prueba se fija con `at`, casi siempre el jueves 2026-11-26):
noviembre 2026: lun 23, mar 24, mié 25, jue 26, vie 27, lun 30; diciembre: mar 1, mié 2, jue 3,
vie 4. Una tarea de categoría 1 con inicio el viernes 27 ocupa 27, 30 de noviembre y 1 de
diciembre; con categoría 2 ocupa además 2, 3 y 4 de diciembre.
"""

from datetime import date

import pytest
from sqlalchemy.orm import Session

from app.models import User
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL
from tests.test_tasks_pauses_api import (
    at,
    audit_entries,
    create_ok,
    insert_pauses,
    pause_ok,
    resume_ok,
    snapshot,
)

MSG_NOT_FOUND = "Tarea no encontrada."
MSG_NOT_OWNER = "Solo el responsable o el administrador pueden editar esta tarea."
MSG_BAD_ASSIGNEE = "El responsable debe ser un desarrollador activo."


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def preview(api, **overrides):
    body = {"type": "bot", "category": 1, "start_date": "2026-11-27"}
    body.update(overrides)
    return api.post("/tasks/preview-end", json={k: v for k, v in body.items() if v is not None})


def preview_ok(api, **overrides):
    response = preview(api, **overrides)
    assert response.status_code == 200, response.text
    return response.json()


def three_simultaneous(api, cid, **overrides):
    """Tres tareas de categoría 1 con inicio el viernes 27: ocupan 27, 30 y 1 de diciembre."""
    return [
        create_ok(api, cid, start_date="2026-11-27", category=1, **overrides)["id"]
        for _ in range(3)
    ]


# --- Pausas: cerradas cuentan, abiertas dan null -----------------------------------------------


def test_the_preview_uses_the_closed_pauses_of_the_task_and_matches_the_patch(
    fake_clock, login, cid
):
    api = at(fake_clock, login, "2026-11-26")
    task = create_ok(api, cid, start_date="2026-11-23", category=2)
    pause_ok(api, task["id"], "2026-11-24")
    resume_ok(api, task["id"], "2026-11-25")

    # Categoría 3 (9 días) con la pausa del 24: 23, 25, 26, 27, 30, 1, 2, 3 y 4 de diciembre.
    body = {"category": 3, "start_date": "2026-11-23", "task_id": task["id"]}
    assert preview_ok(api, **body) == {
        "start_date": "2026-11-23",
        "end_date": "2026-12-04",
        "development_days": 9,
        "conflict_day": None,
    }
    # Sin `task_id` no se conocen las pausas: 23, 24, 25, 26, 27, 30, 1, 2 y 3 de diciembre.
    assert preview_ok(api, category=3, start_date="2026-11-23")["end_date"] == "2026-12-03"

    patched = api.patch(f"/tasks/{task['id']}", json={"category": 3, "start_date": "2026-11-23"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["end_date"] == "2026-12-04"


def test_the_preview_of_a_fix_uses_its_closed_pauses_too(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    task = create_ok(api, cid, type="fix", category=None, fix_days=3, start_date="2026-11-23")
    pause_ok(api, task["id"], "2026-11-24")
    resume_ok(api, task["id"], "2026-11-25")
    # Cinco días con la pausa del 24: 23, 25, 26, 27 y 30.
    result = preview_ok(api, type="fix", category=None, fix_days=5, start_date="2026-11-23",
                        task_id=task["id"])  # fmt: skip
    assert (result["end_date"], result["development_days"]) == ("2026-11-30", 5)
    patched = api.patch(f"/tasks/{task['id']}", json={"fix_days": 5})
    assert patched.json()["end_date"] == "2026-11-30"


def test_a_task_with_an_open_pause_previews_null_end_and_conflict(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    task = create_ok(api, cid, start_date="2026-11-23", category=2)
    pause_ok(api, task["id"], "2026-11-24")
    result = preview_ok(api, category=3, start_date="2026-11-23", task_id=task["id"])
    assert result == {
        "start_date": "2026-11-23",
        "end_date": None,
        "development_days": 9,
        "conflict_day": None,
    }


# --- Límite de 3: la propia tarea se excluye ---------------------------------------------------


def test_the_task_itself_does_not_count_against_the_limit(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    ids = three_simultaneous(api, cid)
    without = preview_ok(api, category=1, start_date="2026-11-27")
    assert without["conflict_day"] == "2026-11-27"  # nueva: sería la cuarta
    editing = preview_ok(api, category=1, start_date="2026-11-27", task_id=ids[0])
    assert editing["conflict_day"] is None  # editar la primera deja las otras dos más ella
    assert (editing["start_date"], editing["end_date"]) == ("2026-11-27", "2026-12-01")
    # Alargarla hasta el 4 de diciembre tampoco choca: solo hay otras dos esos días.
    longer = preview_ok(api, category=2, start_date="2026-11-27", task_id=ids[0])
    assert (longer["end_date"], longer["conflict_day"]) == ("2026-12-04", None)


def test_a_real_conflict_with_three_other_tasks_is_reported(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    target = create_ok(api, cid, start_date="2026-11-27", category=1)["id"]  # 27, 30 y 1
    for _ in range(3):  # tres más el 2, 3 y 4 de diciembre
        create_ok(api, cid, start_date="2026-12-02", category=1)
    # Con categoría 1 no llega al 2 de diciembre: sin conflicto.
    assert (
        preview_ok(api, category=1, start_date="2026-11-27", task_id=target)["conflict_day"] is None
    )
    # Con categoría 2 llega al 2 y ese día ya hay tres tareas ajenas.
    result = preview_ok(api, category=2, start_date="2026-11-27", task_id=target)
    assert result["conflict_day"] == "2026-12-02"
    assert result["end_date"] == "2026-12-04"
    # El PATCH con los mismos datos confirma el rechazo.
    patched = api.patch(f"/tasks/{target}", json={"category": 2})
    assert patched.status_code == 409
    assert patched.json()["conflict_day"] == "2026-12-02"


def test_tasks_of_another_developer_do_not_conflict(fake_clock, login, cid, users):
    api = at(fake_clock, login, "2026-11-26")
    target = create_ok(api, cid, start_date="2026-11-27", category=1)["id"]
    admin_api = login(ADMIN_EMAIL)
    for _ in range(3):
        create_ok(
            admin_api, cid, start_date="2026-12-02", category=1, assignee_id=users[DEV2_EMAIL]
        )
    result = preview_ok(api, category=2, start_date="2026-11-27", task_id=target)
    assert result["conflict_day"] is None


# --- Responsable -------------------------------------------------------------------------------


def test_the_current_assignee_is_used_by_default_and_an_explicit_one_overrides_it(
    fake_clock, login, cid, users
):
    admin_api = at(fake_clock, login, "2026-11-26", ADMIN_EMAIL)
    mine = create_ok(
        admin_api, cid, start_date="2026-11-27", category=1, assignee_id=users[DEV_EMAIL]
    )
    three_simultaneous(admin_api, cid, assignee_id=users[DEV2_EMAIL])
    three_simultaneous(admin_api, cid)  # y tres de la líder, que es quien llama

    # Por defecto se usa el responsable de la tarea (dev1), no quien llama ni nadie más.
    default = preview_ok(admin_api, task_id=mine["id"])
    assert default["conflict_day"] is None
    # Con `assignee_id` explícito se revisa el límite de ese desarrollador.
    explicit = preview_ok(admin_api, task_id=mine["id"], assignee_id=users[DEV2_EMAIL])
    assert explicit["conflict_day"] == "2026-11-27"
    # Y sin `task_id` la regla de siempre: sin asignado, quien llama (la líder, con tres).
    assert preview_ok(admin_api)["conflict_day"] == "2026-11-27"


def test_an_explicit_assignee_must_be_an_active_developer(fake_clock, login, cid, engine):
    api = at(fake_clock, login, "2026-11-26", ADMIN_EMAIL)
    task = create_ok(api, cid)
    with Session(engine) as db:
        inactive = User(
            name="Inactivo", email="inactivo@empresa.co", password_hash="x", is_active=False
        )
        db.add(inactive)
        db.commit()
        inactive_id = inactive.id
    for assignee_id in (9999, inactive_id):
        response = preview(api, task_id=task["id"], assignee_id=assignee_id)
        assert response.status_code == 422, assignee_id
        assert response.json()["detail"] == MSG_BAD_ASSIGNEE


# --- Permisos y validación ---------------------------------------------------------------------


def test_the_assignee_and_the_admin_may_preview_but_other_developers_may_not(
    fake_clock, login, cid, users
):
    owner = at(fake_clock, login, "2026-11-26")
    task = create_ok(owner, cid, start_date="2026-11-27", category=1)
    assert preview(owner, task_id=task["id"]).status_code == 200
    assert preview(login(ADMIN_EMAIL), task_id=task["id"]).status_code == 200
    other = login(DEV2_EMAIL)
    response = preview(other, task_id=task["id"])
    assert (response.status_code, response.json()["detail"]) == (403, MSG_NOT_OWNER)
    # Sin `task_id` cualquiera puede previsualizar, como siempre.
    assert preview(other).status_code == 200


def test_a_missing_task_is_404(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    response = preview(api, task_id=9999)
    assert (response.status_code, response.json()) == (404, {"detail": MSG_NOT_FOUND})


@pytest.mark.parametrize("task_id", [0, -1, 2_147_483_648, 99_999_999_999_999_999_999, "abc"])
def test_an_invalid_task_id_is_422(fake_clock, login, cid, task_id):
    api = at(fake_clock, login, "2026-11-26")
    assert preview(api, task_id=task_id).status_code == 422


def test_a_null_task_id_keeps_the_old_behaviour(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    body = {"type": "bot", "category": 1, "start_date": "2026-11-27", "task_id": None}
    response = api.post("/tasks/preview-end", json=body)
    assert response.status_code == 200
    assert response.json()["end_date"] == "2026-12-01"


def test_anonymous_users_get_401(anonymous):
    response = anonymous.post(
        "/tasks/preview-end",
        json={"type": "bot", "category": 1, "start_date": "2026-11-27", "task_id": 1},
    )
    assert response.status_code == 401


def test_the_csrf_token_is_required(fake_clock, login, cid):
    api = at(fake_clock, login, "2026-11-26")
    task = create_ok(api, cid)
    del api.headers["X-CSRF-Token"]
    assert preview(api, task_id=task["id"]).status_code == 403


# --- No escribe nada ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["scheduled", "in_progress", "paused"])
def test_a_preview_with_task_id_writes_nothing_and_keeps_the_state(
    fake_clock, login, cid, engine, state
):
    api = at(fake_clock, login, "2026-11-26")
    start = "2026-11-27" if state == "scheduled" else "2026-11-23"
    task = create_ok(api, cid, start_date=start, category=2)
    if state == "paused":
        pause_ok(api, task["id"], "2026-11-24")
    elif state == "in_progress":
        insert_pauses(engine, task["id"], (date(2026, 11, 24), date(2026, 11, 25)))
    before = snapshot(engine)
    for category in (1, 2, 3, 4):
        assert (
            preview(api, category=category, start_date=start, task_id=task["id"]).status_code == 200
        )
    assert snapshot(engine) == before
    assert audit_entries(engine, "task.updated") == []
    listed = api.get("/tasks").json()
    assert [t["status"] for t in listed] == [state]
