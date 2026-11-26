"""Contrato H9, sección 3: `GET /dashboard`.

Escritas desde `h9-contract.md`, sin mirar la implementación. Tres capas:

1. **Escenario a mano** (`build_hand_world`, hoy = martes 2026-11-24): 15 tareas con cifras
   calculadas a mano para los cuatro rangos. `test_the_reference_agrees_with_the_hand_numbers`
   comprueba, sin API, que la referencia ingenua y las cifras a mano coinciden entre sí.
2. **Escenarios al azar con semilla** (~70 tareas, distintos «hoy»: día hábil, domingo, lunes
   después de un festivo, fin de año): la respuesta se compara con `reference_dashboard`, que
   recalcula todo desde las tablas con bucles de Python, en los cuatro rangos y con cada filtro
   `developer_id`.
3. **Casos sueltos**: validación, sesión, sin correos, sin escrituras, nada de promover tareas,
   número de consultas, base vacía, canceladas fuera de los totales, tope de 36 meses.

Los porcentajes y promedios se comparan con tolerancia de un decimal y deben traer uno solo.
Lo que el contrato no define (y por eso va en pruebas aparte, para clasificarlo con claridad):
`by_user` y `workload` con `developer_id`, el primer mes de `all` con `developer_id`, y si `recent`
y `by_*` dependen del periodo (se asume que NO: son del estado actual).
"""

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Task
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_h9_contract_support import (
    DASHBOARD_KEYS,
    RANGES,
    TODAY,
    World,
    add_months,
    assert_no_personal_data,
    assert_same,
    bog,
    build_hand_world,
    build_random_world,
    d,
    dashboard,
    dashboard_ok,
    diff,
    month_label,
    month_start,
    record_statements,
    reference_dashboard,
    set_today,
    week_label,
)

# --- Cifras a mano -----------------------------------------------------------------------------


def group(ident, name, total, delivered, scheduled, in_progress, paused, testing, overdue, share):
    return {
        "id": ident,
        "name": name,
        "total": total,
        "delivered": delivered,
        "scheduled": scheduled,
        "in_progress": in_progress,
        "paused": paused,
        "testing": testing,
        "overdue": overdue,
        "share_pct": share,
    }


def weekly(first_monday: str, count: int, nonzero: dict[str, tuple[int, int]]):
    rows = []
    start = d(first_monday)
    for n in range(count):
        day = start + timedelta(days=7 * n)
        delivered, created = nonzero.get(day.isoformat(), (0, 0))
        rows.append(
            {
                "start": day.isoformat(),
                "end": (day + timedelta(days=6)).isoformat(),
                "label": week_label(day),
                "delivered": delivered,
                "created": created,
            }
        )
    return rows


def monthly(first: str, count: int, nonzero: dict[str, tuple[int, int]]):
    rows = []
    start = d(first)
    for n in range(count):
        day = add_months(start, n)
        delivered, created = nonzero.get(day.isoformat(), (0, 0))
        rows.append(
            {
                "start": day.isoformat(),
                "end": (add_months(day, 1) - timedelta(days=1)).isoformat(),
                "label": month_label(day),
                "delivered": delivered,
                "created": created,
            }
        )
    return rows


def hand_expected(world: World, key: str) -> dict:
    c, u = world.clients, world.users
    ranges = {
        "30d": {
            "range": {
                "key": "30d",
                "from": "2026-10-26",
                "to": "2026-11-24",
                "granularity": "week",
            },
            "range_totals": {"delivered": 2, "cancelled": 2, "created": 11},
            "series": weekly(
                "2026-10-26",
                5,
                {
                    "2026-10-26": (0, 1),
                    "2026-11-02": (0, 1),
                    "2026-11-09": (1, 6),
                    "2026-11-16": (1, 2),
                    "2026-11-23": (0, 1),
                },
            ),
            "quality": {
                "avg_cycle_business_days": 6.5,
                "avg_testing_business_days": 2.0,
                "tests_passed": 2,
                "tests_failed": 1,
                "first_pass_pct": 66.7,
            },
        },
        "90d": {
            "range": {
                "key": "90d",
                "from": "2026-08-27",
                "to": "2026-11-24",
                "granularity": "week",
            },
            "range_totals": {"delivered": 4, "cancelled": 2, "created": 13},
            "series": weekly(
                "2026-08-24",  # la semana que contiene `from` (27-ago): la primera es parcial
                14,
                {
                    "2026-09-28": (1, 1),
                    "2026-10-05": (0, 1),
                    "2026-10-19": (1, 0),
                    "2026-10-26": (0, 1),
                    "2026-11-02": (0, 1),
                    "2026-11-09": (1, 6),
                    "2026-11-16": (1, 2),
                    "2026-11-23": (0, 1),
                },
            ),
            "quality": {
                "avg_cycle_business_days": 7.5,
                "avg_testing_business_days": 2.0,
                "tests_passed": 3,
                "tests_failed": 1,
                "first_pass_pct": 75.0,
            },
        },
        "year": {
            "range": {
                "key": "year",
                "from": "2026-01-01",
                "to": "2026-11-24",
                "granularity": "month",
            },
            "range_totals": {"delivered": 5, "cancelled": 2, "created": 14},
            "series": monthly(
                "2026-01-01",  # de enero al mes actual
                11,
                {
                    "2026-02-01": (0, 1),
                    "2026-03-01": (1, 0),
                    "2026-09-01": (1, 1),
                    "2026-10-01": (1, 2),
                    "2026-11-01": (2, 10),
                },
            ),
            "quality": {
                "avg_cycle_business_days": 11.0,
                "avg_testing_business_days": 2.0,
                "tests_passed": 4,
                "tests_failed": 1,
                "first_pass_pct": 80.0,
            },
        },
        "all": {
            "range": {"key": "all", "from": None, "to": "2026-11-24", "granularity": "month"},
            "range_totals": {"delivered": 6, "cancelled": 2, "created": 15},
            "series": monthly(
                "2025-09-01",
                15,
                {
                    "2025-09-01": (1, 1),
                    "2026-02-01": (0, 1),
                    "2026-03-01": (1, 0),
                    "2026-09-01": (1, 1),
                    "2026-10-01": (1, 2),
                    "2026-11-01": (2, 10),
                },
            ),
            "quality": {
                "avg_cycle_business_days": 12.5,
                "avg_testing_business_days": 1.8,
                "tests_passed": 5,
                "tests_failed": 1,
                "first_pass_pct": 83.3,
            },
        },
    }[key]
    return {
        "range": ranges["range"],
        "generated_on": "2026-11-24",
        "totals": {
            "all": 13,
            "scheduled": 1,
            "in_progress": 4,
            "paused": 1,
            "testing": 1,
            "delivered": 6,
            "cancelled": 2,
            "overdue": 2,
            "active_today": 4,
        },
        # Abiertas: t1, t2, t4, t6 y t7 son Bots; t5 es Migración; t3 es Fix.
        "by_type": {"bot": 5, "migration": 1, "fix": 1},
        "range_totals": ranges["range_totals"],
        "by_client": [
            group(c["Alfa"], "Alfa", 7, 4, 1, 2, 0, 0, 1, 53.8),
            group(c["Beta"], "Beta", 6, 2, 0, 2, 1, 1, 1, 46.2),
        ],
        "by_user": [
            group(u["D1"], "Desarrollador 1", 5, 2, 1, 2, 0, 0, 1, 38.5),
            group(u["L"], "Líder", 4, 2, 0, 1, 0, 1, 0, 30.8),
            group(u["D2"], "Desarrollador 2", 3, 1, 0, 1, 1, 0, 1, 23.1),
            group(u["Z"], "Zeta", 1, 1, 0, 0, 0, 0, 0, 7.7),
            group(u["C0"], "Cero", 0, 0, 0, 0, 0, 0, 0, 0.0),
        ],
        "series": ranges["series"],
        "quality": ranges["quality"],
        "workload": [
            {"id": u["C0"], "name": "Cero", "active_today": 0, "limit": 3},
            {"id": u["D1"], "name": "Desarrollador 1", "active_today": 2, "limit": 3},
            {"id": u["D2"], "name": "Desarrollador 2", "active_today": 1, "limit": 3},
            {"id": u["L"], "name": "Líder", "active_today": 1, "limit": 3},
        ],
        "upcoming": [
            {
                "id": world.tasks["t3"],
                "title": "Alfa-dev-fix",
                "client": "Alfa",
                "assignee": "Desarrollador 1",
                "end_date": "2026-11-25",
                "status": "in_progress",
            },
            {
                "id": world.tasks["t2"],
                "title": "Beta-prog-hoy",
                "client": "Beta",
                "assignee": "Líder",
                "end_date": "2026-11-26",
                "status": "in_progress",
            },
        ],
        "overdue": [
            {
                "id": world.tasks["t5"],
                "title": "Beta-atrasada",
                "client": "Beta",
                "assignee": "Desarrollador 2",
                "end_date": "2026-11-12",
                "overdue_business_days": 7,  # 13, 17, 18, 19, 20, 23 y 24 (el 16 es festivo)
            },
            {
                "id": world.tasks["t4"],
                "title": "Alfa-atrasada",
                "client": "Alfa",
                "assignee": "Desarrollador 1",
                "end_date": "2026-11-13",
                "overdue_business_days": 6,  # 17, 18, 19, 20, 23 y 24
            },
        ],
        "recent": [
            recent(
                world,
                "t9",
                "Alfa-entregada-2-fix",
                "Alfa",
                "Desarrollador 2",
                "2026-11-20",
                "delivered",
            ),
            recent(
                world,
                "t11",
                "Gamma-cancelada",
                "Gamma",
                "Desarrollador 2",
                "2026-11-18",
                "cancelled",
            ),
            recent(
                world,
                "t8",
                "Alfa-entregada-1",
                "Alfa",
                "Desarrollador 1",
                "2026-11-09",
                "delivered",
            ),
            recent(
                world,
                "t12",
                "Beta-cancelada-fix",
                "Beta",
                "Desarrollador 1",
                "2026-11-05",
                "cancelled",
            ),
            recent(world, "t10", "Beta-entregada-3", "Beta", "Líder", "2026-10-23", "delivered"),
            recent(world, "t14", "Alfa-d90", "Alfa", "Líder", "2026-09-30", "delivered"),
            recent(world, "t13", "Alfa-vieja", "Alfa", "Zeta", "2026-03-06", "delivered"),
            recent(world, "t15", "Beta-2025", "Beta", "Desarrollador 1", "2025-09-26", "delivered"),
        ],
    }


def recent(world, key, title, client, assignee, closed_on, outcome):
    return {
        "id": world.tasks[key],
        "title": title,
        "client": client,
        "assignee": assignee,
        "closed_on": closed_on,
        "outcome": outcome,
    }


@pytest.fixture
def hand(fake_clock, engine, password_hash, users) -> World:
    set_today(fake_clock, TODAY)
    return build_hand_world(engine, password_hash, users)


@pytest.fixture
def api(hand, login):
    return login(ADMIN_EMAIL)


# --- Escenario a mano --------------------------------------------------------------------------


@pytest.mark.parametrize("key", RANGES)
def test_the_reference_agrees_with_the_hand_numbers(hand, engine, key):
    """Sin API: la referencia ingenua y las cifras escritas a mano dicen lo mismo."""
    assert_same(hand_expected(hand, key), reference_dashboard(engine, TODAY, key), key)


@pytest.mark.parametrize("key", RANGES)
def test_the_hand_scenario_matches_exactly(api, hand, key):
    body = dashboard_ok(api, key)
    assert set(body) == DASHBOARD_KEYS
    assert_same(body, hand_expected(hand, key), key, tol=1e-9)


@pytest.mark.parametrize("key", RANGES)
def test_the_hand_scenario_matches_the_naive_reference(api, hand, engine, key):
    body = dashboard_ok(api, key)
    assert_same(body, reference_dashboard(engine, TODAY, key), key)


def test_the_range_defaults_to_90_days(api, hand):
    assert dashboard_ok(api) == dashboard_ok(api, "90d")
    assert dashboard_ok(api)["range"]["key"] == "90d"


def test_cancelled_tasks_are_outside_every_total_but_counted_apart(api, hand):
    body = dashboard_ok(api, "all")
    totals = body["totals"]
    assert totals["cancelled"] == 2
    assert totals["all"] == (
        totals["scheduled"]
        + totals["in_progress"]
        + totals["paused"]
        + totals["testing"]
        + totals["delivered"]
    )
    assert totals["delivered"] == 6  # y no 8
    assert "Gamma" not in [row["name"] for row in body["by_client"]]  # solo tiene una cancelada
    assert sum(row["total"] for row in body["by_client"]) == totals["all"]
    assert sum(row["total"] for row in body["by_user"]) == totals["all"]
    fixes = {t["title"] for t in (body["recent"])}
    assert "Beta-cancelada-fix" in fixes  # pero sí sale en las últimas cerradas


def test_a_scheduled_task_that_already_started_counts_as_in_development_and_is_not_promoted(
    api, hand, engine
):
    task_id = hand.tasks["t2"]
    body = dashboard_ok(api, "90d")
    assert body["totals"]["scheduled"] == 1  # solo la de inicio futuro (t1)
    assert body["totals"]["in_progress"] == 4  # t2 incluida
    assert task_id in [row["id"] for row in body["upcoming"]]
    assert [row["status"] for row in body["upcoming"]] == ["in_progress", "in_progress"]
    assert (
        next(row for row in body["workload"] if row["id"] == hand.users["L"])["active_today"] == 1
    )
    with Session(engine) as db:
        assert db.get(Task, task_id).status == "scheduled"  # el dashboard no escribe nada


def test_the_dashboard_writes_nothing(api, hand, engine):
    def snapshot():
        with Session(engine) as db:
            rows = db.execute(
                select(
                    Task.id, Task.status, Task.end_date, Task.closed_on, Task.closed_outcome
                ).order_by(Task.id)
            ).all()
            audits = db.scalar(select(func.count()).select_from(AuditLog))
        return [tuple(r) for r in rows], audits

    baseline = record_statements(engine, lambda: api.get("/auth/me"))
    before = snapshot()
    log = record_statements(engine, lambda: dashboard_ok(api, "all"))
    assert snapshot() == before
    assert len(log.writes) <= len(baseline.writes), log.writes


def test_a_developer_can_read_the_dashboard_too_and_sees_the_same_numbers(login, hand, api):
    mine = login(DEV_EMAIL)
    assert dashboard_ok(mine, "90d") == dashboard_ok(api, "90d")


def test_nothing_in_the_response_looks_like_an_email_or_user_data(api, hand):
    for key in RANGES:
        assert_no_personal_data(dashboard_ok(api, key))
    assert_no_personal_data(dashboard_ok(api, "90d", developer_id=hand.users["D1"]))


def test_the_workload_lists_active_developers_only_by_name(api, hand):
    rows = dashboard_ok(api)["workload"]
    assert [r["name"] for r in rows] == ["Cero", "Desarrollador 1", "Desarrollador 2", "Líder"]
    assert hand.users["Z"] not in {r["id"] for r in rows}  # inactiva
    assert hand.users["AP"] not in {r["id"] for r in rows}  # no es desarrolladora
    assert {r["limit"] for r in rows} == {3}
    for row in rows:
        assert set(row) == {"id", "name", "active_today", "limit"}


def test_by_user_has_active_developers_with_zero_and_any_assignee_with_tasks(api, hand):
    rows = {r["name"]: r for r in dashboard_ok(api)["by_user"]}
    assert set(rows) == {"Desarrollador 1", "Desarrollador 2", "Líder", "Zeta", "Cero"}
    assert rows["Cero"]["total"] == 0 and rows["Cero"]["share_pct"] == 0.0
    assert rows["Zeta"]["total"] == 1  # inactiva pero con tareas
    assert "Admin Puro" not in rows


# --- Hoy es el de Bogotá -----------------------------------------------------------------------


def test_today_is_the_calendar_day_in_bogota_not_in_utc(
    fake_clock, engine, password_hash, users, login
):
    set_today(fake_clock, "2026-11-25", hour=3)  # 22:00 del martes 24 en Bogotá
    build_hand_world(engine, password_hash, users)
    body = dashboard_ok(login(ADMIN_EMAIL), "30d")
    assert body["generated_on"] == "2026-11-24"
    assert (body["range"]["to"], body["range"]["from"]) == ("2026-11-24", "2026-10-26")
    assert body["series"][-1]["start"] == "2026-11-23"


def test_after_midnight_in_bogota_it_is_the_next_day(
    fake_clock, engine, password_hash, users, login
):
    set_today(fake_clock, "2026-11-25", hour=5)  # 00:00 del miércoles 25 en Bogotá
    build_hand_world(engine, password_hash, users)
    body = dashboard_ok(login(ADMIN_EMAIL), "30d")
    assert body["generated_on"] == "2026-11-25"
    assert body["range"]["from"] == "2026-10-27"


# --- developer_id ------------------------------------------------------------------------------


def test_developer_filter_narrows_every_figure_to_that_assignee(api, hand):
    body = dashboard_ok(api, "90d", developer_id=hand.users["D1"])
    c = hand.clients
    expected = {
        "totals": {
            "all": 5,
            "scheduled": 1,
            "in_progress": 2,
            "paused": 0,
            "testing": 0,
            "delivered": 2,
            "cancelled": 1,
            "overdue": 1,
            "active_today": 2,
        },
        # Abiertas de D1: t1 y t4 (Bots) y t3 (Fix).
        "by_type": {"bot": 2, "migration": 0, "fix": 1},
        "range_totals": {"delivered": 1, "cancelled": 1, "created": 5},
        "by_client": [
            group(c["Alfa"], "Alfa", 4, 1, 1, 2, 0, 0, 1, 80.0),
            group(c["Beta"], "Beta", 1, 1, 0, 0, 0, 0, 0, 20.0),
        ],
        "quality": {
            "avg_cycle_business_days": 5.0,
            "avg_testing_business_days": 1.0,
            "tests_passed": 1,
            "tests_failed": 0,
            "first_pass_pct": 100.0,
        },
    }
    for section, wanted in expected.items():
        assert_same(body[section], wanted, section, tol=1e-9)
    assert [r["title"] for r in body["upcoming"]] == ["Alfa-dev-fix"]
    assert [(r["title"], r["overdue_business_days"]) for r in body["overdue"]] == [
        ("Alfa-atrasada", 6)
    ]
    assert [(r["title"], r["outcome"]) for r in body["recent"]] == [
        ("Alfa-entregada-1", "delivered"),
        ("Beta-cancelada-fix", "cancelled"),
        ("Beta-2025", "delivered"),
    ]
    assert body["range"] == hand_expected(hand, "90d")["range"]
    assert len(body["series"]) == 14
    assert sum(p["delivered"] for p in body["series"]) == 1
    assert sum(p["created"] for p in body["series"]) == 5  # t1, t3, t4, t8 y t12 (31-oct en Bogotá)


def test_developer_filter_with_no_tasks_gives_zeros_and_nulls(api, hand):
    for who in (hand.users["C0"], 999999):
        for key in RANGES:
            body = dashboard_ok(api, key, developer_id=who)
            assert set(body) == DASHBOARD_KEYS
            assert set(body["totals"].values()) == {0}, body["totals"]
            assert body["by_type"] == {"bot": 0, "migration": 0, "fix": 0}
            assert set(body["range_totals"].values()) == {0}
            assert body["by_client"] == []
            assert body["quality"] == {
                "avg_cycle_business_days": None,
                "avg_testing_business_days": None,
                "tests_passed": 0,
                "tests_failed": 0,
                "first_pass_pct": None,
            }
            assert (body["upcoming"], body["overdue"], body["recent"]) == ([], [], [])
            assert all(p["delivered"] == p["created"] == 0 for p in body["series"])
            if key != "all":
                assert len(body["series"]) == {"30d": 5, "90d": 14, "year": 11}[key]


def test_a_developer_filter_that_is_not_a_number_is_422(api, hand):
    for bad in ("x", "1.5", "1;2"):
        response = dashboard(api, "90d", developer_id=bad)
        assert response.status_code == 422, (bad, response.text)


# --- Validación y sesión -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", ["7d", "60d", "YEAR", "30D", "ALL", "week", "month", "", "all ", "0", "a\x00b"]
)
def test_an_unknown_range_is_422_in_spanish(api, hand, bad):
    response = dashboard(api, bad)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail
    assert "Input should" not in detail and "value is not" not in detail, detail


def test_the_dashboard_requires_a_session(anonymous, hand):
    assert dashboard(anonymous).status_code == 401
    assert dashboard(anonymous, "all").status_code == 401


def test_the_dashboard_is_read_only_the_other_methods_are_not_there(api, hand):
    for method in ("post", "put", "patch", "delete"):
        response = getattr(api, method)("/dashboard")
        assert response.status_code in (404, 405, 422), (method, response.status_code)


# --- Casos de borde ----------------------------------------------------------------------------


def test_an_empty_database_gives_zeros_for_every_range(fake_clock, engine, users, login):
    set_today(fake_clock, TODAY)
    api = login(ADMIN_EMAIL)
    for key in RANGES:
        body = dashboard_ok(api, key)
        assert set(body) == DASHBOARD_KEYS
        assert set(body["totals"].values()) == {0}
        assert body["by_type"] == {"bot": 0, "migration": 0, "fix": 0}
        assert set(body["range_totals"].values()) == {0}
        assert body["by_client"] == []
        assert [r["total"] for r in body["by_user"]] == [0, 0, 0]
        assert [r["share_pct"] for r in body["by_user"]] == [0.0, 0.0, 0.0]
        assert [r["name"] for r in body["workload"]] == [
            "Desarrollador 1",
            "Desarrollador 2",
            "Líder",
        ]
        assert body["quality"]["first_pass_pct"] is None
        assert body["quality"]["avg_cycle_business_days"] is None
        assert (body["upcoming"], body["overdue"], body["recent"]) == ([], [], [])
        assert all(p["delivered"] == p["created"] == 0 for p in body["series"])
        if key != "all":
            assert len(body["series"]) == {"30d": 5, "90d": 14, "year": 11}[key]
    assert dashboard_ok(api, "30d")["range"] == {
        "key": "30d",
        "from": "2026-10-26",
        "to": "2026-11-24",
        "granularity": "week",
    }


def test_only_cancelled_tasks_leave_every_total_at_zero(
    fake_clock, engine, password_hash, users, login
):
    set_today(fake_clock, TODAY)
    world = World(engine, password_hash)
    world.adopt_users(users)
    world.client("Alfa")
    for n, who in enumerate(("D1", "D1", "D2")):
        world.task(
            f"k{n}",
            f"Cancelada {n}",
            "Alfa",
            who,
            "closed",
            "2026-11-02",
            "2026-11-06",
            created=bog("2026-11-02"),
            closed_on="2026-11-10",
            outcome="cancelled",
        )
    world.close()
    body = dashboard_ok(login(ADMIN_EMAIL), "90d")
    totals = body["totals"]
    assert (totals["cancelled"], totals["all"], totals["delivered"]) == (3, 0, 0)
    assert body["by_type"] == {"bot": 0, "migration": 0, "fix": 0}
    assert body["range_totals"] == {"delivered": 0, "cancelled": 3, "created": 3}
    assert body["by_client"] == []
    assert [r["total"] for r in body["by_user"]] == [0, 0, 0]
    assert all(p["delivered"] == 0 for p in body["series"])
    assert body["quality"]["avg_cycle_business_days"] is None  # una cancelada no es un ciclo
    assert len(body["recent"]) == 3 and {r["outcome"] for r in body["recent"]} == {"cancelled"}


def test_the_boundaries_of_each_range_are_inclusive(
    fake_clock, engine, password_hash, users, login
):
    """Cerradas y creadas justo en `from` y justo antes."""
    set_today(fake_clock, TODAY)
    world = World(engine, password_hash)
    world.adopt_users(users)
    world.client("Alfa")
    edges = {"2026-10-25": "30d-out", "2026-10-26": "30d-in", "2026-08-26": "90d-out",
             "2026-08-27": "90d-in", "2025-12-31": "year-out", "2026-01-01": "year-in",
             "2026-11-24": "today"}  # fmt: skip
    for day, label in edges.items():
        world.task(
            label,
            label,
            "Alfa",
            "D1",
            "closed",
            d(day),
            d(day),
            created=bog(day),
            closed_on=day,
            outcome="delivered",
        )
    world.close()
    api = login(ADMIN_EMAIL)
    got = {key: dashboard_ok(api, key)["range_totals"] for key in RANGES}
    # 30d: 10-26 y 11-24 | 90d: + 08-27 y 10-25 | year: + 08-26 y 01-01 | all: todas.
    assert got["30d"] == {"delivered": 2, "cancelled": 0, "created": 2}
    assert got["90d"] == {"delivered": 4, "cancelled": 0, "created": 4}
    assert got["year"] == {"delivered": 6, "cancelled": 0, "created": 6}
    assert got["all"] == {"delivered": 7, "cancelled": 0, "created": 7}


def test_the_all_range_shows_at_most_the_last_36_months(
    fake_clock, engine, password_hash, users, login
):
    set_today(fake_clock, TODAY)
    world = World(engine, password_hash)
    world.adopt_users(users)
    world.client("Alfa")
    world.task("old", "Muy vieja", "Alfa", "D1", "closed", "2022-01-03", "2022-01-07",
               created=bog("2022-01-03"), closed_on="2022-01-07", outcome="delivered")  # fmt: skip
    world.task("new", "Reciente", "Alfa", "D1", "closed", "2026-11-02", "2026-11-06",
               created=bog("2026-11-02"), closed_on="2026-11-10", outcome="delivered")  # fmt: skip
    world.close()
    body = dashboard_ok(login(ADMIN_EMAIL), "all")
    series = body["series"]
    assert len(series) == 36
    assert (series[0]["start"], series[0]["label"]) == ("2023-12-01", "dic 2023")
    assert (series[-1]["start"], series[-1]["label"]) == ("2026-11-01", "nov 2026")
    assert sum(p["delivered"] for p in series) == 1  # la de 2022 ya no cabe en la serie
    # Con más de 36 meses, `from` pasa al primer día del primer mes mostrado y los totales del
    # periodo se calculan con él: la de 2022 queda fuera también de `range_totals`.
    assert body["range_totals"]["delivered"] == 1
    assert body["range"]["from"] == "2023-12-01"
    assert sum(p["created"] for p in series) == body["range_totals"]["created"] == 1
    assert_same(body["series"], reference_dashboard(engine, TODAY, "all")["series"], "series")


def test_series_periods_are_consecutive_complete_and_in_spanish(api, hand):
    for key, size in (("30d", 5), ("90d", 14), ("year", 11)):
        series = dashboard_ok(api, key)["series"]
        assert len(series) == size
        for before, after in zip(series, series[1:], strict=False):
            assert d(after["start"]) == d(before["end"]) + timedelta(days=1)
        assert set(series[-1]) == {"start", "end", "label", "delivered", "created"}
    week = dashboard_ok(api, "30d")["series"]
    assert all(d(p["start"]).weekday() == 0 and d(p["end"]).weekday() == 6 for p in week)
    assert week[-1]["start"] <= TODAY.isoformat() <= week[-1]["end"]
    month = dashboard_ok(api, "year")["series"]
    assert all(d(p["start"]).day == 1 for p in month)
    assert month[-1]["label"] == "nov 2026" and month[0]["label"] == "ene 2026"
    assert dashboard_ok(api, "30d")["series"][2]["label"] == "9 nov"
    assert dashboard_ok(api, "90d")["series"][0]["label"] == "24 ago"


# --- Consultas ---------------------------------------------------------------------------------


def add_noise(world: World, engine, password_hash, count: int) -> None:
    """Agrega `count` tareas de todos los estados a un escenario ya cargado."""
    extra = World(engine, password_hash)
    extra.users.update(world.users)
    extra.clients.update(world.clients)
    states = ("scheduled", "in_progress", "paused", "testing", "closed", "closed")
    for n in range(count):
        status = states[n % len(states)]
        day = TODAY - timedelta(days=(n % 60) + 3)
        key = f"n{n}"
        closed = status == "closed"
        extra.task(
            key,
            f"Ruido {n}",
            ("Alfa", "Beta", "Gamma")[n % 3],
            ("L", "D1", "D2")[n % 3],
            status,
            day,
            None if status == "paused" else day + timedelta(days=5),
            created=bog(day),
            closed_on=day + timedelta(days=2) if closed else None,
            outcome=("delivered" if n % 4 else "cancelled") if closed else None,
        )
        if closed or status == "testing":
            extra.run(key, day + timedelta(days=1), "passed" if closed else None,
                      day + timedelta(days=2) if closed else None)  # fmt: skip
        if status == "paused":
            extra.pause(key, day + timedelta(days=1), None)
    extra.close()


def test_the_number_of_queries_is_small_and_does_not_grow_with_the_tasks(
    api, hand, engine, password_hash
):
    baseline = record_statements(engine, lambda: api.get("/auth/me"))
    few = {k: record_statements(engine, lambda k=k: dashboard_ok(api, k)) for k in RANGES}
    add_noise(hand, engine, password_hash, 120)
    many = {k: record_statements(engine, lambda k=k: dashboard_ok(api, k)) for k in RANGES}
    for key in RANGES:
        assert len(many[key].selects) == len(few[key].selects), (key, few[key].selects)
        assert len(few[key].selects) <= len(baseline.selects) + 15, (key, len(few[key].selects))
        assert len(few[key].writes) <= len(baseline.writes)
    filtered = record_statements(
        engine, lambda: dashboard_ok(api, "90d", developer_id=hand.users["D1"])
    )
    assert len(filtered.selects) <= len(baseline.selects) + 15


def test_the_hand_scenario_still_matches_after_adding_noise_to_every_state(
    api, hand, engine, password_hash
):
    add_noise(hand, engine, password_hash, 36)
    safe = ("range", "generated_on", "totals", "range_totals", "by_client", "by_user")
    safe += ("series", "quality", "workload")  # sin listas: el ruido repite fechas de cierre
    for key in RANGES:
        body, expected = dashboard_ok(api, key), reference_dashboard(engine, TODAY, key)
        assert_same({k: body[k] for k in safe}, {k: expected[k] for k in safe}, key)


# --- Escenarios al azar contra la referencia ingenua -------------------------------------------

SCENARIOS = [
    pytest.param(1, "2026-11-24", id="tuesday"),
    pytest.param(2, "2026-12-27", id="sunday"),
    pytest.param(3, "2027-01-04", id="monday-after-new-year"),
    pytest.param(4, "2026-03-01", id="sunday-in-march"),
    pytest.param(5, "2026-12-08", id="holiday-tuesday"),
]


CORE = (
    "range",
    "generated_on",
    "totals",
    "range_totals",
    "series",
    "quality",
    "upcoming",
    "overdue",
)


def developers_of(world: World):
    return [None, world.users["L"], world.users["D1"], world.users["D2"], world.users["A"],
            world.users["Z"], 999999]  # fmt: skip


def core_problems(body, expected, key, developer):
    problems = []
    for section in CORE:
        if section == "series" and key == "all" and developer is not None:
            # Primer mes de `all` con filtro no definido: se comparan los periodos con datos.
            def busy(rows):
                return [p for p in rows if p["delivered"] or p["created"]]

            problems += diff(
                busy(body["series"]), busy(expected["series"]), "series(solo con datos)"
            )
            rows = body["series"]
            if rows and rows[-1]["start"] != expected["series"][-1]["start"]:
                problems.append("series: no termina en el mes actual")
            continue
        problems += diff(body[section], expected[section], section)
    return problems


@pytest.mark.parametrize(
    "seed_today", [(s.values[0], s.values[1]) for s in SCENARIOS], ids=[s.id for s in SCENARIOS]
)
def test_the_core_figures_match_the_naive_reference_for_every_range_and_developer(
    seed_today, fake_clock, engine, password_hash, users, login
):
    seed, today = seed_today
    set_today(fake_clock, today)
    world = build_random_world(engine, password_hash, users, seed, d(today))
    api = login(ADMIN_EMAIL)
    problems = []
    for key in RANGES:
        for developer in developers_of(world):
            params = {} if developer is None else {"developer_id": developer}
            response = dashboard(api, key, **params)
            assert response.status_code == 200, response.text
            body = response.json()
            assert set(body) == DASHBOARD_KEYS
            expected = reference_dashboard(engine, d(today), key, developer)
            found = core_problems(body, expected, key, developer)
            problems += [f"[{key} developer={developer}] {line}" for line in found]
    assert not problems, "\n".join(problems[:30]) + f"\n({len(problems)} diferencias)"


@pytest.mark.parametrize(
    "seed_today", [(s.values[0], s.values[1]) for s in SCENARIOS], ids=[s.id for s in SCENARIOS]
)
def test_clients_and_users_are_the_current_state_and_do_not_depend_on_the_range(
    seed_today, fake_clock, engine, password_hash, users, login
):
    seed, today = seed_today
    set_today(fake_clock, today)
    world = build_random_world(engine, password_hash, users, seed, d(today))
    api = login(ADMIN_EMAIL)
    expected = reference_dashboard(engine, d(today), "all")
    problems = []
    for key in RANGES:
        body = dashboard_ok(api, key)
        for section in ("by_client", "by_user", "workload"):
            problems += [f"[{key}] {x}" for x in diff(body[section], expected[section], section)]
    assert not problems, "\n".join(problems[:30])
    totals = sum(row["total"] for row in expected["by_client"])
    assert totals == expected["totals"]["all"]
    assert world.tasks  # el escenario no está vacío


@pytest.mark.parametrize(
    "seed_today", [(s.values[0], s.values[1]) for s in SCENARIOS], ids=[s.id for s in SCENARIOS]
)
def test_the_last_closed_tasks_are_the_eight_latest_of_any_outcome(
    seed_today, fake_clock, engine, password_hash, users, login
):
    seed, today = seed_today
    set_today(fake_clock, today)
    world = build_random_world(engine, password_hash, users, seed, d(today))
    api = login(ADMIN_EMAIL)
    problems = []
    for developer in developers_of(world):
        params = {} if developer is None else {"developer_id": developer}
        expected = reference_dashboard(engine, d(today), "all", developer)["recent"]
        for key in RANGES:
            body = dashboard_ok(api, key, **params)
            problems += [
                f"[{key} developer={developer}] {x}"
                for x in diff(body["recent"], expected, "recent")
            ]
    assert not problems, "\n".join(problems[:30])


@pytest.mark.parametrize(
    "seed_today",
    [(s.values[0], s.values[1]) for s in SCENARIOS[:3]],
    ids=[s.id for s in SCENARIOS[:3]],
)
def test_the_caps_of_eight_apply_to_upcoming_overdue_and_recent(
    seed_today, fake_clock, engine, password_hash, users, login
):
    seed, today = seed_today
    set_today(fake_clock, today)
    build_random_world(engine, password_hash, users, seed, d(today))
    reference = reference_dashboard(engine, d(today), "all")
    # El escenario al azar tiene de sobra en las tres listas: el tope de 8 sí actúa.
    assert reference["totals"]["overdue"] > 8 and reference["totals"]["active_today"] > 8
    body = dashboard_ok(login(ADMIN_EMAIL), "all")
    assert (len(body["upcoming"]), len(body["overdue"]), len(body["recent"])) == (8, 8, 8)
    ends = [row["end_date"] for row in body["overdue"]]
    assert ends == sorted(ends)  # de la más atrasada a la menos
    days = [row["overdue_business_days"] for row in body["overdue"]]
    assert days == sorted(days, reverse=True)
    closed = [row["closed_on"] for row in body["recent"]]
    assert closed == sorted(closed, reverse=True)
    upcoming = [(row["end_date"], row["id"]) for row in body["upcoming"]]
    assert upcoming == sorted(upcoming)


# --- Lo que el contrato no define con claridad (ver el informe) --------------------------------


@pytest.mark.parametrize(
    "seed_today",
    [(s.values[0], s.values[1]) for s in SCENARIOS[:2]],
    ids=[s.id for s in SCENARIOS[:2]],
)
def test_by_client_with_a_developer_filter_counts_only_that_assignee(
    seed_today, fake_clock, engine, password_hash, users, login
):
    seed, today = seed_today
    set_today(fake_clock, today)
    world = build_random_world(engine, password_hash, users, seed, d(today))
    api = login(ADMIN_EMAIL)
    problems = []
    for developer in developers_of(world)[1:]:
        expected = reference_dashboard(engine, d(today), "90d", developer)
        body = dashboard_ok(api, "90d", developer_id=developer)
        problems += [
            f"[developer={developer}] {x}"
            for x in diff(body["by_client"], expected["by_client"], "by_client")
        ]
    assert not problems, "\n".join(problems[:30])


@pytest.mark.parametrize(
    "seed_today",
    [(s.values[0], s.values[1]) for s in SCENARIOS[:2]],
    ids=[s.id for s in SCENARIOS[:2]],
)
def test_by_user_and_workload_with_a_developer_filter(
    seed_today, fake_clock, engine, password_hash, users, login
):
    """Ambiguo en el contrato: «filtra TODO a las tareas de ese responsable». Se asume que las
    filas de los demás desarrolladores siguen saliendo, con ceros.
    """
    seed, today = seed_today
    set_today(fake_clock, today)
    world = build_random_world(engine, password_hash, users, seed, d(today))
    api = login(ADMIN_EMAIL)
    problems = []
    for developer in developers_of(world)[1:]:
        expected = reference_dashboard(engine, d(today), "90d", developer)
        body = dashboard_ok(api, "90d", developer_id=developer)
        for section in ("by_user", "workload"):
            problems += [
                f"[developer={developer}] {x}"
                for x in diff(body[section], expected[section], section)
            ]
    assert not problems, "\n".join(problems[:30])


def test_the_first_month_of_all_with_a_developer_filter(hand, api):
    """Ambiguo: ¿«el mes de la primera tarea» es la de todos o la del filtro? D1 empieza en
    2025-09 igual que todos, así que no distingue; D2 empieza en 2026-11 (t5, t6, t9, t11) y sí.
    """
    body = dashboard_ok(api, "all", developer_id=hand.users["D2"])
    assert body["series"][-1]["start"] == "2026-11-01"
    assert [p["start"] for p in body["series"]][:1] == ["2026-11-01"], (
        "con filtro, `all` empieza en el mes de la primera tarea de ese responsable"
    )


def test_recent_does_not_depend_on_the_range(hand, api):
    """Ambiguo: el contrato fija el periodo para `quality` y `range_totals`, no para `recent`."""
    assert dashboard_ok(api, "30d")["recent"] == dashboard_ok(api, "all")["recent"]
    assert len(dashboard_ok(api, "30d")["recent"]) == 8


def test_month_helpers_used_by_the_reference_are_sane():
    assert month_label(month_start(2026, 9)) == "sep 2026"
    assert week_label(d("2026-08-31")) == "31 ago"
