"""Tipos de tarea Bot, Migración y Fix (H10): forma, días, edición, prueba fallida y dashboard.

Calendario (Colombia, 2026): el reloj fijo cae el lunes festivo 2026-11-16. Noviembre 2026: mar 17,
mié 18, jue 19, vie 20, (sáb 21, dom 22), lun 23, mar 24, mié 25, jue 26, vie 27. Un Bot y una
Migración de la misma categoría duran lo mismo (1 = 3, 2 = 6, 3 = 9 y 4 = 12 días hábiles).
"""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Task
from tests.conftest import DEV_EMAIL
from tests.test_h9_backend_support import add_client, add_task, add_user
from tests.test_h9_backend_support import set_today as set_support_today
from tests.test_tasks_api import (
    _OMIT,
    MSG_FIX_SHAPE,
    MSG_TASK_SHAPE,
    create,
    create_ok,
    preview_body,
)
from tests.test_tasks_pauses_api import at
from tests.test_testing_api import fail_ok, runs_of, send_ok

MSG_BOT_OR_MIGRATION = (
    "Un Bot o una Migración necesita una categoría de 1 a 4 y no lleva días de Fix."
)
CATEGORY_DAYS = {1: 3, 2: 6, 3: 9, 4: 12}
CATEGORY_TYPES = ("bot", "migration")


@pytest.fixture
def cid(admin):
    response = admin.post("/clients", json={"name": "Cliente 1"})
    assert response.status_code == 201
    return response.json()["id"]


def test_the_shape_message_names_bots_and_migrations():
    assert MSG_TASK_SHAPE == MSG_BOT_OR_MIGRATION


# --- Forma por tipo ----------------------------------------------------------------------------


@pytest.mark.parametrize("kind", CATEGORY_TYPES)
@pytest.mark.parametrize("category", [1, 2, 3, 4])
def test_bots_and_migrations_are_planned_by_category(dev, cid, kind, category):
    task = create_ok(dev, cid, type=kind, category=category, start_date="2026-11-17")
    assert task["type"] == kind
    assert (task["category"], task["fix_days"]) == (category, None)
    assert task["development_days"] == CATEGORY_DAYS[category]


@pytest.mark.parametrize("category", [1, 2, 3, 4])
def test_a_migration_lasts_the_same_as_a_bot_of_the_same_category(dev, cid, category):
    bot = create_ok(dev, cid, type="bot", category=category, start_date="2026-11-17")
    migration = create_ok(dev, cid, type="migration", category=category, start_date="2026-11-17")
    assert migration["development_days"] == bot["development_days"]
    assert migration["end_date"] == bot["end_date"]


def test_the_three_types_are_created_and_listed(dev, cid):
    create_ok(dev, cid, type="bot", category=1, title="B")
    create_ok(dev, cid, type="migration", category=1, title="M", start_date="2026-12-01")
    create_ok(dev, cid, type="fix", category=_OMIT, fix_days=2, title="F", start_date="2026-12-10")
    listed = {t["title"]: t["type"] for t in dev.get("/tasks").json()}
    assert listed == {"B": "bot", "M": "migration", "F": "fix"}


SHAPE_CASES = {
    "bot-without-category": ({"type": "bot", "category": _OMIT}, MSG_BOT_OR_MIGRATION),
    "bot-with-null-category": ({"type": "bot", "category": None}, MSG_BOT_OR_MIGRATION),
    "bot-with-fix-days": ({"type": "bot", "fix_days": 3}, MSG_BOT_OR_MIGRATION),
    "migration-without-category": ({"type": "migration", "category": _OMIT}, MSG_BOT_OR_MIGRATION),
    "migration-with-null-category": ({"type": "migration", "category": None}, MSG_BOT_OR_MIGRATION),
    "migration-with-fix-days": ({"type": "migration", "fix_days": 3}, MSG_BOT_OR_MIGRATION),
    "migration-with-both": (
        {"type": "migration", "category": 2, "fix_days": 3},
        MSG_BOT_OR_MIGRATION,
    ),
    "fix-without-days": ({"type": "fix", "category": _OMIT}, MSG_FIX_SHAPE),
    "fix-with-category": ({"type": "fix", "category": 2, "fix_days": 3}, MSG_FIX_SHAPE),
    "fix-with-only-category": ({"type": "fix", "category": 1}, MSG_FIX_SHAPE),
}


@pytest.mark.parametrize(
    ("overrides", "message"), list(SHAPE_CASES.values()), ids=list(SHAPE_CASES)
)
def test_creating_with_a_wrong_shape_is_422_with_the_spanish_message(dev, cid, overrides, message):
    response = create(dev, cid, **overrides)
    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert dev.get("/tasks").json() == []


@pytest.mark.parametrize(
    ("overrides", "message"), list(SHAPE_CASES.values()), ids=list(SHAPE_CASES)
)
def test_preview_end_validates_the_shape_of_each_type(dev, overrides, message):
    response = dev.post("/tasks/preview-end", json=preview_body(**overrides))
    assert response.status_code == 422
    assert message in response.json()["detail"]


@pytest.mark.parametrize("kind", ["task", "Bot", "BOT", "migracion", "migración", "", None])
def test_other_type_values_are_rejected(dev, cid, kind):
    """`task` ya no existe: el antiguo nombre del Bot se rechaza."""
    assert create(dev, cid, type=kind).status_code == 422
    assert dev.post("/tasks/preview-end", json=preview_body(type=kind)).status_code == 422
    assert dev.get("/tasks").json() == []


@pytest.mark.parametrize("kind", CATEGORY_TYPES)
def test_preview_end_gives_the_days_of_the_category(dev, kind):
    response = dev.post(
        "/tasks/preview-end", json=preview_body(type=kind, category=3, start_date="2026-11-17")
    )
    assert response.status_code == 200, response.text
    assert response.json()["development_days"] == 9


# --- Edición -----------------------------------------------------------------------------------


def test_changing_the_category_of_a_migration_recalculates_its_end(dev, cid):
    task = create_ok(dev, cid, type="migration", category=1, start_date="2026-11-17")
    assert (task["development_days"], task["end_date"]) == (3, "2026-11-19")
    response = dev.patch(f"/tasks/{task['id']}", json={"category": 2})
    assert response.status_code == 200, response.text
    edited = response.json()
    assert (edited["type"], edited["category"]) == ("migration", 2)
    assert (edited["development_days"], edited["end_date"]) == (6, "2026-11-24")


@pytest.mark.parametrize("kind", CATEGORY_TYPES)
def test_editing_a_bot_or_a_migration_rejects_fix_days(dev, cid, kind):
    task = create_ok(dev, cid, type=kind, category=1)
    response = dev.patch(f"/tasks/{task['id']}", json={"fix_days": 2})
    assert response.status_code == 422
    assert MSG_BOT_OR_MIGRATION in response.json()["detail"]


def test_editing_a_fix_rejects_a_category(dev, cid):
    task = create_ok(dev, cid, type="fix", category=_OMIT, fix_days=2)
    response = dev.patch(f"/tasks/{task['id']}", json={"category": 2})
    assert response.status_code == 422
    assert MSG_FIX_SHAPE in response.json()["detail"]


@pytest.mark.parametrize(
    ("current", "other"),
    [("bot", "migration"), ("migration", "bot"), ("bot", "fix"), ("migration", "fix")],
)
def test_the_type_of_a_task_is_not_changed_when_planning_it(dev, cid, current, other):
    """Al editar con `preview-end` de una tarea existente el tipo debe coincidir con el suyo."""
    task = create_ok(dev, cid, type=current, category=1)
    body = preview_body(type=other, task_id=task["id"], category=_OMIT if other == "fix" else 1)
    if other == "fix":
        body["fix_days"] = 2
    response = dev.post("/tasks/preview-end", json=body)
    assert response.status_code == 422


# --- Prueba fallida de una Migración -----------------------------------------------------------


def test_a_failed_test_of_a_migration_returns_it_as_a_fix_with_its_previous_cycle(
    fake_clock, login, cid, engine
):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, type="migration", category=2, start_date="2026-11-09")
    send_ok(api, task["id"], "2026-11-13")

    api = at(fake_clock, login, "2026-11-17")
    failed = fail_ok(api, task["id"], 3)
    assert failed["type"] == "fix"
    assert (failed["category"], failed["fix_days"], failed["development_days"]) == (None, 3, 3)

    (run,) = runs_of(engine, task["id"])
    assert run["result"] == "failed" and run["correction_days"] == 3
    cycle = run["previous_cycle"]
    assert cycle["type"] == "migration"
    assert (cycle["category"], cycle["fix_days"]) == (2, None)


def test_a_failed_test_of_a_bot_keeps_bot_in_its_previous_cycle(fake_clock, login, cid, engine):
    api = at(fake_clock, login, "2026-11-13")
    task = create_ok(api, cid, type="bot", category=1, start_date="2026-11-09")
    send_ok(api, task["id"], "2026-11-12")
    api = at(fake_clock, login, "2026-11-17")
    fail_ok(api, task["id"], 2)
    assert runs_of(engine, task["id"])[0]["previous_cycle"]["type"] == "bot"


# --- Cerradas ----------------------------------------------------------------------------------


def test_the_closed_list_filters_by_each_of_the_three_types(engine, users, login, fake_clock):
    set_support_today(fake_clock, date(2026, 11, 24))
    client = add_client(engine, "Alfa")
    dev_id = add_user(engine, "Otro", "otro@empresa.co")
    ids = {}
    for kind in ("bot", "migration", "fix"):
        ids[kind] = add_task(
            engine,
            title=f"cerrada-{kind}",
            client_id=client,
            assignee_id=dev_id,
            start=date(2026, 11, 9),
            end=date(2026, 11, 11),
            status="closed",
            kind=kind,
            days=2,
            closed_on=date(2026, 11, 12),
            outcome="delivered",
        )
    api = login(DEV_EMAIL)
    for kind in ("bot", "migration", "fix"):
        response = api.get("/tasks/closed", params={"type": kind})
        assert response.status_code == 200, response.text
        assert [row["title"] for row in response.json()["items"]] == [f"cerrada-{kind}"]
    assert api.get("/tasks/closed", params={"type": "task"}).status_code == 422
    with Session(engine) as db:
        assert {t.type for t in db.scalars(select(Task))} == {"bot", "migration", "fix"}


# --- Dashboard: tareas abiertas por tipo -------------------------------------------------------


def _by_type(api, **params):
    response = api.get("/dashboard", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_by_type_counts_open_tasks_only_and_matches_the_open_totals(
    engine, users, login, fake_clock
):
    today = date(2026, 11, 24)
    set_support_today(fake_clock, today)
    client = add_client(engine, "Alfa")
    ana = users["dev1@empresa.co"]
    bruno = users["dev2@empresa.co"]
    D = date

    def task(title, who, kind, status, start, end, **extra):
        return add_task(
            engine,
            title=title,
            client_id=client,
            assignee_id=who,
            start=start,
            end=end,
            status=status,
            kind=kind,
            **extra,
        )

    # Abiertas de Ana: Bot en desarrollo, Migración programada de verdad, Fix pausado.
    task("a-bot", ana, "bot", "in_progress", D(2026, 11, 23), D(2026, 11, 25))
    task("a-mig", ana, "migration", "scheduled", D(2026, 12, 1), D(2026, 12, 3))
    task("a-fix", ana, "fix", "paused", D(2026, 11, 20), None)
    # Abiertas de Bruno: Migración en pruebas, Migración programada que ya empezó (cuenta en
    # desarrollo) y Bot en pruebas.
    task("b-mig-test", bruno, "migration", "testing", D(2026, 11, 9), D(2026, 11, 11))
    task("b-mig-started", bruno, "migration", "scheduled", D(2026, 11, 24), D(2026, 11, 26))
    task("b-bot-test", bruno, "bot", "testing", D(2026, 11, 9), D(2026, 11, 11))
    # No cuentan: entregadas y canceladas de cualquier tipo.
    for kind in ("bot", "migration", "fix"):
        task(
            f"entregada-{kind}", ana, kind, "closed", D(2026, 11, 2), D(2026, 11, 4),
            closed_on=D(2026, 11, 5), outcome="delivered",
        )  # fmt: skip
        task(
            f"cancelada-{kind}", bruno, kind, "closed", D(2026, 11, 2), D(2026, 11, 4),
            closed_on=D(2026, 11, 5), outcome="cancelled",
        )  # fmt: skip

    api = login(DEV_EMAIL)
    body = _by_type(api)
    assert body["by_type"] == {"bot": 2, "migration": 3, "fix": 1}
    totals = body["totals"]
    assert "fix" not in totals
    assert sum(body["by_type"].values()) == (
        totals["scheduled"] + totals["in_progress"] + totals["paused"] + totals["testing"]
    )
    assert (totals["scheduled"], totals["in_progress"], totals["paused"], totals["testing"]) == (
        1,
        2,
        1,
        2,
    )

    # Con el filtro por responsable, mismas reglas sobre sus tareas.
    ana_body = _by_type(api, developer_id=ana)
    assert ana_body["by_type"] == {"bot": 1, "migration": 1, "fix": 1}
    bruno_body = _by_type(api, developer_id=bruno)
    assert bruno_body["by_type"] == {"bot": 1, "migration": 2, "fix": 0}
    nobody = _by_type(api, developer_id=987654)
    assert nobody["by_type"] == {"bot": 0, "migration": 0, "fix": 0}

    # El periodo no cambia las abiertas por tipo.
    assert _by_type(api, range="30d")["by_type"] == body["by_type"]
    assert _by_type(api, range="all")["by_type"] == body["by_type"]


def test_by_type_is_all_zeros_without_tasks(login, fake_clock, users):
    set_support_today(fake_clock, date(2026, 11, 24))
    api = login(DEV_EMAIL)
    assert _by_type(api)["by_type"] == {"bot": 0, "migration": 0, "fix": 0}
