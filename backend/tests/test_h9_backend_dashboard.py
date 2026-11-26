"""`GET /dashboard` (H9): cifras, periodos, calidad y listas.

Escenario de `test_h9_backend_support.build_world`, «hoy» el martes 2026-11-24. Cada prueba compara
la API con una referencia ingenua escrita en la propia prueba que recalcula todo desde las tablas
(`naive_dashboard`), y varias fijan a mano las cifras que importan.

Calendario (Colombia): noviembre 2026: lun 2 festivo, lun 16 festivo; lun 23, mar 24. El 90d va del
2026-08-27 al 2026-11-24 y su serie de 13 semanas empieza el lunes 2026-08-31.
"""

from datetime import date

import pytest

from tests.conftest import ADMIN_EMAIL, DEV_EMAIL
from tests.test_h9_backend_support import (
    TODAY,
    QueryCounter,
    add_client,
    add_task,
    add_user,
    build_world,
    local,
    naive_dashboard,
    set_today,
)

RANGES = ["30d", "90d", "year", "all"]


@pytest.fixture
def world(engine, users, fake_clock):
    set_today(fake_clock, TODAY)
    return build_world(engine, users)


@pytest.fixture
def api(login, world):
    return login(DEV_EMAIL)


def get_dashboard(api, **params):
    response = api.get("/dashboard", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --- Contra la referencia ingenua --------------------------------------------------------------


@pytest.mark.parametrize("range_key", RANGES)
def test_the_whole_response_matches_the_naive_reference(api, engine, range_key):
    assert get_dashboard(api, range=range_key) == naive_dashboard(engine, TODAY, range_key, None)


@pytest.mark.parametrize("range_key", RANGES)
@pytest.mark.parametrize("who", ["d1", "d2", "lead", "ex", "nobody"])
def test_filtering_by_developer_matches_the_reference(api, engine, world, range_key, who):
    developer_id = 987654 if who == "nobody" else world[who]
    body = get_dashboard(api, range=range_key, developer_id=developer_id)
    assert body == naive_dashboard(engine, TODAY, range_key, developer_id)


def test_the_default_range_is_90_days(api, engine):
    assert get_dashboard(api) == naive_dashboard(engine, TODAY, "90d", None)


@pytest.mark.parametrize(
    "today",
    [
        date(2026, 11, 22),  # domingo: el atraso cuenta días hábiles, no calendario
        date(2026, 11, 16),  # lunes festivo
        date(2026, 11, 27),  # viernes de la misma semana
        date(2026, 12, 1),  # cambio de mes
        date(2027, 1, 4),  # otro año: «este año» arranca el 2027-01-01
    ],
)
@pytest.mark.parametrize("range_key", RANGES)
def test_other_days_match_the_reference(login, engine, users, fake_clock, today, range_key):
    set_today(fake_clock, TODAY)
    build_world(engine, users)
    set_today(fake_clock, today)
    api = login(DEV_EMAIL)
    assert get_dashboard(api, range=range_key) == naive_dashboard(engine, today, range_key, None)


# --- Cifras fijadas a mano ---------------------------------------------------------------------


def test_totals_of_the_current_state(api):
    totals = get_dashboard(api)["totals"]
    assert totals == {
        # Abiertas: T01, T02, T03 (Programada que ya empezó), T07, T08, T09 (idem) en desarrollo;
        # T04 programada; T05 pausada; T06 en pruebas; 12 entregadas; 3 canceladas aparte.
        "all": 6 + 1 + 1 + 1 + 12,
        "scheduled": 1,
        "in_progress": 6,
        "paused": 1,
        "testing": 1,
        "delivered": 12,
        "cancelled": 3,
        # T02 (fin 20-nov) y T08 (fin 19-nov); T01 termina hoy y no está atrasada.
        "overdue": 2,
        "active_today": 6,
    }


def test_open_tasks_by_type(api):
    """Abiertas = programadas + en desarrollo + pausadas + en pruebas (sin entregadas ni
    canceladas): T08 es Migración, T07 es Fix y las otras siete son Bots.
    """
    body = get_dashboard(api)
    assert body["by_type"] == {"bot": 7, "migration": 1, "fix": 1}
    totals = body["totals"]
    open_total = totals["scheduled"] + totals["in_progress"] + totals["paused"] + totals["testing"]
    assert sum(body["by_type"].values()) == open_total


@pytest.mark.parametrize(
    ("range_key", "delivered", "cancelled", "created"),
    [
        # 30d (desde el 26-oct): entregadas C01, C02, C03 (el 26 entra), C11 y C12, no C04 (el 25);
        # canceladas X01, X02 y X03 (30-oct); creadas en noviembre (T01 a T09, C01, C02, C11, C12,
        # X01 y X02 = 15) y X03 (27-oct).
        ("30d", 5, 3, 16),
        # 90d (desde el 27-ago): suma C04, C05 y C06 (cerrada justo el 27); C07 (26-ago) no.
        # Creadas: más C03 y C04 (19-oct).
        ("90d", 8, 3, 18),
        # Este año: suma C07 y C08. Creadas: más C05, C06, C07 y C08.
        ("year", 10, 3, 22),
        # Todo: suma C09 (2025). C10 (2023) queda fuera: la serie solo muestra 36 meses y `from`
        # pasa al 2023-12-01. Creadas: las 24 tareas menos C10.
        ("all", 11, 3, 23),
    ],
)
def test_range_totals(api, range_key, delivered, cancelled, created):
    assert get_dashboard(api, range=range_key)["range_totals"] == {
        "delivered": delivered,
        "cancelled": cancelled,
        "created": created,
    }


def test_the_range_dates_and_granularity(api):
    expected = {
        "30d": ("2026-10-26", "week"),
        "90d": ("2026-08-27", "week"),
        "year": ("2026-01-01", "month"),
        "all": ("2023-12-01", "month"),  # hay una tarea de 2023: más de 36 meses
    }
    for key, (start, granularity) in expected.items():
        body = get_dashboard(api, range=key)
        assert body["range"] == {
            "key": key,
            "from": start,
            "to": "2026-11-24",
            "granularity": granularity,
        }
        assert body["generated_on"] == "2026-11-24"


def test_week_series_are_complete_consecutive_and_end_in_todays_week(api):
    thirty = get_dashboard(api, range="30d")["series"]
    ninety = get_dashboard(api, range="90d")["series"]
    assert [p["start"] for p in thirty] == [
        "2026-10-26",
        "2026-11-02",
        "2026-11-09",
        "2026-11-16",
        "2026-11-23",
    ]
    assert [p["label"] for p in thirty] == ["26 oct", "2 nov", "9 nov", "16 nov", "23 nov"]
    assert [p["end"] for p in thirty][-1] == "2026-11-29"
    # `from` del 90d es el jueves 27-ago: la serie arranca en la semana que lo contiene (24-ago).
    assert len(ninety) == 14
    assert ninety[0]["start"] == "2026-08-24" and ninety[-1]["start"] == "2026-11-23"
    assert ninety[0]["label"] == "24 ago"
    for earlier, later in zip(ninety, ninety[1:], strict=False):
        assert date.fromisoformat(later["start"]) - date.fromisoformat(earlier["start"]) == (
            date(2026, 1, 8) - date(2026, 1, 1)
        )


def test_week_series_counts_deliveries_and_creations_by_bogota_day(api):
    by_start = {p["start"]: p for p in get_dashboard(api, range="30d")["series"]}
    # Semana del 16 al 22 de nov.: entregadas C01 (20), C12 (18) y T07, creada el domingo 22 a las
    # 23:30 de Bogotá (04:30 UTC del lunes 23): pertenece a esta semana, no a la siguiente.
    assert by_start["2026-11-16"]["delivered"] == 2
    assert by_start["2026-11-16"]["created"] >= 1
    # T09 se creó el 24 a las 00:30 de Bogotá (05:30 UTC): semana del 23.
    assert by_start["2026-11-23"]["delivered"] == 0
    # Semana del 26-oct al 1-nov: entra C03 (cerrada el 26), no C04 (25).
    assert by_start["2026-10-26"]["delivered"] == 1


def test_month_series_for_the_year_and_all(api):
    year = get_dashboard(api, range="year")["series"]
    # Un mes por cada mes desde enero hasta el actual (no los doce últimos).
    assert [p["label"] for p in year] == [
        "ene 2026",
        "feb 2026",
        "mar 2026",
        "abr 2026",
        "may 2026",
        "jun 2026",
        "jul 2026",
        "ago 2026",
        "sep 2026",
        "oct 2026",
        "nov 2026",
    ]
    assert year[0]["start"] == "2026-01-01" and year[0]["end"] == "2026-01-31"
    assert year[-1]["end"] == "2026-11-30"
    assert sum(p["delivered"] for p in year) == 10  # C09 (2025) ya no cabe en la serie
    assert get_dashboard(api, range="year")["range_totals"]["delivered"] == 10
    assert year[1]["delivered"] == 0 and year[1]["created"] == 0  # febrero: periodo vacío en ceros

    everything = get_dashboard(api, range="all")["series"]
    # La tarea de 2023 queda fuera: se muestran como máximo los 36 meses más recientes.
    assert len(everything) == 36
    assert everything[0]["label"] == "dic 2023" and everything[-1]["label"] == "nov 2026"
    assert sum(p["delivered"] for p in everything) == 11  # 12 entregadas menos la de 2023


@pytest.mark.parametrize("range_key", RANGES)
@pytest.mark.parametrize("who", [None, "d1", "d2", "lead", "ex"])
def test_the_series_adds_up_to_the_range_totals(api, world, range_key, who):
    """La serie cuadra con el periodo: sus conteos se recortan al rango [from, hoy]."""
    params = {"range": range_key}
    if who:
        params["developer_id"] = world[who]
    body = get_dashboard(api, **params)
    assert sum(p["delivered"] for p in body["series"]) == body["range_totals"]["delivered"]
    assert sum(p["created"] for p in body["series"]) == body["range_totals"]["created"]


def test_the_first_week_is_partial_and_its_counts_are_clipped_to_from(api):
    # 90d: from = 27-ago (jueves). La semana del 24-ago es parcial: C07 (cerrada el 26) y C06
    # (el 27) son de esa semana, pero solo C06 está dentro del rango; C07 y las creadas el 24
    # (C06) y el 20-ago (C07) por antes de `from` no cuentan.
    first = get_dashboard(api, range="90d")["series"][0]
    assert (first["start"], first["end"]) == ("2026-08-24", "2026-08-30")
    assert first["delivered"] == 1
    assert first["created"] == 0


def test_the_current_year_series_in_january_has_one_month(engine, login, users, fake_clock):
    set_today(fake_clock, date(2027, 1, 4))
    api = login(DEV_EMAIL)
    series = get_dashboard(api, range="year")["series"]
    assert [p["label"] for p in series] == ["ene 2027"]
    assert get_dashboard(api, range="year")["range"]["from"] == "2027-01-01"


def test_all_with_exactly_36_months_keeps_from_null(engine, login, users, fake_clock):
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    client = add_client(engine, "Antiguo")
    add_task(
        engine, title="Primera", client_id=client, assignee_id=users[DEV_EMAIL],
        start=date(2023, 12, 4), end=date(2023, 12, 6), created=local(date(2023, 12, 4)),
    )  # fmt: skip
    body = get_dashboard(api, range="all")
    assert body["range"]["from"] is None and len(body["series"]) == 36
    assert body["series"][0]["label"] == "dic 2023" and body["series"][0]["created"] == 1
    assert body["range_totals"]["created"] == 1


def test_all_starts_at_the_month_of_the_first_task_when_it_is_recent(
    engine, login, users, fake_clock
):
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    client = add_client(engine, "Solo")
    user = users[DEV_EMAIL]
    add_task(
        engine, title="Única", client_id=client, assignee_id=user, start=date(2026, 9, 14),
        end=date(2026, 9, 16), created=local(date(2026, 9, 14)),
    )  # fmt: skip
    series = get_dashboard(api, range="all")["series"]
    assert [p["label"] for p in series] == ["sep 2026", "oct 2026", "nov 2026"]
    assert [p["created"] for p in series] == [1, 0, 0]


def test_an_empty_database_gives_zeros_one_month_and_no_averages(engine, login, fake_clock):
    set_today(fake_clock, TODAY)
    body = get_dashboard(login(DEV_EMAIL), range="all")
    assert body["totals"] == dict.fromkeys(
        ("all", "scheduled", "in_progress", "paused", "testing", "delivered", "cancelled"), 0
    ) | {"overdue": 0, "active_today": 0}
    assert body["by_type"] == {"bot": 0, "migration": 0, "fix": 0}
    assert body["range_totals"] == {"delivered": 0, "cancelled": 0, "created": 0}
    assert [p["label"] for p in body["series"]] == ["nov 2026"]
    assert body["quality"] == {
        "avg_cycle_business_days": None,
        "avg_testing_business_days": None,
        "tests_passed": 0,
        "tests_failed": 0,
        "first_pass_pct": None,
    }
    assert body["by_client"] == []
    assert [g["total"] for g in body["by_user"]] == [0, 0, 0]
    assert all(g["share_pct"] == 0.0 for g in body["by_user"])
    assert (body["upcoming"], body["overdue"], body["recent"]) == ([], [], [])


def test_names_sort_without_accents_or_case_and_ties_by_name(engine, login, users, fake_clock):
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    for name, email in (
        ("ñandú", "n@empresa.co"),
        ("Álvaro", "a@empresa.co"),
        ("zoe", "z@empresa.co"),
        ("ana", "an@empresa.co"),
        ("Ángela", "ang@empresa.co"),
    ):
        add_user(engine, name, email)
    workload = get_dashboard(api)["workload"]
    assert [w["name"] for w in workload] == [
        "Álvaro",
        "ana",
        "Ángela",
        "Desarrollador 1",
        "Desarrollador 2",
        "Líder",
        "ñandú",
        "zoe",
    ]
    # Sin tareas todos empatan en 0: el orden es el mismo, por nombre.
    assert [g["name"] for g in get_dashboard(api)["by_user"]] == [w["name"] for w in workload]
    client = add_client(engine, "Z")
    add_client(engine, "A")
    for name, who in (("Zeta", "zoe"), ("Alfa", "ana")):
        add_task(
            engine, title=name, client_id=client, assignee_id=api_user_id(engine, who),
            start=date(2026, 11, 23), end=date(2026, 11, 25),
        )  # fmt: skip
    top = get_dashboard(api)["by_user"][:2]
    assert [g["name"] for g in top] == ["ana", "zoe"]  # empatan con 1: por nombre


def api_user_id(engine, name):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.models import User

    with Session(engine) as db:
        return db.scalar(select(User.id).where(User.name == name))


# --- Grupos, calidad, carga y listas -----------------------------------------------------------


def test_by_client_excludes_cancelled_and_empty_clients_and_sums_to_100(api):
    groups = get_dashboard(api)["by_client"]
    assert [g["name"] for g in groups] == ["Allianz", "Bolívar"]  # Cafam y Davivienda no salen
    allianz, bolivar = groups
    # Allianz: T01, T02, T05, T07, T09 + C01, C03, C04, C06, C07, C09, C12 (X01, cancelada, no).
    assert allianz["total"] == 12 and allianz["delivered"] == 7
    assert (allianz["in_progress"], allianz["paused"], allianz["overdue"]) == (4, 1, 1)
    assert bolivar["total"] == 9 and bolivar["delivered"] == 5
    assert (bolivar["scheduled"], bolivar["testing"], bolivar["overdue"]) == (1, 1, 1)
    assert allianz["share_pct"] == round(12 / 21 * 100, 1) == 57.1
    assert bolivar["share_pct"] == 42.9


def test_by_user_lists_every_active_developer_and_responsible_with_tasks(api, world):
    groups = get_dashboard(api)["by_user"]
    names = [g["name"] for g in groups]
    assert set(names) == {"Líder", "Desarrollador 1", "Desarrollador 2", "Álvaro Antiguo"}
    totals = [g["total"] for g in groups]
    assert totals == sorted(totals, reverse=True)
    assert sum(g["share_pct"] for g in groups) == pytest.approx(100.0, abs=0.2)
    ex = next(g for g in groups if g["name"] == "Álvaro Antiguo")
    assert ex["total"] == 1 and ex["delivered"] == 1  # su cancelada no cuenta


def test_users_without_tasks_are_listed_with_zeros(engine, login, users, fake_clock):
    set_today(fake_clock, TODAY)
    groups = get_dashboard(login(DEV_EMAIL))["by_user"]
    assert [(g["name"], g["total"], g["share_pct"]) for g in groups] == [
        ("Desarrollador 1", 0, 0.0),
        ("Desarrollador 2", 0, 0.0),
        ("Líder", 0, 0.0),
    ]


def test_clients_and_users_carry_no_emails_or_other_user_data(api):
    body = get_dashboard(api)
    for group in body["by_user"]:
        assert set(group) == {
            "id", "name", "total", "delivered", "scheduled", "in_progress", "paused",
            "testing", "overdue", "share_pct",
        }  # fmt: skip
    text = str(body)
    assert "@" not in text and "password" not in text and "is_admin" not in text


def test_quality_of_the_period(api):
    # 90d: aprobadas C01 (11-20), C02, C03, C05 (1-sep) y C12; falladas C01 (11-09).
    assert get_dashboard(api, range="90d")["quality"] == {
        # Ciclo (días hábiles de inicio a cierre): C01 9-20 nov = 9 (el 16 festivo); C02 3-10 nov
        # = 6; C03 19-26 oct = 6; C05 25-ago a 1-sep = 6; C06 24-27 ago = 4; C12 16-18 nov = 2;
        # C11 2-5 nov = 3 (el 2 festivo); entregadas con cierre del 27-ago al 24-nov: C01, C02,
        # C03, C04 (19-25 oct = 5), C05, C06, C11 y C12 (8 tareas).
        "avg_cycle_business_days": round((9 + 6 + 6 + 5 + 6 + 4 + 3 + 2) / 8, 1),
        # Pruebas: C01 (13 a 20 nov: 17,18,19,20 = 4), la fallida (5 a 9 nov: 6,9 = 2), C02 (6 a
        # 10 nov: 9,10 = 2), C03 (21 a 26 oct: 22,23,26 = 3), C05 (27-ago a 1-sep: 28,31,1 = 3) y
        # C12 (17 a 18 nov: 1).
        "avg_testing_business_days": round((4 + 2 + 2 + 3 + 3 + 1) / 6, 1),
        "tests_passed": 5,
        "tests_failed": 1,
        "first_pass_pct": round(5 / 6 * 100, 1),
    }


def test_quality_follows_the_range_and_ignores_cancelled_runs(api):
    thirty = get_dashboard(api, range="30d")["quality"]
    # 30d (desde el 26-oct): C03 (26-oct), C02, C01 (dos pruebas) y C12; la cancelada de X01 no.
    assert (thirty["tests_passed"], thirty["tests_failed"]) == (4, 1)
    everything = get_dashboard(api, range="all")["quality"]
    assert (everything["tests_passed"], everything["tests_failed"]) == (5, 2)


def test_workload_counts_in_progress_and_started_scheduled_tasks(api, world):
    workload = get_dashboard(api)["workload"]
    # Líder: T07. Desarrollador 1: T01, T02 y T03 (Programada que ya empezó). Desarrollador 2: T08
    # y T09; T05 (pausada) y T06 (en pruebas) no cuentan. El antiguo (inactivo) no aparece.
    assert [(w["name"], w["active_today"], w["limit"]) for w in workload] == [
        ("Desarrollador 1", 3, 3),
        ("Desarrollador 2", 2, 3),
        ("Líder", 1, 3),
    ]


def test_upcoming_overdue_and_recent_lists(api):
    body = get_dashboard(api)
    assert [t["title"] for t in body["upcoming"]] == ["T01", "T07", "T03", "T09"]
    assert body["upcoming"][0] == {
        "id": body["upcoming"][0]["id"],
        "title": "T01",
        "client": "Allianz",
        "assignee": "Desarrollador 1",
        "end_date": "2026-11-24",
        "status": "in_progress",
    }
    # La más atrasada primero: T08 (fin el 19) y T02 (fin el 20). Días hábiles posteriores al fin
    # hasta hoy: T08 = 20, 23, 24 = 3; T02 = 23, 24 = 2 (sábado y domingo no cuentan).
    assert [(t["title"], t["overdue_business_days"]) for t in body["overdue"]] == [
        ("T08", 3),
        ("T02", 2),
    ]
    assert body["overdue"][0]["end_date"] == "2026-11-19"
    # Las ocho últimas cerradas por fecha de cierre (más reciente primero), con su resultado.
    assert [(t["title"], t["closed_on"], t["outcome"]) for t in body["recent"]] == [
        ("C01", "2026-11-20", "delivered"),
        ("X02", "2026-11-18", "cancelled"),
        ("C12", "2026-11-18", "delivered"),
        ("X01", "2026-11-12", "cancelled"),
        ("C02", "2026-11-10", "delivered"),
        ("C11", "2026-11-05", "delivered"),
        ("X03", "2026-10-30", "cancelled"),
        ("C03", "2026-10-26", "delivered"),
    ]


def test_lists_are_capped_at_eight(engine, login, users, fake_clock):
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    client = add_client(engine, "Muchas")
    user = users[DEV_EMAIL]
    for index in range(11):
        add_task(
            engine, title=f"A{index:02d}", client_id=client, assignee_id=user,
            start=date(2026, 11, 2), end=date(2026, 11, 3),
        )  # fmt: skip
        add_task(
            engine, title=f"U{index:02d}", client_id=client, assignee_id=user,
            start=date(2026, 11, 20), end=date(2026, 12, 1),
        )  # fmt: skip
    body = get_dashboard(api)
    assert len(body["overdue"]) == len(body["upcoming"]) == 8
    assert [t["title"] for t in body["overdue"]] == [f"A{i:02d}" for i in range(8)]


def test_ties_in_the_ordering_use_the_id(api):
    body = get_dashboard(api)
    ids = [t["id"] for t in body["recent"] if t["closed_on"] == "2026-11-18"]
    assert ids == sorted(ids, reverse=True)


# --- Filtros y validación ----------------------------------------------------------------------


def test_an_unknown_developer_is_not_an_error_and_gives_zeros(api):
    body = get_dashboard(api, developer_id=987654)
    assert body["totals"]["all"] == 0 and body["by_client"] == []
    assert body["upcoming"] == [] and body["recent"] == []
    assert body["workload"] and all(w["active_today"] == 0 for w in body["workload"])


@pytest.mark.parametrize(
    "params",
    [
        {"range": "7d"},
        {"range": ""},
        {"range": "ALL"},
        {"range": "90"},
        {"developer_id": "abc"},
        {"developer_id": 0},
        {"developer_id": -3},
        {"developer_id": 2**40},
    ],
)
def test_invalid_parameters_are_422_in_spanish(api, params):
    response = api.get("/dashboard", params=params)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str) and response.json()["detail"]


def test_an_invalid_range_names_the_field_in_spanish(api):
    detail = api.get("/dashboard", params={"range": "7d"}).json()["detail"]
    assert detail == "Periodo: Valor no permitido."


def test_nul_in_the_query_is_422(api):
    assert api.get("/dashboard?range=%00").status_code == 422


def test_it_requires_a_session(anonymous):
    response = anonymous.get("/dashboard")
    assert response.status_code == 401


@pytest.mark.parametrize("email", [DEV_EMAIL, ADMIN_EMAIL])
def test_any_role_can_read_it(login, world, email):
    assert login(email).get("/dashboard").status_code == 200


def test_the_dashboard_writes_nothing(api, engine):
    """No promueve tareas Programadas aunque ya hayan empezado: lo cuenta como En desarrollo."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.models import AuditLog, Task

    with Session(engine) as db:
        before = [(t.id, t.status, t.end_date) for t in db.scalars(select(Task).order_by(Task.id))]
        audits = len(list(db.scalars(select(AuditLog))))
    get_dashboard(api)
    get_dashboard(api, range="all", developer_id=1)
    with Session(engine) as db:
        after = [(t.id, t.status, t.end_date) for t in db.scalars(select(Task).order_by(Task.id))]
        audits_after = len(list(db.scalars(select(AuditLog))))
    assert before == after
    assert audits_after == audits
    assert any(status == "scheduled" for _, status, _ in after)


# --- Consultas acotadas ------------------------------------------------------------------------


def test_the_number_of_queries_is_bounded_and_does_not_grow_with_the_tasks(
    api, engine, world, users
):
    with QueryCounter(engine) as small:
        get_dashboard(api, range="all")
    client = add_client(engine, "Masiva")
    for index in range(60):
        add_task(
            engine, title=f"M{index}", client_id=client, assignee_id=users[DEV_EMAIL],
            start=date(2026, 11, 2), end=date(2026, 11, 4), status="closed",
            closed_on=date(2026, 11, 4), outcome="delivered", created=local(date(2026, 11, 2)),
        )  # fmt: skip
    with QueryCounter(engine) as large:
        get_dashboard(api, range="all")
    assert small.count == large.count
    # Sesión (autenticación) más las agregaciones del dashboard.
    assert large.count <= 18


# --- Ciclo sin cerradas antes de iniciar y redondeo «mitad hacia arriba» --------------------------


def test_the_cycle_ignores_tasks_closed_before_they_started(engine, login, users, fake_clock):
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    client = add_client(engine, "Ciclo")
    who = users[DEV_EMAIL]
    # 17 a 18 de noviembre: 2 días hábiles; cerrada el 10 aunque iniciaba el 17: no tiene ciclo.
    add_task(
        engine, title="Normal", client_id=client, assignee_id=who, start=date(2026, 11, 17),
        end=date(2026, 11, 18), status="closed", closed_on=date(2026, 11, 18), outcome="delivered",
    )  # fmt: skip
    add_task(
        engine, title="Antes", client_id=client, assignee_id=who, start=date(2026, 11, 17),
        end=date(2026, 11, 18), status="closed", closed_on=date(2026, 11, 10), outcome="delivered",
    )  # fmt: skip
    body = get_dashboard(api)
    assert body["quality"]["avg_cycle_business_days"] == 2.0
    assert body["range_totals"]["delivered"] == 2  # sigue contando como entregada
    assert body == naive_dashboard(engine, TODAY, "90d", None)


def test_only_cancelled_or_unstarted_closures_leave_the_cycle_empty(
    engine, login, users, fake_clock
):
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    client = add_client(engine, "Ciclo vacío")
    add_task(
        engine, title="Antes", client_id=client, assignee_id=users[DEV_EMAIL],
        start=date(2026, 11, 17), end=date(2026, 11, 18), status="closed",
        closed_on=date(2026, 11, 10), outcome="delivered",
    )  # fmt: skip
    assert get_dashboard(api)["quality"]["avg_cycle_business_days"] is None


@pytest.mark.parametrize(
    ("durations", "expected"),
    [
        ((1, 2), 1.5),
        ((1, 1, 2), 1.3),  # 1.333...
        ((1, 1, 1, 2), 1.3),  # 1.25 exacto: mitad hacia arriba (round() de Python da 1.2)
        ((2, 2, 2, 3), 2.3),  # 2.25 exacto (round() de Python da 2.2)
        ((1, 3, 3, 3), 2.5),
    ],
)
def test_averages_round_half_up_to_one_decimal(
    engine, login, users, fake_clock, durations, expected
):
    """Ciclos de 1, 2 o 3 días hábiles, todos cerrados el martes 24 (hábiles: 20, 23 y 24)."""
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    client = add_client(engine, "Redondeo")
    starts = {1: date(2026, 11, 24), 2: date(2026, 11, 23), 3: date(2026, 11, 20)}
    for index, days in enumerate(durations):
        add_task(
            engine, title=f"R{index}", client_id=client, assignee_id=users[DEV_EMAIL],
            start=starts[days], end=date(2026, 11, 24), status="closed",
            closed_on=date(2026, 11, 24), outcome="delivered",
        )  # fmt: skip
    assert get_dashboard(api)["quality"]["avg_cycle_business_days"] == expected


def test_percentages_round_half_up(engine, login, users, fake_clock):
    """share_pct: 1 de 8 = 12.5, 3 de 8 = 37.5, 4 de 8 = 50.0; y first_pass_pct = 5 de 8 = 62.5."""
    set_today(fake_clock, TODAY)
    api = login(DEV_EMAIL)
    clients = [add_client(engine, name) for name in ("Uno", "Dos", "Tres")]
    for client, count in zip(clients, (1, 3, 4), strict=True):
        for index in range(count):
            add_task(
                engine, title=f"P{client}{index}", client_id=client, assignee_id=users[DEV_EMAIL],
                start=date(2026, 11, 23), end=date(2026, 11, 25),
            )  # fmt: skip
    shares = {g["name"]: g["share_pct"] for g in get_dashboard(api)["by_client"]}
    assert shares == {"Tres": 50.0, "Dos": 37.5, "Uno": 12.5}
    # 1/16 = 6.25 -> 6.3 (mitad hacia arriba; round() de Python da 6.2)
    extra = add_client(engine, "Cuatro")
    for index in range(8):
        add_task(
            engine, title=f"Q{index}", client_id=extra, assignee_id=users[DEV_EMAIL],
            start=date(2026, 11, 23), end=date(2026, 11, 25),
        )  # fmt: skip
    shares = {g["name"]: g["share_pct"] for g in get_dashboard(api)["by_client"]}
    assert shares["Uno"] == 6.3 and shares["Dos"] == 18.8 and shares["Tres"] == 25.0
