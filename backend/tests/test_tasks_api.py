"""Pruebas de la API de tareas (H3), escritas contra el contrato y no contra la implementación.

Calendario que usan las pruebas (Colombia, 2026-2027), calculado a mano:

- El reloj fijo cae el lunes 2026-11-16 (04:00 en Bogotá), que es festivo: «hoy» no es hábil.
- Festivos cercanos: 2026-11-02, 2026-11-16, 2026-12-08, 2026-12-25, 2027-01-01 y 2027-01-11.
- Noviembre 2026: mar 17, mié 18, jue 19, vie 20, (sáb 21, dom 22), lun 23 ... vie 27, lun 30.
- Diciembre 2026: mar 1 ... vie 4, lun 7, (mar 8 festivo), mié 9 ... lun 21 ... jue 24, (vie 25
  festivo), lun 28 ... jue 31. Enero 2027: (vie 1 festivo), lun 4, mar 5 ... vie 8, (lun 11
  festivo), mar 12, mié 13.

Las sesiones vencen a las 2 horas de inactividad: tras avanzar el reloj días hay que volver a
iniciar sesión con `login`.
"""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy.orm import Session

from app.models import Pause, Task, User
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL

# Hoy según el reloj fijo de las pruebas (en Bogotá es el lunes festivo 2026-11-16).
TODAY = "2026-11-16"
_KEEP = object()
_OMIT = object()

MSG_TASK_SHAPE = "Un Bot o una Migración necesita una categoría de 1 a 4 y no lleva días de Fix."
MSG_FIX_SHAPE = "Un Fix necesita sus días hábiles y no lleva categoría."
MSG_OTHER_ASSIGNEE = "No tienes permiso para asignar tareas a otra persona."
MSG_BAD_ASSIGNEE = "El responsable debe ser un desarrollador activo."
MSG_BAD_CLIENT = "El cliente no existe o está inactivo."
MSG_NOT_OWNER = "Solo el responsable o el administrador pueden editar esta tarea."
MSG_CLOSED = "No se puede editar una tarea cerrada."
MSG_CALENDAR_LOCKED = "No se puede cambiar el calendario de una tarea en pruebas o cerrada."
MSG_BEFORE_PAUSE = "La fecha de inicio no puede ser posterior a una pausa registrada."
MSG_NOT_FOUND = "Tarea no encontrada."


# --- Ayudantes ---------------------------------------------------------------------------------


def task_body(client_id, /, **overrides):
    """Cuerpo mínimo válido de `POST /tasks`; un valor `_OMIT` quita la clave."""
    body = {
        "title": "Bot de facturación",
        "client_id": client_id,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    body.update(overrides)
    return {key: value for key, value in body.items() if value is not _OMIT}


def create(api, client_id, /, **overrides):
    return api.post("/tasks", json=task_body(client_id, **overrides))


def create_ok(api, client_id, /, **overrides):
    response = create(api, client_id, **overrides)
    assert response.status_code == 201, response.text
    return response.json()


def fill_capacity(api, client_id, assignee_id=_OMIT, start="2026-11-17", n=3, **overrides):
    """Crea `n` tareas de categoría 1 (3 días hábiles) que se solapan; devuelve sus ids."""
    return [
        create_ok(api, client_id, assignee_id=assignee_id, start_date=start, **overrides)["id"]
        for _ in range(n)
    ]


def list_tasks(api, **params):
    response = api.get("/tasks", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def audit_rows(admin, action):
    response = admin.get("/audit", params={"action": action, "limit": 200})
    assert response.status_code == 200, response.text
    return response.json()


def set_state(engine, task_id, status, end_date=_KEEP, pauses=()):
    """Cambia el estado de una tarea directamente en la base (las rutas de estado son de H4)."""
    with Session(engine) as db:
        task = db.get(Task, task_id)
        task.status = status
        # Una tarea Cerrada lleva siempre su fecha y su resultado de cierre (la base lo exige).
        task.closed_on = task.start_date if status == "closed" else None
        task.closed_outcome = "delivered" if status == "closed" else None
        if end_date is not _KEEP:
            task.end_date = end_date
        for paused_on, resumed_on in pauses:
            db.add(Pause(task_id=task_id, paused_on=paused_on, resumed_on=resumed_on))
        db.commit()


def db_task(engine, task_id):
    with Session(engine) as db:
        return db.get(Task, task_id)


def add_user(engine, email, **flags):
    with Session(engine) as db:
        user = User(name=email.split("@")[0], email=email, password_hash="no-se-usa", **flags)
        db.add(user)
        db.commit()
        return user.id


def conflict_text(name, spanish_date):
    return f"{name} ya tiene 3 tareas activas el {spanish_date}."


@pytest.fixture
def cid(admin):
    """Un cliente activo."""
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


# --- Permisos ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/tasks", None),
        ("POST", "/tasks", {}),
        ("POST", "/tasks/preview-end", {}),
        ("PATCH", "/tasks/1", {}),
    ],
)
def test_every_route_needs_a_session(anonymous, method, path, body):
    response = anonymous.request(method, path, json=body)
    assert response.status_code == 401


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/tasks"), ("POST", "/tasks/preview-end"), ("PATCH", "/tasks/1")],
)
def test_writing_routes_need_the_csrf_token(login, cid, method, path):
    api = login(DEV_EMAIL)
    task_id = create_ok(api, cid)["id"]
    del api.headers["X-CSRF-Token"]
    path = f"/tasks/{task_id}" if method == "PATCH" else path
    body = {"title": "Otro"} if method == "PATCH" else task_body(cid)
    response = api.request(method, path, json=body)
    assert response.status_code == 403
    assert len(list_tasks(login(DEV_EMAIL))) == 1


def test_developer_creates_a_task_for_themselves(dev, cid, users):
    task = create_ok(dev, cid)
    assert task["assignee"] == {"id": users[DEV_EMAIL], "name": "Desarrollador 1"}


def test_developer_may_name_themselves_as_assignee(dev, cid, users):
    task = create_ok(dev, cid, assignee_id=users[DEV_EMAIL])
    assert task["assignee"]["id"] == users[DEV_EMAIL]


def test_null_assignee_means_the_caller(dev, cid, users):
    assert create_ok(dev, cid, assignee_id=None)["assignee"]["id"] == users[DEV_EMAIL]


def test_developer_cannot_assign_to_somebody_else(dev, admin, cid, users):
    response = create(dev, cid, assignee_id=users[DEV2_EMAIL])
    assert response.status_code == 403
    assert response.json()["detail"] == MSG_OTHER_ASSIGNEE
    assert list_tasks(admin) == []


def test_admin_assigns_to_another_developer(admin, cid, users):
    task = create_ok(admin, cid, assignee_id=users[DEV_EMAIL])
    assert task["assignee"] == {"id": users[DEV_EMAIL], "name": "Desarrollador 1"}


def test_admin_without_assignee_is_the_assignee(admin, cid, users):
    assert create_ok(admin, cid)["assignee"]["id"] == users[ADMIN_EMAIL]


def test_assignee_must_be_an_active_developer(admin, engine, cid):
    inactive = add_user(engine, "inactivo@empresa.co", is_developer=True, is_active=False)
    only_admin = add_user(engine, "jefe@empresa.co", is_admin=True, is_developer=False)
    for assignee_id in (9999, inactive, only_admin):
        response = create(admin, cid, assignee_id=assignee_id)
        assert response.status_code == 422, assignee_id
        assert response.json()["detail"] == MSG_BAD_ASSIGNEE
    assert list_tasks(admin) == []


def test_client_must_exist_and_be_active(admin, dev, cid):
    missing = create(dev, 9999)
    assert missing.status_code == 422
    assert missing.json()["detail"] == MSG_BAD_CLIENT
    assert admin.patch(f"/clients/{cid}", json={"is_active": False}).status_code == 200
    inactive = create(dev, cid)
    assert inactive.status_code == 422
    assert inactive.json()["detail"] == MSG_BAD_CLIENT
    assert list_tasks(admin) == []


def test_developer_cannot_edit_a_task_of_someone_else(admin, dev, cid, users):
    task_id = create_ok(admin, cid, assignee_id=users[DEV2_EMAIL])["id"]
    response = dev.patch(f"/tasks/{task_id}", json={"title": "Mío"})
    assert response.status_code == 403
    assert response.json()["detail"] == MSG_NOT_OWNER
    assert list_tasks(admin)[0]["title"] == "Bot de facturación"


def test_admin_edits_the_task_of_anyone(admin, cid, users):
    task_id = create_ok(admin, cid, assignee_id=users[DEV_EMAIL])["id"]
    response = admin.patch(f"/tasks/{task_id}", json={"title": "Revisada por el líder"})
    assert response.status_code == 200
    assert response.json()["title"] == "Revisada por el líder"


def test_developer_edits_their_own_task(dev, cid):
    task_id = create_ok(dev, cid)["id"]
    response = dev.patch(f"/tasks/{task_id}", json={"priority": "high"})
    assert response.status_code == 200
    assert response.json()["priority"] == "high"


def test_any_user_with_a_session_can_list_tasks_of_others(admin, dev, cid, users):
    create_ok(admin, cid, assignee_id=users[DEV2_EMAIL])
    listed = list_tasks(dev)
    assert [t["assignee"]["id"] for t in listed] == [users[DEV2_EMAIL]]


def test_developers_can_read_clients_but_not_write_them(dev, cid):
    listed = dev.get("/clients")
    assert listed.status_code == 200
    assert [c["name"] for c in listed.json()] == ["Cliente 1"]
    assert dev.post("/clients", json={"name": "Cliente 2"}).status_code == 403
    assert dev.patch(f"/clients/{cid}", json={"name": "Otro"}).status_code == 403


# --- Creación: cálculo de fechas ---------------------------------------------------------------

# (forma, inicio pedido, inicio guardado, fin, días de desarrollo, estado inicial)
CREATION_CASES = {
    "category-1": ({"category": 1}, "2026-11-17", "2026-11-17", "2026-11-19", 3, "scheduled"),
    "category-2-crosses-a-weekend": (
        {"category": 2},
        "2026-11-17",
        "2026-11-17",
        "2026-11-24",
        6,
        "scheduled",
    ),
    "category-3": ({"category": 3}, "2026-11-17", "2026-11-17", "2026-11-27", 9, "scheduled"),
    "category-4": ({"category": 4}, "2026-11-17", "2026-11-17", "2026-12-02", 12, "scheduled"),
    "saturday-start-moves-to-monday": (
        {"category": 1},
        "2026-11-21",
        "2026-11-23",
        "2026-11-25",
        3,
        "scheduled",
    ),
    "sunday-start-moves-to-monday": (
        {"category": 1},
        "2026-11-22",
        "2026-11-23",
        "2026-11-25",
        3,
        "scheduled",
    ),
    "holiday-start-moves-to-the-next-business-day": (
        {"category": 1},
        "2026-11-16",
        "2026-11-17",
        "2026-11-19",
        3,
        "scheduled",
    ),
    "holiday-start-in-december": (
        {"category": 1},
        "2026-12-08",
        "2026-12-09",
        "2026-12-11",
        3,
        "scheduled",
    ),
    "holiday-in-the-middle-pushes-the-end": (
        {"category": 1},
        "2026-12-04",
        "2026-12-04",
        "2026-12-09",
        3,
        "scheduled",
    ),
    "year-change-skips-new-year": (
        {"category": 2},
        "2026-12-28",
        "2026-12-28",
        "2027-01-05",
        6,
        "scheduled",
    ),
    "three-kings-holiday-pushes-the-end": (
        {"category": 1},
        "2027-01-08",
        "2027-01-08",
        "2027-01-13",
        3,
        "scheduled",
    ),
    "past-start-is-allowed-and-already-in-progress": (
        {"category": 4},
        "2026-11-02",
        "2026-11-03",
        "2026-11-19",
        12,
        "in_progress",
    ),
    "fix-5-days": (
        {"type": "fix", "fix_days": 5},
        "2026-11-17",
        "2026-11-17",
        "2026-11-23",
        5,
        "scheduled",
    ),
    "fix-1-day-on-saturday-ends-the-same-day": (
        {"type": "fix", "fix_days": 1},
        "2026-11-21",
        "2026-11-23",
        "2026-11-23",
        1,
        "scheduled",
    ),
    "fix-10-days-across-christmas-and-new-year": (
        {"type": "fix", "fix_days": 10},
        "2026-12-21",
        "2026-12-21",
        "2027-01-05",
        10,
        "scheduled",
    ),
}


def shape_of(shape):
    """Forma de la tarea tal como va en el cuerpo: los Fix no llevan categoría."""
    if shape.get("type") == "fix":
        return {"category": _OMIT, **shape}
    return dict(shape)


def preview_body(**overrides):
    body = {"type": "bot", "category": 1, "start_date": "2026-11-17"}
    body.update(overrides)
    return {key: value for key, value in body.items() if value is not _OMIT}


@pytest.mark.parametrize(
    ("shape", "requested", "start", "end", "days", "status"),
    list(CREATION_CASES.values()),
    ids=list(CREATION_CASES),
)
def test_creation_computes_the_dates_by_hand(dev, cid, shape, requested, start, end, days, status):
    task = create_ok(dev, cid, start_date=requested, **shape_of(shape))
    assert task["start_date"] == start
    assert task["end_date"] == end
    assert task["development_days"] == days
    assert task["status"] == status
    assert task["type"] == shape.get("type", "bot")
    assert task["category"] == shape.get("category")
    assert task["fix_days"] == shape.get("fix_days")
    assert task["is_overdue"] is False
    listed = list_tasks(dev)
    assert [(t["start_date"], t["end_date"], t["status"]) for t in listed] == [(start, end, status)]


def test_the_saved_start_date_is_the_adjusted_one(dev, cid, engine):
    task = create_ok(dev, cid, start_date="2026-11-21")
    assert db_task(engine, task["id"]).start_date == date(2026, 11, 23)
    assert db_task(engine, task["id"]).end_date == date(2026, 11, 25)


def test_task_out_has_the_documented_shape(dev, cid, users):
    task = create_ok(dev, cid, description="Detalle", priority="high")
    expected = {
        "id", "title", "description", "type", "category", "fix_days", "development_days",
        "priority", "status", "start_date", "end_date", "is_overdue", "created_at", "client",
        "assignee",
    }  # fmt: skip
    assert expected <= set(task)
    assert task["title"] == "Bot de facturación"
    assert task["description"] == "Detalle"
    assert task["priority"] == "high"
    assert task["client"] == {"id": cid, "name": "Cliente 1"}
    assert task["assignee"] == {"id": users[DEV_EMAIL], "name": "Desarrollador 1"}
    assert isinstance(task["created_at"], str)
    assert "password" not in str(task).lower()


def test_defaults_and_trimmed_title(dev, cid):
    task = create_ok(dev, cid, title="  Bot con espacios  ")
    assert task["title"] == "Bot con espacios"
    assert task["description"] == ""
    assert task["priority"] == "medium"


def test_boundary_lengths_are_accepted(dev, admin, cid, users):
    task = create_ok(dev, cid, title="t" * 200, description="d" * 5000)
    assert len(task["title"]) == 200
    assert len(task["description"]) == 5000
    biggest_fix = create_ok(
        admin, cid, type="fix", category=_OMIT, fix_days=3650, assignee_id=users[DEV2_EMAIL]
    )
    assert biggest_fix["development_days"] == 3650


# --- Creación: validaciones de forma -----------------------------------------------------------

SHAPE_ERRORS = {
    "task-without-category": ({"category": _OMIT}, MSG_TASK_SHAPE),
    "task-with-null-category": ({"category": None}, MSG_TASK_SHAPE),
    "task-with-fix-days": ({"fix_days": 3}, MSG_TASK_SHAPE),
    "fix-without-anything": ({"type": "fix", "category": _OMIT}, MSG_FIX_SHAPE),
    "fix-with-category": ({"type": "fix", "category": 2, "fix_days": 3}, MSG_FIX_SHAPE),
    "fix-with-only-category": ({"type": "fix", "category": 1}, MSG_FIX_SHAPE),
}


@pytest.mark.parametrize(
    ("overrides", "message"), list(SHAPE_ERRORS.values()), ids=list(SHAPE_ERRORS)
)
def test_shape_errors_use_the_documented_texts(dev, cid, overrides, message):
    response = create(dev, cid, **overrides)
    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert list_tasks(dev) == []


@pytest.mark.parametrize(
    ("overrides", "message"), list(SHAPE_ERRORS.values()), ids=list(SHAPE_ERRORS)
)
def test_preview_end_validates_the_shape_the_same_way(dev, overrides, message):
    response = dev.post("/tasks/preview-end", json=preview_body(**overrides))
    assert response.status_code == 422
    assert message in response.json()["detail"]


INVALID_BODIES = {
    "category-0": {"category": 0},
    "category-5": {"category": 5},
    "fix-days-0": {"type": "fix", "category": _OMIT, "fix_days": 0},
    "fix-days-3651": {"type": "fix", "category": _OMIT, "fix_days": 3651},
    "empty-title": {"title": ""},
    "blank-title": {"title": "   "},
    "title-too-long": {"title": "t" * 201},
    "missing-title": {"title": _OMIT},
    "description-too-long": {"description": "d" * 5001},
    "unknown-priority": {"priority": "urgent"},
    "unknown-type": {"type": "epic"},
    "invalid-date": {"start_date": "2026-02-30"},
    "text-instead-of-date": {"start_date": "pronto"},
    "datetime-instead-of-date": {"start_date": "2026-11-17T00:00:00"},
    "timestamp-instead-of-date": {"start_date": 946684800},
    "date-before-2000": {"start_date": "1999-12-31"},
    "date-after-2100": {"start_date": "2101-01-01"},
    "missing-start-date": {"start_date": _OMIT},
    "missing-client": {"client_id": _OMIT},
    "missing-type": {"type": _OMIT},
    "status-is-not-accepted": {"status": "closed"},
    "created-by-is-not-accepted": {"created_by_id": 1},
}


@pytest.mark.parametrize("overrides", list(INVALID_BODIES.values()), ids=list(INVALID_BODIES))
def test_invalid_bodies_are_rejected_without_saving(dev, admin, cid, overrides):
    response = create(dev, cid, **overrides)
    assert response.status_code == 422, response.text
    assert list_tasks(admin) == []
    assert audit_rows(admin, "task.created") == []


# --- Estado inicial, promoción automática y atraso ---------------------------------------------


def test_start_on_a_non_business_today_is_scheduled(dev, cid):
    # Hoy es el festivo 2026-11-16: el inicio se ajusta al 17 y es posterior a hoy.
    assert create_ok(dev, cid, start_date="2026-11-16")["status"] == "scheduled"


def test_start_today_is_in_progress_and_tomorrow_is_scheduled(fake_clock, login, cid):
    fake_clock.advance(days=1)  # hoy pasa a ser el martes 2026-11-17
    api = login(DEV_EMAIL)
    assert create_ok(api, cid, start_date="2026-11-17")["status"] == "in_progress"
    assert create_ok(api, cid, start_date="2026-11-18")["status"] == "scheduled"


def test_scheduled_tasks_are_promoted_when_listed(fake_clock, admin, login, cid, engine):
    scheduled = create_ok(admin, cid, start_date="2026-11-17")
    later = create_ok(admin, cid, start_date="2026-11-24")
    assert [t["status"] for t in list_tasks(admin)] == ["scheduled", "scheduled"]

    fake_clock.advance(days=1)  # hoy es el 17
    api = login(ADMIN_EMAIL)
    listed = {t["id"]: t["status"] for t in list_tasks(api)}
    assert listed == {scheduled["id"]: "in_progress", later["id"]: "scheduled"}
    assert db_task(engine, scheduled["id"]).status == "in_progress"
    assert db_task(engine, later["id"]).status == "scheduled"


def test_promotion_leaves_other_statuses_alone(fake_clock, admin, login, cid, engine):
    paused = create_ok(admin, cid, start_date="2026-11-17")["id"]
    testing = create_ok(admin, cid, start_date="2026-11-17")["id"]
    set_state(engine, paused, "paused", end_date=None, pauses=[(date(2026, 11, 17), None)])
    set_state(engine, testing, "testing")
    fake_clock.advance(days=1)
    statuses = {t["id"]: t["status"] for t in list_tasks(login(ADMIN_EMAIL))}
    assert statuses == {paused: "paused", testing: "testing"}


def test_a_task_past_its_end_date_is_overdue(fake_clock, admin, login, cid):
    create_ok(admin, cid, start_date="2026-11-17")  # termina el jueves 19
    fake_clock.advance(days=3)  # hoy es el 19: el último día de trabajo aún no está atrasada
    task = list_tasks(login(ADMIN_EMAIL))[0]
    assert (task["status"], task["end_date"], task["is_overdue"]) == (
        "in_progress",
        "2026-11-19",
        False,
    )
    fake_clock.advance(days=1)  # hoy es el 20
    task = list_tasks(login(ADMIN_EMAIL))[0]
    assert task["status"] == "in_progress"
    assert task["is_overdue"] is True


def test_a_task_created_in_the_past_is_overdue_right_away(dev, cid):
    task = create_ok(dev, cid, start_date="2026-11-10")  # termina el jueves 12
    assert (task["status"], task["end_date"], task["is_overdue"]) == (
        "in_progress",
        "2026-11-12",
        True,
    )


@pytest.mark.parametrize("status", ["paused", "testing", "closed"])
def test_only_in_progress_tasks_are_overdue(admin, cid, engine, status):
    task_id = create_ok(admin, cid, start_date="2026-11-10")["id"]
    if status == "paused":
        set_state(engine, task_id, status, end_date=None, pauses=[(date(2026, 11, 11), None)])
    else:
        set_state(engine, task_id, status)
    assert list_tasks(admin, status=status)[0]["is_overdue"] is False


# --- Límite de 3 tareas activas ----------------------------------------------------------------


def test_three_overlapping_tasks_fit_and_the_fourth_is_a_conflict(dev, admin, cid):
    fill_capacity(dev, cid)
    response = create(dev, cid)
    assert response.status_code == 409
    body = response.json()
    assert body["detail"] == conflict_text("Desarrollador 1", "martes 17 de noviembre de 2026")
    assert body["conflict_day"] == "2026-11-17"
    assert body["conflict_day"] >= TODAY
    assert len(list_tasks(admin)) == 3
    assert len(audit_rows(admin, "task.created")) == 3


FOURTH_TASKS = {
    "starts-after-the-others-end": ("2026-11-20", 1, None, None),
    "overdue-candidate-still-meets-the-later-tasks": (
        "2026-11-10",
        1,
        "2026-11-17",
        "martes 17 de noviembre de 2026",
    ),
    "starts-on-a-weekend-after": ("2026-11-21", 1, None, None),
    "overlaps-only-the-last-day": (
        "2026-11-19",
        2,
        "2026-11-19",
        "jueves 19 de noviembre de 2026",
    ),
    "starts-in-the-past-and-reaches-the-first-day": (
        "2026-11-12",
        1,
        "2026-11-17",
        "martes 17 de noviembre de 2026",
    ),
}


@pytest.mark.parametrize(
    ("start", "category", "conflict_day", "spanish"),
    list(FOURTH_TASKS.values()),
    ids=list(FOURTH_TASKS),
)
def test_the_fourth_task_only_conflicts_when_it_shares_a_day(
    dev, admin, cid, start, category, conflict_day, spanish
):
    fill_capacity(dev, cid)  # tres tareas el 17, 18 y 19
    response = create(dev, cid, start_date=start, category=category)
    if conflict_day is None:
        assert response.status_code == 201, response.text
        assert len(list_tasks(admin)) == 4
    else:
        assert response.status_code == 409
        assert response.json()["conflict_day"] == conflict_day
        assert response.json()["conflict_day"] >= TODAY
        assert response.json()["detail"] == conflict_text("Desarrollador 1", spanish)
        assert len(list_tasks(admin)) == 3


def test_the_reported_day_is_the_first_one_over_the_limit(dev, cid):
    # Dos tareas el 17, 18 y 19 y una tercera de categoría 4 desde el 18: el 17 hay 2, el 18 hay 3.
    fill_capacity(dev, cid, n=2)
    create_ok(dev, cid, start_date="2026-11-18", category=4)
    response = create(dev, cid, start_date="2026-11-17", category=1)
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-18"
    assert response.json()["conflict_day"] >= TODAY
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "miércoles 18 de noviembre de 2026"
    )


def test_tasks_already_in_progress_count_toward_the_limit(dev, cid):
    fill_capacity(dev, cid, start="2026-11-10", category=4)  # en desarrollo, ocupan el 17
    assert list_tasks(dev)[0]["status"] == "in_progress"
    response = create(dev, cid, start_date="2026-11-17")
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-17"
    assert response.json()["conflict_day"] >= TODAY


@pytest.mark.parametrize("status", ["paused", "testing", "closed"])
def test_paused_testing_and_closed_tasks_do_not_count(dev, cid, engine, status):
    ids = fill_capacity(dev, cid)
    if status == "paused":
        set_state(engine, ids[0], status, end_date=None, pauses=[(date(2026, 11, 17), None)])
    else:
        set_state(engine, ids[0], status)
    assert create(dev, cid).status_code == 201
    assert create(dev, cid).status_code == 409  # ahora sí están las tres otra vez


def test_days_inside_a_closed_pause_are_free(dev, cid, engine):
    ids = fill_capacity(dev, cid)
    # La tercera trabajó el 17, estuvo en pausa el 18 y el 19 y retomó el 20: ocupa 17, 20 y 23.
    set_state(
        engine,
        ids[2],
        "in_progress",
        end_date=date(2026, 11, 23),
        pauses=[(date(2026, 11, 18), date(2026, 11, 20))],
    )
    assert create(dev, cid, start_date="2026-11-17").status_code == 409
    # El 18 y el 19 solo quedan dos tareas por día y el 20 solo la que retomó.
    assert create(dev, cid, start_date="2026-11-18").status_code == 201


def test_the_limit_is_per_developer(admin, cid, users):
    fill_capacity(admin, cid, assignee_id=users[DEV_EMAIL])
    assert create(admin, cid, assignee_id=users[DEV_EMAIL]).status_code == 409
    other = fill_capacity(admin, cid, assignee_id=users[DEV2_EMAIL])
    assert len(other) == 3
    assert create(admin, cid, assignee_id=users[DEV2_EMAIL]).status_code == 409
    assert create(admin, cid).status_code == 201  # el líder tiene su propio cupo


def test_the_conflict_names_the_assignee_not_the_caller(admin, cid, users):
    fill_capacity(admin, cid, assignee_id=users[DEV2_EMAIL])
    response = create(admin, cid, assignee_id=users[DEV2_EMAIL])
    assert response.status_code == 409
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 2", "martes 17 de noviembre de 2026"
    )


def test_editing_does_not_count_the_task_itself(dev, cid):
    first, *_ = fill_capacity(dev, cid)  # tres tareas el 17, 18 y 19
    for _ in range(2):  # dos más el 24, 25 y 26
        create_ok(dev, cid, start_date="2026-11-24")
    # Alargar la primera mantiene sus días del 17 al 19 (que ya ocupan las otras dos) y suma el
    # 24 (donde hay dos): si se contara a sí misma, el 17 daría 4 y el 24 también.
    expected_ends = {2: "2026-11-24", 3: "2026-11-27", 4: "2026-12-02"}
    for category, end in expected_ends.items():
        response = patch(dev, first, category=category)
        assert response.status_code == 200, (category, response.text)
        assert response.json()["end_date"] == end
    # Solo chocan las OTRAS: del 24 al 26 hay tres tareas (dos más la primera, que llega al 2 de
    # diciembre), así que otra que se mueva allí tropieza con el 24.
    apart = create_ok(dev, cid, start_date="2026-12-01")["id"]
    response = patch(dev, apart, start_date="2026-11-24")
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-24"


# --- POST /tasks/preview-end -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("shape", "requested", "start", "end", "days", "status"),
    list(CREATION_CASES.values()),
    ids=list(CREATION_CASES),
)
def test_preview_end_matches_what_post_saves(dev, cid, shape, requested, start, end, days, status):
    response = dev.post(
        "/tasks/preview-end", json=preview_body(start_date=requested, **shape_of(shape))
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "start_date": start,
        "end_date": end,
        "development_days": days,
        "conflict_day": None,
    }
    assert list_tasks(dev) == []
    saved = create_ok(dev, cid, start_date=requested, **shape_of(shape))
    assert (saved["start_date"], saved["end_date"]) == (start, end)


def test_preview_end_reports_the_conflict_without_saving(dev, admin, cid):
    fill_capacity(dev, cid)
    response = dev.post("/tasks/preview-end", json=preview_body())
    assert response.status_code == 200
    assert response.json() == {
        "start_date": "2026-11-17",
        "end_date": "2026-11-19",
        "development_days": 3,
        "conflict_day": "2026-11-17",
    }
    assert len(list_tasks(admin)) == 3
    assert len(audit_rows(admin, "task.created")) == 3


def test_preview_end_uses_the_assignee_given(dev, admin, cid, users):
    fill_capacity(admin, cid, assignee_id=users[DEV2_EMAIL])
    # El administrador previsualiza para otro desarrollador y ve su conflicto.
    for_dev2 = admin.post("/tasks/preview-end", json=preview_body(assignee_id=users[DEV2_EMAIL]))
    assert for_dev2.status_code == 200
    assert for_dev2.json()["conflict_day"] == "2026-11-17"
    assert for_dev2.json()["conflict_day"] >= TODAY
    # El desarrollador solo previsualiza para sí mismo: por defecto, explícito o con null.
    for_myself = dev.post("/tasks/preview-end", json=preview_body())
    assert for_myself.json()["conflict_day"] is None
    own = dev.post("/tasks/preview-end", json=preview_body(assignee_id=users[DEV_EMAIL]))
    assert own.status_code == 200 and own.json()["conflict_day"] is None
    explicit_null = dev.post("/tasks/preview-end", json=preview_body(assignee_id=None))
    assert explicit_null.json()["conflict_day"] is None
    # Con el responsable de otra persona, el desarrollador no tiene permiso.
    other = dev.post("/tasks/preview-end", json=preview_body(assignee_id=users[DEV2_EMAIL]))
    assert other.status_code == 403
    assert other.json()["detail"] == "No tienes permiso para asignar tareas a otra persona."


def test_preview_end_does_not_create_anything(dev, admin, cid):
    for _ in range(4):
        assert dev.post("/tasks/preview-end", json=preview_body()).status_code == 200
    assert list_tasks(admin) == []
    assert audit_rows(admin, "task.created") == []


def test_preview_end_rejects_assignees_that_are_not_active_developers(dev, admin, engine):
    inactive = add_user(engine, "inactivo@empresa.co", is_developer=True, is_active=False)
    only_admin = add_user(engine, "jefe@empresa.co", is_admin=True, is_developer=False)
    for assignee_id in (9999, inactive, only_admin):
        response = admin.post("/tasks/preview-end", json=preview_body(assignee_id=assignee_id))
        assert response.status_code == 422, assignee_id
        assert response.json()["detail"] == MSG_BAD_ASSIGNEE
        # Un desarrollador ni siquiera puede nombrar a otra persona.
        forbidden = dev.post("/tasks/preview-end", json=preview_body(assignee_id=assignee_id))
        assert forbidden.status_code == 403, assignee_id


def test_preview_end_rejects_unknown_fields(dev):
    response = dev.post("/tasks/preview-end", json=preview_body(title="No va aquí"))
    assert response.status_code == 422


# --- GET /tasks --------------------------------------------------------------------------------


def three_tasks(admin, cid, users):
    other_client = admin.post("/clients", json={"name": "Cliente 2"}).json()["id"]
    t1 = create_ok(admin, cid, assignee_id=users[DEV_EMAIL], start_date="2026-11-24")["id"]
    t2 = create_ok(admin, other_client, assignee_id=users[DEV2_EMAIL], start_date="2026-11-18")[
        "id"
    ]
    t3 = create_ok(admin, other_client, assignee_id=users[DEV_EMAIL], start_date="2026-11-18")["id"]
    return other_client, t1, t2, t3


def ids_of(tasks):
    return [t["id"] for t in tasks]


def test_list_is_empty_without_tasks(dev):
    assert list_tasks(dev) == []


def test_list_is_ordered_by_start_date_then_id(admin, cid, users):
    _, t1, t2, t3 = three_tasks(admin, cid, users)
    assert ids_of(list_tasks(admin)) == [t2, t3, t1]


def test_filter_by_developer_and_client(admin, cid, users):
    other_client, t1, t2, t3 = three_tasks(admin, cid, users)
    assert ids_of(list_tasks(admin, developer_id=users[DEV_EMAIL])) == [t3, t1]
    assert ids_of(list_tasks(admin, developer_id=users[DEV2_EMAIL])) == [t2]
    assert ids_of(list_tasks(admin, client_id=cid)) == [t1]
    assert ids_of(list_tasks(admin, client_id=other_client)) == [t2, t3]
    both = list_tasks(admin, client_id=other_client, developer_id=users[DEV_EMAIL])
    assert ids_of(both) == [t3]
    assert list_tasks(admin, client_id=cid, developer_id=users[DEV2_EMAIL]) == []
    assert list_tasks(admin, developer_id=9999) == []


def test_filter_by_one_or_several_statuses(admin, cid, users, engine):
    _, t1, t2, t3 = three_tasks(admin, cid, users)
    set_state(engine, t3, "testing")
    set_state(engine, t2, "paused", end_date=None, pauses=[(date(2026, 11, 19), None)])
    assert ids_of(list_tasks(admin, status="scheduled")) == [t1]
    assert ids_of(list_tasks(admin, status="testing")) == [t3]
    assert ids_of(list_tasks(admin, status=["testing", "paused"])) == [t2, t3]
    assert ids_of(list_tasks(admin, status=["scheduled", "paused", "testing"])) == [t2, t3, t1]
    assert list_tasks(admin, status="closed") == []
    paused = list_tasks(admin, status="paused")[0]
    assert paused["end_date"] is None


def test_pagination(admin, cid):
    starts = ["2026-11-19", "2026-11-17", "2026-11-23", "2026-11-17", "2026-11-20"]
    ids = [
        create_ok(admin, cid, type="fix", category=_OMIT, fix_days=1, start_date=start)["id"]
        for start in starts
    ]
    ordered = [ids[1], ids[3], ids[0], ids[4], ids[2]]  # por inicio y, si empatan, por id
    assert ids_of(list_tasks(admin)) == ordered
    assert ids_of(list_tasks(admin, limit=2)) == ordered[:2]
    assert ids_of(list_tasks(admin, limit=2, offset=2)) == ordered[2:4]
    assert ids_of(list_tasks(admin, limit=2, offset=4)) == ordered[4:]
    assert list_tasks(admin, limit=2, offset=10) == []
    assert ids_of(list_tasks(admin, limit=500)) == ordered
    assert ids_of(list_tasks(admin, offset=3)) == ordered[3:]


@pytest.mark.parametrize(
    "params",
    [
        {"status": "inventado"},
        {"status": ["scheduled", "inventado"]},
        {"limit": 0},
        {"limit": 501},
        {"limit": "muchos"},
        {"offset": -1},
        {"offset": 2_147_483_648},
        {"developer_id": "abc"},
        {"client_id": "abc"},
    ],
)
def test_invalid_query_parameters_are_422(admin, params):
    assert admin.get("/tasks", params=params).status_code == 422


def test_listed_items_have_the_task_shape(admin, cid, users):
    create_ok(admin, cid, assignee_id=users[DEV_EMAIL], description="Detalle")
    item = list_tasks(admin)[0]
    assert item["client"] == {"id": cid, "name": "Cliente 1"}
    assert item["assignee"] == {"id": users[DEV_EMAIL], "name": "Desarrollador 1"}
    assert item["development_days"] == 3
    assert item["description"] == "Detalle"


# --- PATCH /tasks/{id} -------------------------------------------------------------------------


def patch(api, task_id, **body):
    return api.patch(f"/tasks/{task_id}", json=body)


def patch_ok(api, task_id, **body):
    response = patch(api, task_id, **body)
    assert response.status_code == 200, response.text
    return response.json()


def test_patch_changes_title_description_priority_and_client(dev, admin, cid):
    other_client = admin.post("/clients", json={"name": "Cliente 2"}).json()["id"]
    task = create_ok(dev, cid)
    updated = patch_ok(
        dev,
        task["id"],
        title="Nuevo título",
        description="Otra descripción",
        priority="high",
        client_id=other_client,
    )
    assert updated["title"] == "Nuevo título"
    assert updated["description"] == "Otra descripción"
    assert updated["priority"] == "high"
    assert updated["client"] == {"id": other_client, "name": "Cliente 2"}
    for field in ("start_date", "end_date", "status", "category", "development_days"):
        assert updated[field] == task[field], field
    assert list_tasks(dev)[0]["title"] == "Nuevo título"


def test_patch_rejects_a_missing_or_inactive_client(dev, admin, cid):
    task_id = create_ok(dev, cid)["id"]
    inactive = admin.post("/clients", json={"name": "Cliente 2"}).json()["id"]
    admin.patch(f"/clients/{inactive}", json={"is_active": False})
    for client_id in (9999, inactive):
        response = patch(dev, task_id, client_id=client_id)
        assert response.status_code == 422
        assert response.json()["detail"] == MSG_BAD_CLIENT


def test_changing_the_category_in_progress_recalculates_the_end(admin, cid):
    # Inicia el martes 10 de noviembre; el festivo del lunes 16 no se trabaja.
    task = create_ok(admin, cid, start_date="2026-11-10", category=1)
    assert (task["status"], task["end_date"]) == ("in_progress", "2026-11-12")
    expected = [
        (2, 6, "2026-11-18"),  # 10, 11, 12, 13, 17, 18
        (3, 9, "2026-11-23"),  # ... 19, 20, 23
        (4, 12, "2026-11-26"),  # ... 24, 25, 26
        (1, 3, "2026-11-12"),  # ya se trabajó más de lo nuevo: el fin queda en el pasado
    ]
    for category, days, end in expected:
        updated = patch_ok(admin, task["id"], category=category)
        assert updated["category"] == category
        assert updated["development_days"] == days
        assert updated["end_date"] == end
        assert updated["start_date"] == "2026-11-10"
        assert updated["status"] == "in_progress"
    assert updated["is_overdue"] is True


def test_changing_the_category_keeps_a_scheduled_task_scheduled(dev, cid):
    task = create_ok(dev, cid, category=1)
    updated = patch_ok(dev, task["id"], category=2)
    assert (updated["status"], updated["end_date"]) == ("scheduled", "2026-11-24")


def test_changing_fix_days_recalculates_the_end(dev, cid):
    task = create_ok(dev, cid, type="fix", category=_OMIT, fix_days=5)
    assert task["end_date"] == "2026-11-23"
    updated = patch_ok(dev, task["id"], fix_days=8)  # 17, 18, 19, 20, 23, 24, 25, 26
    assert (updated["fix_days"], updated["development_days"]) == (8, 8)
    assert updated["end_date"] == "2026-11-26"


def test_the_recalculation_respects_the_recorded_pauses(admin, cid, engine):
    task_id = create_ok(admin, cid, start_date="2026-11-10", category=2)["id"]
    # Trabajó el 10, pausó el 11 y el 12 y retomó el 13: seis días hábiles terminan el 20.
    set_state(
        engine,
        task_id,
        "in_progress",
        end_date=date(2026, 11, 20),
        pauses=[(date(2026, 11, 11), date(2026, 11, 13))],
    )
    # Nueve días: 10, 13, 17, 18, 19, 20, 23, 24 y 25 (el 16 es festivo).
    longer = patch_ok(admin, task_id, category=3)
    assert (longer["end_date"], longer["status"]) == ("2026-11-25", "in_progress")
    # Tres días: 10, 13 y 17.
    shorter = patch_ok(admin, task_id, category=1)
    assert (shorter["end_date"], shorter["is_overdue"]) == ("2026-11-17", False)
    # Mover el inicio al lunes 9: 9, 10, (pausa 11 y 12), 13, 17, 18 y 19 son seis.
    moved = patch_ok(admin, task_id, category=2, start_date="2026-11-09")
    assert (moved["start_date"], moved["end_date"]) == ("2026-11-09", "2026-11-19")
    # Un inicio posterior a la pausa registrada no es válido.
    late = patch(admin, task_id, start_date="2026-11-12")
    assert late.status_code == 422
    assert late.json()["detail"] == MSG_BEFORE_PAUSE


def test_moving_the_start_adjusts_it_and_updates_the_status(dev, cid, engine):
    task = create_ok(dev, cid, category=1)
    moved = patch_ok(dev, task["id"], start_date="2026-11-21")  # sábado
    assert (moved["start_date"], moved["end_date"]) == ("2026-11-23", "2026-11-25")
    assert moved["status"] == "scheduled"
    assert db_task(engine, task["id"]).start_date == date(2026, 11, 23)

    started = patch_ok(dev, task["id"], start_date="2026-11-10")
    assert (started["start_date"], started["end_date"]) == ("2026-11-10", "2026-11-12")
    assert started["status"] == "in_progress"

    back = patch_ok(dev, task["id"], start_date="2026-11-24")
    assert (back["start_date"], back["end_date"]) == ("2026-11-24", "2026-11-26")
    assert back["status"] == "scheduled"


def test_moving_the_start_into_a_full_day_is_a_conflict(dev, admin, cid):
    fill_capacity(dev, cid)  # 17, 18 y 19 con tres tareas
    fourth = create_ok(dev, cid, start_date="2026-11-24")
    response = patch(dev, fourth["id"], start_date="2026-11-18")
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-18"
    assert response.json()["conflict_day"] >= TODAY
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 1", "miércoles 18 de noviembre de 2026"
    )
    unchanged = [t for t in list_tasks(admin) if t["id"] == fourth["id"]][0]
    assert (unchanged["start_date"], unchanged["end_date"]) == ("2026-11-24", "2026-11-26")
    assert audit_rows(admin, "task.updated") == []


def test_a_longer_category_that_reaches_a_full_day_is_a_conflict(dev, cid):
    fill_capacity(dev, cid, start="2026-11-26")  # tres tareas el 26, 27 y 30
    apart = create_ok(dev, cid, start_date="2026-11-23", category=1)  # 23, 24 y 25
    response = patch(dev, apart["id"], category=2)  # ahora llega hasta el 30
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-26"
    assert response.json()["conflict_day"] >= TODAY
    unchanged = [t for t in list_tasks(dev) if t["id"] == apart["id"]][0]
    assert (unchanged["category"], unchanged["end_date"]) == (1, "2026-11-25")


@pytest.mark.parametrize("status", ["testing", "paused", "closed"])
def test_an_overdue_candidate_fits_when_no_later_task_is_active(dev, cid, engine, status):
    ids = fill_capacity(dev, cid)  # tres tareas el 17, 18 y 19
    assert create(dev, cid, start_date="2026-11-10").status_code == 409  # atrasada: choca
    for task_id in ids:
        if status == "paused":
            set_state(engine, task_id, status, end_date=None, pauses=[(date(2026, 11, 17), None)])
        else:
            set_state(engine, task_id, status)
    assert create(dev, cid, start_date="2026-11-10").status_code == 201


def test_only_the_admin_reassigns_a_task(dev, admin, cid, users):
    task_id = create_ok(dev, cid)["id"]
    forbidden = patch(dev, task_id, assignee_id=users[DEV2_EMAIL])
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == MSG_OTHER_ASSIGNEE
    assert list_tasks(admin)[0]["assignee"]["id"] == users[DEV_EMAIL]

    same = patch(dev, task_id, assignee_id=users[DEV_EMAIL])  # el mismo valor se ignora
    assert same.status_code == 200
    assert same.json()["assignee"]["id"] == users[DEV_EMAIL]

    moved = patch_ok(admin, task_id, assignee_id=users[DEV2_EMAIL])
    assert moved["assignee"] == {"id": users[DEV2_EMAIL], "name": "Desarrollador 2"}
    assert list_tasks(admin)[0]["assignee"]["id"] == users[DEV2_EMAIL]


def test_reassigning_checks_the_limit_of_the_new_assignee(dev, admin, cid, users):
    fill_capacity(admin, cid, assignee_id=users[DEV2_EMAIL])
    overlapping = create_ok(dev, cid, start_date="2026-11-17")["id"]
    apart = create_ok(dev, cid, start_date="2026-11-24")["id"]

    response = patch(admin, overlapping, assignee_id=users[DEV2_EMAIL])
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-17"
    assert response.json()["conflict_day"] >= TODAY
    assert response.json()["detail"] == conflict_text(
        "Desarrollador 2", "martes 17 de noviembre de 2026"
    )
    still = {t["id"]: t["assignee"]["id"] for t in list_tasks(admin)}
    assert still[overlapping] == users[DEV_EMAIL]

    moved = patch_ok(admin, apart, assignee_id=users[DEV2_EMAIL])
    assert moved["assignee"]["id"] == users[DEV2_EMAIL]


def test_reassigning_to_someone_who_is_not_an_active_developer_is_422(admin, cid, engine):
    task_id = create_ok(admin, cid)["id"]
    inactive = add_user(engine, "inactivo@empresa.co", is_developer=True, is_active=False)
    only_admin = add_user(engine, "jefe@empresa.co", is_admin=True, is_developer=False)
    for assignee_id in (9999, inactive, only_admin):
        response = patch(admin, task_id, assignee_id=assignee_id)
        assert response.status_code == 422, assignee_id
        assert response.json()["detail"] == MSG_BAD_ASSIGNEE


def test_a_task_in_testing_only_accepts_basic_data(admin, cid, users, engine):
    other_client = admin.post("/clients", json={"name": "Cliente 2"}).json()["id"]
    task = create_ok(admin, cid, assignee_id=users[DEV_EMAIL])
    fix = create_ok(
        admin, cid, type="fix", category=_OMIT, fix_days=2, start_date="2026-11-17",
        assignee_id=users[DEV2_EMAIL],
    )  # fmt: skip
    set_state(engine, task["id"], "testing")
    set_state(engine, fix["id"], "testing")

    updated = patch_ok(
        admin, task["id"], title="Nuevo título", description="Nota", priority="low",
        client_id=other_client,
    )  # fmt: skip
    assert updated["status"] == "testing"
    assert updated["client"]["id"] == other_client
    assert (updated["start_date"], updated["end_date"]) == (task["start_date"], task["end_date"])

    locked = [
        (task["id"], {"start_date": "2026-11-30"}),
        (task["id"], {"category": 2}),
        (fix["id"], {"fix_days": 4}),
    ]
    for task_id, body in locked:
        response = patch(admin, task_id, **body)
        assert response.status_code == 409, body
        assert response.json()["detail"] == MSG_CALENDAR_LOCKED
    # Lo único del calendario que cambia en pruebas es el responsable, y solo el líder (si el
    # responsable ya no está): el resto del calendario sigue bloqueado aunque venga junto.
    mixed = patch(admin, task["id"], assignee_id=users[DEV2_EMAIL], category=2)
    assert mixed.status_code == 409
    moved = patch_ok(admin, task["id"], assignee_id=users[DEV2_EMAIL])
    assert moved["status"] == "testing" and moved["assignee"]["id"] == users[DEV2_EMAIL]
    after = {t["id"]: t for t in list_tasks(admin)}
    assert after[task["id"]]["end_date"] == task["end_date"]
    assert after[fix["id"]]["development_days"] == 2


def test_a_closed_task_cannot_be_edited(admin, dev, cid, engine):
    task_id = create_ok(dev, cid)["id"]
    set_state(engine, task_id, "closed")
    for api in (dev, admin):
        for body in (
            {"title": "Otro"},
            {"priority": "high"},
            {"category": 2},
            {"description": "x"},
        ):
            response = patch(api, task_id, **body)
            assert response.status_code == 409, body
            assert response.json()["detail"] == MSG_CLOSED
    assert list_tasks(admin, status="closed")[0]["title"] == "Bot de facturación"


def test_a_paused_task_changes_its_category_without_an_end_date(dev, admin, cid, engine):
    task_id = create_ok(dev, cid, category=2)["id"]
    set_state(engine, task_id, "paused", end_date=None, pauses=[(date(2026, 11, 19), None)])
    updated = patch_ok(dev, task_id, category=3)
    assert updated["category"] == 3
    assert updated["development_days"] == 9
    assert updated["end_date"] is None
    assert updated["status"] == "paused"
    assert updated["is_overdue"] is False
    assert db_task(engine, task_id).end_date is None
    assert audit_rows(admin, "task.updated")[0]["detail"]["changes"]["category"] == [2, 3]


def test_a_paused_task_skips_the_limit_and_keeps_its_end_empty(admin, dev, cid, users, engine):
    task_id = create_ok(dev, cid, start_date="2026-11-17")["id"]
    set_state(engine, task_id, "paused", end_date=None, pauses=[(date(2026, 11, 18), None)])
    fill_capacity(admin, cid, assignee_id=users[DEV_EMAIL])  # el cupo del 17 al 19 queda lleno
    fill_capacity(admin, cid, assignee_id=users[DEV2_EMAIL])
    moved = patch_ok(dev, task_id, start_date="2026-11-17", category=4)
    assert moved["end_date"] is None
    reassigned = patch_ok(admin, task_id, assignee_id=users[DEV2_EMAIL])
    assert (reassigned["assignee"]["id"], reassigned["end_date"]) == (users[DEV2_EMAIL], None)


def test_a_paused_task_cannot_start_after_its_pause(dev, cid, engine):
    task_id = create_ok(dev, cid, category=2)["id"]
    set_state(engine, task_id, "paused", end_date=None, pauses=[(date(2026, 11, 19), None)])
    late = patch(dev, task_id, start_date="2026-11-20")
    assert late.status_code == 422
    assert late.json()["detail"] == MSG_BEFORE_PAUSE
    earlier = patch_ok(dev, task_id, start_date="2026-11-18")
    assert (earlier["start_date"], earlier["end_date"], earlier["status"]) == (
        "2026-11-18",
        None,
        "paused",
    )


def test_the_category_of_a_fix_and_the_days_of_a_task_are_rejected(dev, admin, cid):
    task_id = create_ok(dev, cid)["id"]
    fix_id = create_ok(dev, cid, type="fix", category=_OMIT, fix_days=1, start_date="2026-12-01")[
        "id"
    ]
    wrong_days = patch(dev, task_id, fix_days=3)
    assert wrong_days.status_code == 422
    assert MSG_TASK_SHAPE in wrong_days.json()["detail"]
    wrong_category = patch(dev, fix_id, category=2)
    assert wrong_category.status_code == 422
    assert MSG_FIX_SHAPE in wrong_category.json()["detail"]
    after = {t["id"]: t for t in list_tasks(admin)}
    assert after[task_id]["fix_days"] is None
    assert after[fix_id]["category"] is None


@pytest.mark.parametrize(
    "body",
    [{"type": "fix"}, {"status": "closed"}, {"end_date": "2026-12-01"}, {"created_by_id": 1}],
)
def test_patch_rejects_fields_it_does_not_accept(dev, cid, body):
    task_id = create_ok(dev, cid)["id"]
    assert patch(dev, task_id, **body).status_code == 422


def test_patch_without_changes_is_200_and_leaves_no_audit_row(dev, admin, cid):
    task = create_ok(dev, cid, title="Sin cambios")
    before = len(audit_rows(admin, "task.updated"))
    for body in (
        {},
        {"title": "Sin cambios"},
        {"title": None, "priority": None, "category": None, "client_id": None},
        {"priority": "medium", "category": 1, "client_id": cid},
    ):
        response = patch(dev, task["id"], **body)
        assert response.status_code == 200, body
        for field in ("title", "status", "start_date", "end_date", "priority", "category"):
            assert response.json()[field] == task[field], (body, field)
    assert len(audit_rows(admin, "task.updated")) == before == 0
    patch_ok(dev, task["id"], title="Con cambios")
    assert len(audit_rows(admin, "task.updated")) == 1


def test_patch_of_a_missing_task_is_404(dev, admin):
    for api in (dev, admin):
        response = patch(api, 9999, title="Nada")
        assert response.status_code == 404
        assert response.json() == {"detail": MSG_NOT_FOUND}


@pytest.mark.parametrize("task_id", [0, -1, 2_147_483_648, 99_999_999_999_999_999_999])
def test_patch_with_an_out_of_range_id_is_422(admin, task_id):
    assert patch(admin, task_id, title="Nada").status_code == 422


# --- Auditoría ---------------------------------------------------------------------------------


def test_creation_is_audited(dev, admin, cid, users):
    task = create_ok(dev, cid, start_date="2026-11-21", category=2)
    rows = audit_rows(admin, "task.created")
    assert len(rows) == 1
    row = rows[0]
    assert row["user_id"] == users[DEV_EMAIL]
    assert row["entity_type"] == "task"
    assert row["entity_id"] == task["id"]
    expected = {
        "title": "Bot de facturación",
        "type": "bot",
        "client_id": cid,
        "assignee_id": users[DEV_EMAIL],
        "start_date": "2026-11-23",
        "end_date": "2026-11-30",
    }
    for key, value in expected.items():
        assert row["detail"][key] == value, key


def test_creation_by_the_admin_for_a_developer_records_both_people(admin, cid, users):
    create_ok(admin, cid, assignee_id=users[DEV_EMAIL])
    row = audit_rows(admin, "task.created")[0]
    assert row["user_id"] == users[ADMIN_EMAIL]
    assert row["detail"]["assignee_id"] == users[DEV_EMAIL]


def test_update_is_audited_with_fields_and_changes(dev, admin, cid):
    task = create_ok(dev, cid, start_date="2026-11-10", category=1)
    patch_ok(dev, task["id"], title="Bot renombrado", category=2)
    rows = audit_rows(admin, "task.updated")
    assert len(rows) == 1
    row = rows[0]
    assert (row["entity_type"], row["entity_id"]) == ("task", task["id"])
    detail = row["detail"]
    assert {"title", "category"} <= set(detail["fields"])
    assert detail["changes"]["title"] == ["Bot de facturación", "Bot renombrado"]
    assert detail["changes"]["category"] == [1, 2]
    assert detail["changes"]["end_date"] == ["2026-11-12", "2026-11-18"]
    assert "start_date" not in detail["changes"]


def test_update_audit_records_the_new_assignee_and_iso_dates(admin, cid, users):
    task = create_ok(admin, cid, assignee_id=users[DEV_EMAIL])
    patch_ok(admin, task["id"], assignee_id=users[DEV2_EMAIL], start_date="2026-11-24")
    detail = audit_rows(admin, "task.updated")[0]["detail"]
    assert detail["changes"]["assignee_id"] == [users[DEV_EMAIL], users[DEV2_EMAIL]]
    assert detail["changes"]["start_date"] == ["2026-11-17", "2026-11-24"]
    assert detail["changes"]["end_date"] == ["2026-11-19", "2026-11-26"]


def test_rejected_operations_leave_no_task_audit_rows(dev, admin, cid, users):
    fill_capacity(dev, cid)
    create(dev, cid)  # 409
    create(dev, cid, category=_OMIT)  # 422
    create(dev, cid, assignee_id=users[DEV2_EMAIL])  # 403
    patch(dev, 9999, title="Nada")  # 404
    assert len(audit_rows(admin, "task.created")) == 3
    assert audit_rows(admin, "task.updated") == []


def test_task_audit_rows_hold_no_sensitive_data(dev, admin, cid):
    task = create_ok(dev, cid, description="Detalle largo")
    patch_ok(dev, task["id"], title="Otro título", description="Otro detalle")
    rows = audit_rows(admin, "task.created") + audit_rows(admin, "task.updated")
    assert len(rows) == 2
    text = str(rows).lower()
    for forbidden in ("password", "token", "secret", "hash", dev.headers["X-CSRF-Token"].lower()):
        assert forbidden not in text, forbidden
    assert "detalle" not in admin.get("/audit", params={"limit": 200}).text.lower()


def test_update_audit_lists_the_description_field_but_never_its_text(dev, admin, cid):
    task = create_ok(dev, cid, description="Credenciales confidenciales del cliente")
    patch_ok(dev, task["id"], description="Nueva nota reservada", title="Título público")
    detail = audit_rows(admin, "task.updated")[0]["detail"]
    assert {"description", "title"} <= set(detail["fields"])
    assert "description" not in detail["changes"]
    assert detail["changes"]["title"] == ["Bot de facturación", "Título público"]
    everything = admin.get("/audit", params={"limit": 200}).text.lower()
    for fragment in ("confidenciales", "credenciales", "reservada", "nueva nota"):
        assert fragment not in everything, fragment


def test_developers_cannot_read_the_audit_log(dev, cid):
    create_ok(dev, cid)
    assert dev.get("/audit", params={"action": "task.created"}).status_code == 403


# --- Tareas atrasadas: siguen ocupando cupo ----------------------------------------------------

LONG_AFTER = "martes 24 de noviembre de 2026"


def overdue_trio(fake_clock, dev, login, cid):
    """Tres tareas del 17 al 19 de dev1 y el reloj en el martes 24: las tres están atrasadas."""
    ids = fill_capacity(dev, cid)
    fake_clock.advance(days=8)  # hoy es el martes 2026-11-24
    api = login(DEV_EMAIL)
    listed = list_tasks(api)  # promueve las programadas
    assert [t["id"] for t in listed] == ids
    return ids, api


def test_overdue_tasks_are_still_in_progress_and_overdue(fake_clock, dev, login, cid):
    _, api = overdue_trio(fake_clock, dev, login, cid)
    for task in list_tasks(api):
        assert (task["status"], task["end_date"], task["is_overdue"]) == (
            "in_progress",
            "2026-11-19",
            True,
        )


def test_overdue_tasks_keep_occupying_their_slot(fake_clock, dev, login, cid):
    _, api = overdue_trio(fake_clock, dev, login, cid)

    today = create(api, cid, start_date="2026-11-24")
    assert today.status_code == 409
    assert today.json()["conflict_day"] == "2026-11-24"
    assert today.json()["detail"] == conflict_text("Desarrollador 1", LONG_AFTER)

    future = create(api, cid, start_date="2026-12-01")
    assert future.status_code == 409
    assert future.json()["conflict_day"] == "2026-12-01"
    assert future.json()["detail"] == conflict_text(
        "Desarrollador 1", "martes 1 de diciembre de 2026"
    )
    assert len(list_tasks(api)) == 3


def test_preview_end_reports_the_slot_taken_by_overdue_tasks(fake_clock, dev, login, cid):
    _, api = overdue_trio(fake_clock, dev, login, cid)
    for start in ("2026-11-24", "2026-12-01"):
        response = api.post("/tasks/preview-end", json=preview_body(start_date=start))
        assert response.status_code == 200, response.text
        assert response.json()["conflict_day"] == start


@pytest.mark.parametrize("status", ["testing", "paused", "closed"])
def test_an_overdue_task_frees_its_slot_when_it_leaves_the_active_states(
    fake_clock, dev, login, cid, engine, status
):
    ids, api = overdue_trio(fake_clock, dev, login, cid)
    if status == "paused":
        set_state(engine, ids[0], status, end_date=None, pauses=[(date(2026, 11, 20), None)])
    else:
        set_state(engine, ids[0], status)
    assert create(api, cid, start_date="2026-11-24").status_code == 201


def test_lowering_the_category_of_a_worked_task_takes_todays_slot(
    fake_clock, dev, login, cid, engine, users
):
    # Categoría 4 desde el 10: trabajó 10, 11, 12, 13, 17, 18, 19, 20 y 23 y termina el 26.
    worked = create_ok(dev, cid, start_date="2026-11-10", category=4)
    assert worked["end_date"] == "2026-11-26"
    fake_clock.advance(days=8)  # hoy es el 24
    api = login(DEV_EMAIL)
    for _ in range(2):  # con ella son tres tareas del 24 al 26
        assert create(api, cid, start_date="2026-11-24").status_code == 201

    # Con solo otras dos activas hoy, bajar la categoría cabe: queda atrasada (fin el 12).
    lowered = patch_ok(api, worked["id"], category=1)
    assert (lowered["end_date"], lowered["is_overdue"]) == ("2026-11-12", True)
    patch_ok(api, worked["id"], category=4)  # vuelve a terminar el 26

    # Una tercera tarea activa de dev1 el 24, puesta directamente en la base.
    with Session(engine) as db:
        db.add(
            Task(
                title="Puesta en la base",
                client_id=cid,
                assignee_id=users[DEV_EMAIL],
                created_by_id=users[DEV_EMAIL],
                type="bot",
                category=1,
                status="in_progress",
                start_date=date(2026, 11, 24),
                end_date=date(2026, 11, 26),
            )
        )
        db.commit()
    response = patch(api, worked["id"], category=1)
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-24"
    assert response.json()["detail"] == conflict_text("Desarrollador 1", LONG_AFTER)
    unchanged = [t for t in list_tasks(api) if t["id"] == worked["id"]][0]
    assert (unchanged["category"], unchanged["end_date"]) == (4, "2026-11-26")


# --- Solo se revisan los días desde hoy --------------------------------------------------------


def test_a_past_start_that_only_overlaps_past_days_still_conflicts_when_the_others_are_overdue(
    dev, cid
):
    # Tres tareas atrasadas (10, 11 y 12) siguen ocupando cupo hoy y mientras no pasen a pruebas;
    # una nueva que ya terminó también sería atrasada, así que no cabe. Hoy (lunes festivo) no es
    # hábil: el primer día revisado es el siguiente día hábil.
    fill_capacity(dev, cid, start="2026-11-10")
    for start in ("2026-11-10", "2026-11-11"):
        response = create(dev, cid, start_date=start)
        assert response.status_code == 409, response.text
        assert response.json()["conflict_day"] == "2026-11-17"
    preview = dev.post("/tasks/preview-end", json=preview_body(start_date="2026-11-10"))
    assert preview.json()["conflict_day"] == "2026-11-17"


def test_a_past_start_that_reaches_a_crowded_future_day_is_a_conflict(dev, cid):
    fill_capacity(dev, cid, start="2026-11-17")
    response = create(dev, cid, start_date="2026-11-12")  # 12, 13 y 17
    assert response.status_code == 409
    assert response.json()["conflict_day"] == "2026-11-17"
    assert response.json()["conflict_day"] >= TODAY


# --- Texto ------------------------------------------------------------------------------------

BAD_TITLES = {
    "nul": "Bot\x00malo",
    "line-feed": "Bot\nmalo",
    "crlf": "Bot\r\nmalo",
    "escape": "Bot\x1bmalo",
    "only-zero-width": "​​​",
    "only-bidi-override": "‮",
    "zero-width-and-spaces": " ​ ‮ ",
    "only-spaces": "     ",
}


@pytest.mark.parametrize("title", list(BAD_TITLES.values()), ids=list(BAD_TITLES))
def test_unsafe_or_invisible_titles_are_rejected_on_post_and_patch(dev, admin, cid, title):
    response = create(dev, cid, title=title)
    assert response.status_code == 422, response.text
    assert list_tasks(admin) == []
    task_id = create_ok(dev, cid)["id"]
    response = patch(dev, task_id, title=title)
    assert response.status_code == 422, response.text
    assert list_tasks(admin)[0]["title"] == "Bot de facturación"


@pytest.mark.parametrize("description", ["Nota\x00", "Nota\x1b[31m"], ids=["nul", "escape"])
def test_control_characters_in_the_description_are_rejected(dev, admin, cid, description):
    assert create(dev, cid, description=description).status_code == 422
    assert list_tasks(admin) == []
    task_id = create_ok(dev, cid)["id"]
    assert patch(dev, task_id, description=description).status_code == 422
    assert list_tasks(admin)[0]["description"] == ""


def test_line_breaks_and_tabs_are_valid_in_the_description(dev, cid):
    text = "uno\ndos\r\ntres\tcuatro"
    task = create_ok(dev, cid, description=text)
    assert "\n" in task["description"]
    assert "\t" in task["description"]
    updated = patch_ok(dev, task["id"], description="otra\nlínea\ty\rmás")
    assert "\n" in updated["description"]


def test_accents_enye_and_emoji_are_valid_in_the_title(dev, cid):
    task = create_ok(dev, cid, title="Integración con el ñandú 🚀")
    assert task["title"] == "Integración con el ñandú 🚀"
    assert patch_ok(dev, task["id"], title="Reunión ✅ de año")["title"] == "Reunión ✅ de año"


# --- start_date estricta -----------------------------------------------------------------------

RANGE_MESSAGE = "La fecha de inicio debe estar entre 2000-01-01 y 2100-12-31."


@pytest.mark.parametrize("start", ["1999-12-31", "2101-01-01", "0001-01-01", "9999-12-31"])
def test_start_dates_outside_2000_2100_are_rejected(dev, admin, cid, start):
    response = create(dev, cid, start_date=start)
    assert response.status_code == 422
    assert response.json()["detail"] == RANGE_MESSAGE
    preview = dev.post("/tasks/preview-end", json=preview_body(start_date=start))
    assert preview.status_code == 422
    assert preview.json()["detail"] == RANGE_MESSAGE
    assert list_tasks(admin) == []


@pytest.mark.parametrize("start", ["2026-11-17T00:00:00", 946684800, "2026-11-17Z"])
def test_start_date_must_be_a_plain_date(dev, cid, start):
    assert create(dev, cid, start_date=start).status_code == 422
    assert dev.post("/tasks/preview-end", json=preview_body(start_date=start)).status_code == 422


def test_the_first_day_of_the_range_is_accepted(dev, cid):
    task = create_ok(dev, cid, start_date="2000-01-01")  # sábado: pasa al lunes 3
    assert (task["start_date"], task["end_date"]) == ("2000-01-03", "2000-01-05")
    assert task["status"] == "in_progress"


# --- GET /tasks sin cerradas -------------------------------------------------------------------


def test_closed_tasks_only_appear_when_asked_for(admin, cid, engine, users):
    open_id = create_ok(admin, cid, start_date="2026-11-17", assignee_id=users[DEV_EMAIL])["id"]
    closed_id = create_ok(admin, cid, start_date="2026-11-24", assignee_id=users[DEV_EMAIL])["id"]
    set_state(engine, closed_id, "closed")
    assert ids_of(list_tasks(admin)) == [open_id]
    assert ids_of(list_tasks(admin, developer_id=users[DEV_EMAIL])) == [open_id]
    assert ids_of(list_tasks(admin, status="closed")) == [closed_id]
    assert ids_of(list_tasks(admin, status=["closed", "scheduled"])) == [open_id, closed_id]
    set_state(engine, open_id, "in_progress")
    assert ids_of(list_tasks(admin, status=["closed", "in_progress"])) == [open_id, closed_id]


# --- Tope del cuerpo ---------------------------------------------------------------------------

TOO_BIG = "La petición es demasiado grande."


def test_a_body_over_one_mib_is_413_even_without_a_session(dev, anonymous, cid):
    huge = task_body(cid, description="x" * 1_200_000)
    for api in (dev, anonymous):
        response = api.post("/tasks", json=huge)
        assert response.status_code == 413
        assert response.json()["detail"] == TOO_BIG


def test_a_body_below_the_cap_gets_the_normal_shape_error(dev, cid):
    response = create(dev, cid, description="x" * 900_000)
    assert response.status_code == 422
    assert "demasiado grande" not in response.json()["detail"]


# --- Mensajes 422 en español -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"start_date": "pronto"}, "Fecha de inicio: Fecha no válida; usa el formato AAAA-MM-DD."),
        ({"category": "a"}, "Categoría: Debe ser un número entero."),
        ({"category": 2.0}, "Categoría: Debe ser un número entero."),
        ({"type": "otro"}, "Tipo: Valor no permitido."),
    ],
    ids=["date-text", "category-text", "category-float", "unknown-type"],
)
def test_documented_validation_messages(dev, cid, overrides, message):
    response = create(dev, cid, **overrides)
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == message
    assert list_tasks(dev) == []


def test_a_json_list_instead_of_an_object_is_422(dev):
    response = dev.post("/tasks", json=[{"title": "x"}])
    assert response.status_code == 422
    assert response.json()["detail"] == "El cuerpo debe ser un objeto JSON."


@pytest.mark.parametrize(
    ("overrides", "label"),
    [
        ({"title": _OMIT}, "Título"),
        ({"title": "t" * 201}, "Título"),
        ({"description": "d" * 5001}, "Descripción"),
        ({"client_id": _OMIT}, "Cliente"),
        ({"client_id": "abc"}, "Cliente"),
        ({"assignee_id": "abc"}, "Responsable"),
        ({"priority": "urgent"}, "Prioridad"),
        ({"type": "fix", "category": _OMIT, "fix_days": "abc"}, "Días"),
    ],
)
def test_validation_messages_start_with_the_field_label(dev, cid, overrides, label):
    response = create(dev, cid, **overrides)
    assert response.status_code == 422
    assert response.json()["detail"].startswith(f"{label}"), response.json()["detail"]


# --- Medianoche de Bogotá a nivel de la API ----------------------------------------------------


def test_midnight_in_bogota_promotes_a_scheduled_task(fake_clock, login, cid):
    fake_clock.current = datetime(2026, 11, 24, 4, 59, tzinfo=UTC)  # 23:59 del lunes 23
    api = login(DEV_EMAIL)
    task = create_ok(api, cid, start_date="2026-11-24")
    assert task["status"] == "scheduled"
    assert list_tasks(api)[0]["status"] == "scheduled"
    fake_clock.current = datetime(2026, 11, 24, 5, 0, tzinfo=UTC)  # 00:00 del martes 24
    assert list_tasks(api)[0]["status"] == "in_progress"


def test_midnight_in_bogota_makes_a_task_overdue(fake_clock, admin, login, cid):
    create_ok(admin, cid, start_date="2026-11-17")  # termina el jueves 19
    fake_clock.current = datetime(2026, 11, 20, 4, 59, tzinfo=UTC)  # 23:59 del jueves 19
    api = login(ADMIN_EMAIL)
    task = list_tasks(api)[0]
    assert (task["status"], task["is_overdue"]) == ("in_progress", False)
    fake_clock.current = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)  # 00:00 del viernes 20
    assert list_tasks(api)[0]["is_overdue"] is True
