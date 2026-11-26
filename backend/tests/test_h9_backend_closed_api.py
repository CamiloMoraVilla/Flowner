"""`GET /tasks/closed` (H9): historial de tareas cerradas con filtros, páginas y facetas.

Se apoya en el escenario de `test_h9_backend_support.build_world`. Cerradas del escenario, por
`closed_on` descendente (y `id` descendente en empates):
C01 20-nov, X02 18-nov, C12 18-nov (Fix), X01 12-nov, C02 10-nov, C11 5-nov, X03 30-oct, C03 26-oct,
C04 25-oct, C05 1-sep, C06 27-ago, C07 26-ago, C08 15-mar-2026, C09 20-dic-2025, C10 10-may-2023.
"""

from datetime import date

import pytest
from sqlalchemy.orm import Session

from app.models import Pause
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_h9_backend_support import (
    TODAY,
    QueryCounter,
    add_client,
    add_task,
    add_user,
    build_world,
    local,
    set_today,
)

ORDER = [
    "C01", "X02", "C12", "X01", "C02", "C11", "X03", "C03", "C04", "C05", "C06", "C07", "C08",
    "C09", "C10",
]  # fmt: skip
# En el empate del 18-nov va primero el id mayor: X02 se insertó después de C12.


@pytest.fixture
def world(engine, users, fake_clock):
    set_today(fake_clock, TODAY)
    return build_world(engine, users)


@pytest.fixture
def api(login, world):
    return login(DEV_EMAIL)


def closed(api, **params):
    response = api.get("/tasks/closed", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def titles(page):
    return [item["title"] for item in page["items"]]


# --- Forma, orden y paginación -----------------------------------------------------------------


def test_lists_every_closed_task_most_recent_first_with_the_default_page(api, world):
    page = closed(api)
    assert page["total"] == 15 and page["limit"] == 25 and page["offset"] == 0
    assert titles(page) == ORDER
    assert all(item["status"] == "closed" for item in page["items"])


def test_the_tie_on_the_same_day_puts_the_larger_id_first(api, world):
    first_two = titles(closed(api, closed_from="2026-11-18", closed_to="2026-11-18"))
    assert first_two == ["X02", "C12"]
    assert world["X02"] > world["C12"]


def test_each_item_is_a_full_task_view_with_closing_fields_pauses_and_tests(api, world, engine):
    with Session(engine) as db:
        db.add(
            Pause(task_id=world["C01"], paused_on=date(2026, 11, 10), resumed_on=date(2026, 11, 11))
        )
        db.commit()
    item = closed(api, q="C01")["items"][0]
    assert item["id"] == world["C01"]
    assert (item["closed_on"], item["closed_outcome"]) == ("2026-11-20", "delivered")
    assert item["client"] == {"id": world["allianz"], "name": "Allianz"}
    assert item["assignee"] == {"id": world["d1"], "name": "Desarrollador 1"}
    assert [(p["paused_on"], p["resumed_on"]) for p in item["pauses"]] == [
        ("2026-11-10", "2026-11-11")
    ]
    assert item["paused_business_days"] == 1
    assert [(t["result"], t["resolved_on"]) for t in item["tests"]] == [
        ("failed", "2026-11-09"),
        ("passed", "2026-11-20"),
    ]
    for key in ("development_days", "is_overdue", "created_at", "priority", "type"):
        assert key in item
    cancelled = closed(api, outcome="cancelled")["items"]
    assert {i["closed_outcome"] for i in cancelled} == {"cancelled"}


def test_pagination_keeps_the_total_and_walks_the_whole_list(api):
    seen = []
    for offset in range(0, 15, 4):
        page = closed(api, limit=4, offset=offset)
        assert page["total"] == 15 and page["limit"] == 4 and page["offset"] == offset
        assert len(page["items"]) == min(4, 15 - offset)
        seen += titles(page)
    assert seen == ORDER


def test_an_offset_past_the_end_is_an_empty_page_with_the_same_total(api):
    page = closed(api, offset=100)
    assert page["items"] == [] and page["total"] == 15 and page["offset"] == 100
    assert len(page["facets"]["clients"]) == 3  # las facetas no dependen de la página


def test_the_total_is_the_filtered_one_and_ignores_the_page(api):
    page = closed(api, outcome="cancelled", limit=1)
    assert page["total"] == 3 and len(page["items"]) == 1


# --- Filtros -----------------------------------------------------------------------------------


def test_filter_by_client(api, world):
    assert set(titles(closed(api, client_id=world["davivienda"]))) == {"X02", "X03"}
    assert closed(api, client_id=world["cafam"])["total"] == 0
    assert closed(api, client_id=987654)["items"] == []


def test_filter_by_developer(api, world):
    assert set(titles(closed(api, developer_id=world["lead"]))) == {"C04", "C08", "C12"}
    assert set(titles(closed(api, developer_id=world["ex"]))) == {"C11", "X03"}
    assert closed(api, developer_id=987654)["total"] == 0


@pytest.mark.parametrize(("kind", "expected"), [("fix", {"C12"}), ("bot", None)])
def test_filter_by_type(api, kind, expected):
    found = set(titles(closed(api, type=kind)))
    assert found == (expected if expected is not None else set(ORDER) - {"C12"})


@pytest.mark.parametrize(("outcome", "count"), [("delivered", 12), ("cancelled", 3)])
def test_filter_by_outcome(api, outcome, count):
    page = closed(api, outcome=outcome)
    assert page["total"] == count
    assert {i["closed_outcome"] for i in page["items"]} == {outcome}


def test_the_date_range_is_inclusive_on_both_ends(api):
    assert titles(closed(api, closed_from="2026-11-18", closed_to="2026-11-20")) == [
        "C01",
        "X02",
        "C12",
    ]
    assert titles(closed(api, closed_from="2026-11-20")) == ["C01"]
    assert titles(closed(api, closed_to="2023-05-10")) == ["C10"]
    assert closed(api, closed_from="2026-11-21")["total"] == 0
    assert titles(closed(api, closed_from="2026-10-25", closed_to="2026-10-26")) == ["C03", "C04"]
    one_day = closed(api, closed_from="2026-11-05", closed_to="2026-11-05")
    assert titles(one_day) == ["C11"]


def test_the_title_search_is_case_insensitive_and_matches_anywhere(engine, api, world):
    add_task(
        engine, title="Bot de Facturación", client_id=world["allianz"], assignee_id=world["d1"],
        start=date(2026, 11, 2), end=date(2026, 11, 4), status="closed",
        closed_on=date(2026, 11, 4), outcome="delivered",
    )  # fmt: skip
    for text in ("factura", "FACTURA", "ación", "Bot de Fac", "  factura  "):
        assert titles(closed(api, q=text)) == ["Bot de Facturación"], text
    assert closed(api, q="inexistente")["total"] == 0


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("100%", {"Meta 100% lograda"}),
        ("%", {"Meta 100% lograda"}),
        ("_", {"Bot_uno", "Bot_dos"}),
        ("t_u", {"Bot_uno"}),
        ("\\", {"Ruta C:\\datos"}),
        ("%%", set()),
    ],
)
def test_percent_underscore_and_backslash_are_literal_in_the_search(
    engine, api, world, search, expected
):
    for title in (
        "Meta 100% lograda",
        "Bot_uno",
        "Bot_dos",
        "Botxuno",
        "Ruta C:\\datos",
        "Sin signos",
    ):
        add_task(
            engine, title=title, client_id=world["allianz"], assignee_id=world["d1"],
            start=date(2026, 11, 2), end=date(2026, 11, 4), status="closed",
            closed_on=date(2026, 11, 4), outcome="delivered",
        )  # fmt: skip
    assert set(titles(closed(api, q=search))) == expected


def test_a_blank_search_is_no_filter_and_a_long_one_is_422(api):
    assert closed(api, q="   ")["total"] == 15
    assert closed(api, q="")["total"] == 15
    assert closed(api, q="x" * 100)["total"] == 0
    assert closed(api, q=("x" * 100).join(("  ", "  ")))["total"] == 0  # los extremos se recortan
    assert api.get("/tasks/closed", params={"q": "x" * 101}).status_code == 422


def test_filters_combine_with_and(api, world):
    page = closed(
        api,
        client_id=world["allianz"],
        outcome="delivered",
        closed_from="2026-10-01",
        developer_id=world["d1"],
        type="bot",
    )
    assert titles(page) == ["C01", "C03"]
    assert page["total"] == 2
    assert closed(api, client_id=world["davivienda"], outcome="delivered")["total"] == 0
    assert closed(api, type="fix", outcome="cancelled")["total"] == 0


# --- Validación --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"closed_from": "2026-11-20", "closed_to": "2026-11-19"},
        {"closed_from": "mañana"},
        {"closed_from": "2026-13-01"},
        {"closed_to": "20-11-2026"},
        {"closed_to": "2026-11-20T10:00:00"},
        {"closed_from": "1999-01-01"},
        {"type": "task"},  # el antiguo nombre del Bot ya no existe
        {"type": "Bot"},
        {"type": "Migration"},
        {"type": "Fix"},
        {"outcome": "done"},
        {"outcome": ""},
        {"limit": 0},
        {"limit": 101},
        {"limit": "x"},
        {"offset": -1},
        {"client_id": 0},
        {"client_id": "a"},
        {"developer_id": -1},
        {"developer_id": 2**40},
    ],
)
def test_invalid_filters_are_422(api, params):
    response = api.get("/tasks/closed", params=params)
    assert response.status_code == 422, params
    assert isinstance(response.json()["detail"], str)


def test_an_inverted_range_has_its_own_message_and_equal_dates_are_fine(api):
    response = api.get(
        "/tasks/closed", params={"closed_from": "2026-11-20", "closed_to": "2026-11-19"}
    )
    assert (
        response.json()["detail"] == "La fecha «desde» no puede ser posterior a la fecha «hasta»."
    )
    assert (
        api.get(
            "/tasks/closed", params={"closed_from": "2026-11-20", "closed_to": "2026-11-20"}
        ).status_code
        == 200
    )


@pytest.mark.parametrize("name", ["q", "type", "outcome", "closed_from"])
def test_nul_in_any_parameter_is_422(api, name):
    assert api.get(f"/tasks/closed?{name}=%00").status_code == 422
    assert api.get(f"/tasks/closed?{name}=a%00b").status_code == 422


def test_requires_a_session_and_any_role_can_read(anonymous, login, world):
    assert anonymous.get("/tasks/closed").status_code == 401
    assert login(DEV_EMAIL).get("/tasks/closed").status_code == 200
    assert login(ADMIN_EMAIL).get("/tasks/closed").status_code == 200


def test_the_closed_route_is_not_swallowed_by_the_task_id_routes(api):
    """`/tasks/closed` es la lista, no la tarea «closed» (que daría 422 por el id)."""
    assert api.get("/tasks/closed").status_code == 200
    # Con otro método esa ruta no existe: no se interpreta como un id.
    assert api.patch("/tasks/closed", json={"title": "x"}).status_code == 422


# --- Facetas -----------------------------------------------------------------------------------


def test_facets_cover_all_closed_tasks_sorted_by_name_without_emails(api, world):
    facets = closed(api)["facets"]
    assert facets["clients"] == [
        {"id": world["allianz"], "name": "Allianz"},
        {"id": world["bolivar"], "name": "Bolívar"},
        {"id": world["davivienda"], "name": "Davivienda"},
    ]
    assert facets["assignees"] == [
        {"id": world["ex"], "name": "Álvaro Antiguo"},
        {"id": world["d1"], "name": "Desarrollador 1"},
        {"id": world["d2"], "name": "Desarrollador 2"},
        {"id": world["lead"], "name": "Líder"},
    ]
    text = str(closed(api))
    assert "@" not in text and "email" not in text


def test_facets_do_not_change_with_the_filters(api, world):
    unfiltered = closed(api)["facets"]
    assert closed(api, outcome="cancelled", client_id=world["davivienda"])["facets"] == unfiltered
    assert closed(api, q="no existe")["facets"] == unfiltered


def test_open_tasks_and_unused_clients_are_not_in_the_facets(engine, login, users, fake_clock):
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    client = add_client(engine, "Solo abiertas")
    add_user(engine, "Sin cerradas", "sc@empresa.co")
    add_task(
        engine, title="Abierta", client_id=client, assignee_id=users[DEV_EMAIL],
        start=date(2026, 11, 23), end=date(2026, 11, 25),
    )  # fmt: skip
    page = closed(api)
    assert page == {
        "items": [],
        "total": 0,
        "limit": 25,
        "offset": 0,
        "facets": {"clients": [], "assignees": []},
    }


def test_it_does_not_promote_scheduled_tasks(api, engine, world):
    from sqlalchemy import select

    from app.models import Task

    closed(api)
    with Session(engine) as db:
        assert db.get(Task, world["T03"]).status == "scheduled"
        assert db.scalar(select(Task.status).where(Task.id == world["T09"])) == "scheduled"


# --- Consultas ---------------------------------------------------------------------------------


def test_the_number_of_queries_does_not_grow_with_the_page(api, engine, world, users):
    with QueryCounter(engine) as small:
        closed(api, limit=2)
    client = add_client(engine, "Masiva")
    for index in range(40):
        task_id = add_task(
            engine, title=f"M{index}", client_id=client, assignee_id=users[DEV_EMAIL],
            start=date(2026, 11, 2), end=date(2026, 11, 4), status="closed",
            closed_on=date(2026, 11, 4), outcome="delivered", created=local(date(2026, 11, 2)),
        )  # fmt: skip
        with Session(engine) as db:
            db.add(
                Pause(task_id=task_id, paused_on=date(2026, 11, 3), resumed_on=date(2026, 11, 4))
            )
            db.commit()
    with QueryCounter(engine) as large:
        page = closed(api, limit=40)
    assert len(page["items"]) == 40
    assert small.count == large.count
    # Sesión + tareas + pausas + pruebas + total + facetas: cinco de la lista.
    assert large.count <= small.count <= 9
