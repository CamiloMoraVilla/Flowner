"""Contrato H9, sección 2: `GET /tasks/closed`.

Escritas desde `h9-contract.md`, sin mirar la implementación. Los datos se insertan directamente
(con `World`) para controlar títulos, clientes, responsables y fechas de cierre. La respuesta
esperada de cada filtro se calcula en la propia prueba con comprensiones de listas.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Client, Task, User
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_h9_contract_support import (
    World,
    assert_no_personal_data,
    bog,
    d,
    record_statements,
)

# (clave, título, cliente, responsable, tipo, resultado, cierre)
ROWS = [
    ("c1", "Factura mensual", "Alfa", "D1", "bot", "delivered", "2026-11-10"),
    ("c2", "100% completo", "Alfa", "D2", "bot", "cancelled", "2026-11-12"),
    ("c3", "reporte_ventas", "Beta", "D1", "bot", "delivered", "2026-11-12"),
    ("c4", "Reporte\\final", "Beta", "D2", "fix", "delivered", "2026-10-01"),
    ("c5", "Bot de FACTURAS", "Gamma", "L", "fix", "cancelled", "2026-11-20"),
    ("c6", "Cliente Ñandú", "Alfa", "L", "bot", "delivered", "2026-09-15"),
    ("c7", "xyz", "Gamma", "D1", "bot", "delivered", "2026-11-12"),
    ("c8", "Con historial", "Alfa", "D1", "bot", "delivered", "2026-11-02"),
    ("c9", "reporteXventas", "Beta", "D2", "bot", "delivered", "2026-08-03"),
    ("c10", "1000 listos", "Beta", "L", "bot", "delivered", "2026-08-04"),
    ("c11", "Cierre de Zeta", "Alfa", "Z", "bot", "delivered", "2026-07-01"),
]


def build_world(engine, password_hash, users, extra_closed: int = 0) -> World:
    world = World(engine, password_hash)
    world.adopt_users(users)
    world.user("A", "Ana")
    world.user("Z", "Zeta", active=False)
    for name in ("Alfa", "Beta", "Gamma", "Delta"):
        world.client(name)
    for key, title, client, who, kind, outcome, closed in ROWS:
        start = d(closed) - timedelta(days=7)
        world.task(
            key,
            title,
            client,
            who,
            "closed",
            start,
            d(closed),
            kind=kind,
            fix_days=4,
            closed_on=closed,
            outcome=outcome,
        )
    # Con historial: una pausa cerrada y dos pruebas (una fallida y una aprobada).
    world.pause("c8", "2026-10-27", "2026-10-29")
    world.run("c8", "2026-10-28", "failed", "2026-10-30", "D1")
    world.run("c8", "2026-10-31", "passed", "2026-11-02", "D1")
    # Abiertas: no deben aparecer ni en la lista ni en los filtros de `facets`.
    world.task("o1", "Abierta de Delta", "Delta", "A", "in_progress", "2026-11-23", "2026-11-27")
    world.task("o2", "Abierta de Alfa", "Alfa", "A", "scheduled", "2026-12-01", "2026-12-03")
    for n in range(extra_closed):
        day = date(2026, 6, 1) + timedelta(days=n)
        world.task(
            f"x{n}",
            f"Extra {n:02d}",
            "Beta",
            "D2",
            "closed",
            day - timedelta(days=3),
            day,
            created=bog(day),
            closed_on=day,
            outcome="delivered",
        )
    world.close()
    return world


@pytest.fixture
def world(engine, password_hash, users):
    return build_world(engine, password_hash, users)


def expected_ids(world: World, **filters) -> list[int]:
    """Referencia ingenua: filtra ROWS con bucles y ordena por cierre desc y id desc."""
    found = []
    for key, title, client, who, kind, outcome, closed in ROWS:
        if "q" in filters and filters["q"].strip().lower() not in title.lower():
            continue
        if "client" in filters and client != filters["client"]:
            continue
        if "dev" in filters and who != filters["dev"]:
            continue
        if "type" in filters and kind != filters["type"]:
            continue
        if "outcome" in filters and outcome != filters["outcome"]:
            continue
        if "from" in filters and closed < filters["from"]:
            continue
        if "to" in filters and closed > filters["to"]:
            continue
        found.append((closed, world.tasks[key]))
    found.sort(reverse=True)
    return [ident for _, ident in found]


def query(world: World, **filters) -> dict:
    params = {}
    if "q" in filters:
        params["q"] = filters["q"]
    if "client" in filters:
        params["client_id"] = world.clients[filters["client"]]
    if "dev" in filters:
        params["developer_id"] = world.users[filters["dev"]]
    for name, param in (("type", "type"), ("outcome", "outcome"), ("from", "closed_from")):
        if name in filters:
            params[param] = filters[name]
    if "to" in filters:
        params["closed_to"] = filters["to"]
    for name in ("limit", "offset"):
        if name in filters:
            params[name] = filters[name]
    return params


def get_closed(api, world: World, **filters):
    return api.get("/tasks/closed", params=query(world, **filters))


def ids_of(body) -> list[int]:
    return [item["id"] for item in body["items"]]


# --- Sesión y ruta -----------------------------------------------------------------------------


def test_it_requires_a_session(anonymous, world):
    assert anonymous.get("/tasks/closed").status_code == 401


def test_any_logged_in_user_can_read_it(admin, dev, world):
    for api in (admin, dev):
        response = api.get("/tasks/closed")
        assert response.status_code == 200, response.text


def test_the_route_is_matched_before_the_task_id_route(admin, world):
    # No existe `GET /tasks/{id}`: si `/closed` quedara después de `/{task_id}` daría 405 o 422.
    response = admin.get("/tasks/closed")
    assert response.status_code == 200, response.text
    assert "items" in response.json()


def test_the_shape_of_the_response_and_the_defaults(admin, world):
    body = admin.get("/tasks/closed").json()
    assert set(body) == {"items", "total", "limit", "offset", "facets"}
    assert (body["total"], body["limit"], body["offset"]) == (len(ROWS), 25, 0)
    assert set(body["facets"]) == {"clients", "assignees"}


def test_the_default_order_is_closing_date_desc_then_id_desc(admin, world):
    body = admin.get("/tasks/closed").json()
    assert ids_of(body) == expected_ids(world)
    # Los tres del 12 de noviembre salen por id descendente.
    ties = [world.tasks[k] for k in ("c7", "c3", "c2")]
    start = ids_of(body).index(ties[0])
    assert ids_of(body)[start : start + 3] == ties


def test_open_tasks_never_appear(admin, world):
    body = admin.get("/tasks/closed").json()
    assert not {world.tasks["o1"], world.tasks["o2"]} & set(ids_of(body))
    assert all(item["status"] == "closed" for item in body["items"])


# --- Filtros -----------------------------------------------------------------------------------

FILTERS = {
    "title-contains": {"q": "factura"},
    "title-upper-case-query": {"q": "FACTURA"},
    "title-exact-case-non-ascii": {"q": "Ñandú"},
    "title-with-spaces-around": {"q": "  reporte  "},
    "title-no-match": {"q": "no-existe-este-titulo"},
    "client": {"client": "Alfa"},
    "other-client": {"client": "Gamma"},
    "developer": {"dev": "D1"},
    "developer-inactive": {"dev": "Z"},
    "developer-without-closed": {"dev": "A"},
    "type-task": {"type": "bot"},
    "type-fix": {"type": "fix"},
    "outcome-delivered": {"outcome": "delivered"},
    "outcome-cancelled": {"outcome": "cancelled"},
    "from": {"from": "2026-11-02"},
    "to": {"to": "2026-10-01"},
    "from-and-to": {"from": "2026-10-01", "to": "2026-11-10"},
    "from-equals-to": {"from": "2026-11-12", "to": "2026-11-12"},
    "from-after-everything": {"from": "2026-12-01"},
    "client-and-outcome": {"client": "Alfa", "outcome": "delivered"},
    "developer-and-type": {"dev": "D2", "type": "bot"},
    "client-developer-dates": {
        "client": "Beta",
        "dev": "D1",
        "from": "2026-11-01",
        "to": "2026-11-30",
    },
    "everything-together": {
        "q": "re",
        "client": "Beta",
        "dev": "D2",
        "type": "fix",
        "outcome": "delivered",
        "from": "2026-09-01",
        "to": "2026-10-31",
    },
    "incompatible": {"client": "Gamma", "dev": "D2"},
}


@pytest.mark.parametrize("filters", list(FILTERS.values()), ids=list(FILTERS))
def test_every_filter_and_their_combinations_match_the_naive_reference(admin, world, filters):
    response = get_closed(admin, world, **filters)
    assert response.status_code == 200, response.text
    body = response.json()
    expected = expected_ids(world, **filters)
    assert ids_of(body) == expected
    assert body["total"] == len(expected)


def test_the_closing_date_filters_include_both_ends(admin, world):
    only_the_12th = get_closed(admin, world, **{"from": "2026-11-12", "to": "2026-11-12"}).json()
    assert {world.tasks[k] for k in ("c2", "c3", "c7")} == set(ids_of(only_the_12th))
    assert (
        get_closed(admin, world, **{"from": "2026-11-13", "to": "2026-11-19"}).json()["total"] == 0
    )


@pytest.mark.parametrize(
    ("q", "keys"),
    [
        ("%", ["c2"]),  # solo «100% completo» lleva un % de verdad
        ("0%", ["c2"]),  # con comodín también saldría «1000 listos»
        ("100%", ["c2"]),
        ("_", ["c3"]),  # solo «reporte_ventas» lleva un guion bajo de verdad
        ("e_v", ["c3"]),  # con comodín también saldría «reporteXventas»
        ("\\", ["c4"]),  # solo «Reporte\final» lleva una barra invertida
        ("e\\f", ["c4"]),
        ("\\%", []),
        ("%%", []),
    ],
    ids=[
        "percent",
        "percent-after-zero",
        "percent-word",
        "underscore",
        "underscore-between",
        "backslash",
        "backslash-between",
        "escape-percent",
        "double-percent",
    ],
)
def test_percent_underscore_and_backslash_are_searched_literally(admin, world, q, keys):
    response = admin.get("/tasks/closed", params={"q": q})
    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(ids_of(body)) == sorted(world.tasks[k] for k in keys)
    assert body["total"] == len(keys)


def test_the_search_ignores_upper_and_lower_case(admin, world):
    for q in ("factura", "FACTURA", "FaCtUrA"):
        body = admin.get("/tasks/closed", params={"q": q}).json()
        assert sorted(ids_of(body)) == sorted(world.tasks[k] for k in ("c1", "c5")), q


def test_the_query_is_trimmed_and_accepts_exactly_one_hundred_characters(admin, world):
    padded = admin.get("/tasks/closed", params={"q": "   Factura   "}).json()
    assert world.tasks["c1"] in ids_of(padded)
    hundred = "a" * 100
    assert admin.get("/tasks/closed", params={"q": hundred}).status_code == 200
    assert admin.get("/tasks/closed", params={"q": f"  {hundred}  "}).status_code == 200
    assert admin.get("/tasks/closed", params={"q": hundred + "a"}).status_code == 422


# --- Validación --------------------------------------------------------------------------------

INVALID = {
    "limit-zero": {"limit": 0},
    "limit-too-big": {"limit": 101},
    "limit-negative": {"limit": -1},
    "limit-text": {"limit": "x"},
    "offset-negative": {"offset": -1},
    "offset-text": {"offset": "x"},
    "from-not-a-date": {"closed_from": "ayer"},
    "from-bad-month": {"closed_from": "2026-13-01"},
    "to-not-a-day": {"closed_to": "2026-02-30"},
    "to-with-time": {"closed_to": "2026-11-12T10:00:00"},
    "from-after-to": {"closed_from": "2026-11-13", "closed_to": "2026-11-12"},
    "type-unknown": {"type": "epic"},
    "outcome-unknown": {"outcome": "done"},
    "outcome-status-word": {"outcome": "closed"},
    "client-text": {"client_id": "x"},
    "developer-text": {"developer_id": "x"},
    "query-too-long": {"q": "a" * 101},
    "query-nul": {"q": "a\x00b"},
    "query-only-nul": {"q": "\x00"},
}


@pytest.mark.parametrize("params", list(INVALID.values()), ids=list(INVALID))
def test_invalid_parameters_are_422_in_spanish(admin, world, params):
    response = admin.get("/tasks/closed", params=params)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail
    assert "Input should" not in detail and "value is not" not in detail, detail


def test_the_limit_bounds_are_accepted(admin, world):
    assert admin.get("/tasks/closed", params={"limit": 1}).status_code == 200
    assert admin.get("/tasks/closed", params={"limit": 100}).status_code == 200
    assert admin.get("/tasks/closed", params={"offset": 0}).status_code == 200


def test_unknown_client_or_developer_ids_are_not_an_error(admin, world):
    for params in ({"client_id": 999999}, {"developer_id": 999999}):
        body = admin.get("/tasks/closed", params=params).json()
        assert (body["items"], body["total"]) == ([], 0)


# --- Paginación --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limit", "offset"),
    [(3, 0), (3, 3), (3, 9), (3, 10), (3, 11), (3, 50), (1, 0), (1, 10), (11, 0), (100, 0), (4, 2)],
)
def test_pagination_slices_the_same_ordered_list_and_keeps_the_total(admin, world, limit, offset):
    everything = expected_ids(world)
    body = admin.get("/tasks/closed", params={"limit": limit, "offset": offset}).json()
    assert ids_of(body) == everything[offset : offset + limit]
    assert (body["total"], body["limit"], body["offset"]) == (len(ROWS), limit, offset)


def test_the_total_is_the_filtered_one_not_the_page(admin, world):
    body = get_closed(admin, world, client="Alfa", limit=2).json()
    assert len(body["items"]) == 2
    assert body["total"] == len(expected_ids(world, client="Alfa"))
    second = get_closed(admin, world, client="Alfa", limit=2, offset=2).json()
    assert body["total"] == second["total"]
    assert set(ids_of(body)).isdisjoint(ids_of(second))


def test_the_default_page_is_25_and_the_second_page_holds_the_rest(
    admin, engine, password_hash, users
):
    world = build_world(engine, password_hash, users, extra_closed=30)
    first = admin.get("/tasks/closed").json()
    assert (len(first["items"]), first["total"], first["limit"]) == (25, 41, 25)
    second = admin.get("/tasks/closed", params={"offset": 25}).json()
    assert len(second["items"]) == 16
    assert set(ids_of(first)).isdisjoint(ids_of(second))
    ordered = ids_of(first) + ids_of(second)
    closing = {i["id"]: i["closed_on"] for p in (first, second) for i in p["items"]}
    assert [closing[i] for i in ordered] == sorted((closing[i] for i in ordered), reverse=True)
    assert len(set(ordered)) == 41
    assert world.tasks["x0"] in ordered


# --- Contenido de cada tarea -------------------------------------------------------------------


def test_each_item_is_the_task_view_with_pauses_and_tests(admin, world):
    body = admin.get("/tasks/closed").json()
    listed = {t["id"]: t for t in admin.get("/tasks", params={"status": "closed"}).json()}
    for item in body["items"]:
        assert item == listed[item["id"]]
        assert item["closed_on"] is not None and item["closed_outcome"] in (
            "delivered",
            "cancelled",
        )
        assert set(item["client"]) == {"id", "name"} and set(item["assignee"]) == {"id", "name"}
    with_history = next(i for i in body["items"] if i["id"] == world.tasks["c8"])
    assert [(p["paused_on"], p["resumed_on"]) for p in with_history["pauses"]] == [
        ("2026-10-27", "2026-10-29")
    ]
    assert [t["result"] for t in with_history["tests"]] == ["failed", "passed"]
    plain = next(i for i in body["items"] if i["id"] == world.tasks["c1"])
    assert (plain["pauses"], plain["tests"]) == ([], [])
    outcome = {i["id"]: (i["closed_on"], i["closed_outcome"]) for i in body["items"]}
    for key, _title, _client, _who, _kind, result, closed in ROWS:
        assert outcome[world.tasks[key]] == (closed, result)


def test_nothing_in_the_response_looks_like_an_email(admin, world):
    assert_no_personal_data(admin.get("/tasks/closed").json())


# --- Facetas -----------------------------------------------------------------------------------

EXPECTED_FACETS = {
    "clients": ["Alfa", "Beta", "Gamma"],
    "assignees": ["Desarrollador 1", "Desarrollador 2", "Líder", "Zeta"],
}


def facet_names(body):
    return {
        name: [row["name"] for row in body["facets"][name]] for name in ("clients", "assignees")
    }


def test_facets_list_the_distinct_clients_and_assignees_of_all_closed_tasks(admin, world):
    body = admin.get("/tasks/closed").json()
    assert facet_names(body) == EXPECTED_FACETS  # sin Delta (solo abiertas) ni Ana (solo abiertas)
    for rows in body["facets"].values():
        assert all(set(row) == {"id", "name"} for row in rows)
        assert len({row["id"] for row in rows}) == len(rows)
    ids = {row["name"]: row["id"] for row in body["facets"]["clients"]}
    assert ids == {name: world.clients[name] for name in ("Alfa", "Beta", "Gamma")}
    people = {row["name"]: row["id"] for row in body["facets"]["assignees"]}
    assert people["Zeta"] == world.users["Z"]  # también quien ya no está activo


@pytest.mark.parametrize(
    "filters",
    [
        {"q": "factura"},
        {"client": "Gamma"},
        {"outcome": "cancelled"},
        {"from": "2026-12-01"},
        {"dev": "D1", "type": "bot"},
    ],
    ids=["q", "client", "outcome", "empty", "combined"],
)
def test_facets_do_not_depend_on_the_filters(admin, world, filters):
    body = get_closed(admin, world, **filters).json()
    assert facet_names(body) == EXPECTED_FACETS


def test_facets_ignore_the_page(admin, world):
    body = admin.get("/tasks/closed", params={"limit": 1, "offset": 5}).json()
    assert facet_names(body) == EXPECTED_FACETS


def test_a_task_that_is_reopened_stops_counting_for_facets(admin, world, engine):
    with Session(engine) as db:
        task = db.get(Task, world.tasks["c11"])  # la única de Zeta
        task.status, task.closed_on, task.closed_outcome = "in_progress", None, None
        db.commit()
    body = admin.get("/tasks/closed").json()
    assert facet_names(body)["assignees"] == ["Desarrollador 1", "Desarrollador 2", "Líder"]
    assert world.tasks["c11"] not in ids_of(body)


def test_with_no_closed_tasks_everything_is_empty(admin):
    response = admin.get("/tasks/closed")
    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 25,
        "offset": 0,
        "facets": {"clients": [], "assignees": []},
    }


# --- Consultas ---------------------------------------------------------------------------------


def run_closed(admin, **params):
    response = admin.get("/tasks/closed", params=params)
    assert response.status_code == 200, response.text


def test_the_number_of_queries_is_constant_and_small(admin, engine, password_hash, users):
    baseline = record_statements(engine, lambda: admin.get("/auth/me"))
    build_world(engine, password_hash, users)
    few = record_statements(engine, lambda: run_closed(admin, limit=100))
    extra = build_world_more(engine, password_hash)
    many = record_statements(engine, lambda: run_closed(admin, limit=100))
    assert extra > 0
    assert len(many.selects) == len(few.selects), (few.selects, many.selects)
    # Auth aparte: tareas (con cliente y responsable) + pausas + pruebas + facetas + total.
    assert len(few.selects) <= len(baseline.selects) + 5, few.selects
    assert len(few.writes) <= len(baseline.writes), few.writes


def build_world_more(engine, password_hash) -> int:
    """Agrega 40 cerradas con pausas y pruebas a una base que ya tiene el escenario."""
    with Session(engine) as db:
        users = {u.name: u.id for u in db.scalars(select(User))}
        client = db.scalars(select(Client).where(Client.name == "Alfa")).one().id
    world = World(engine, password_hash)
    world.users.update({"D1": users["Desarrollador 1"]})
    world.clients["Alfa"] = client
    for n in range(40):
        day = date(2026, 3, 1) + timedelta(days=n)
        key = f"m{n}"
        world.task(
            key,
            f"Masiva {n}",
            "Alfa",
            "D1",
            "closed",
            day - timedelta(days=4),
            day,
            closed_on=day,
            outcome="delivered",
        )
        world.pause(key, day - timedelta(days=3), day - timedelta(days=2))
        world.run(key, day - timedelta(days=1), "passed", day, "D1")
    world.close()
    return 40


def test_the_closed_list_is_visible_to_a_plain_developer_too(login, world):
    api = login(DEV_EMAIL)
    body = api.get("/tasks/closed").json()
    assert body["total"] == len(ROWS)
    other = login(ADMIN_EMAIL).get("/tasks/closed").json()
    assert ids_of(body) == ids_of(other)
