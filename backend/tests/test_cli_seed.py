"""Datos de demostración (`python -m app.cli seed-demo`): solo para desarrollo."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.config import settings
from app.models import Client, Task, TestRun, User


@pytest.fixture
def empty_db(engine, monkeypatch):
    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    return engine


def _count(engine, model):
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model))


def test_seed_demo_creates_users_clients_and_tasks(empty_db, capsys):
    assert cli.main(["seed-demo"]) == 0
    output = capsys.readouterr().out
    assert "lider@demo.co" in output and cli.DEMO_PASSWORD in output
    assert _count(empty_db, User) == 4
    assert _count(empty_db, Client) == 3
    # 13 tareas de hoy y 16 cerradas del historial.
    assert _count(empty_db, Task) == 29
    with Session(empty_db) as db:
        assert (
            db.scalar(select(func.count()).select_from(Task).where(Task.status != "closed")) == 13
        )
    with Session(empty_db) as db:
        leader = db.scalar(select(User).where(User.email == "lider@demo.co"))
        ana = db.scalar(select(User).where(User.email == "ana@demo.co"))
        assert leader.is_admin and leader.is_developer
        assert ana.is_developer and not ana.is_admin


def test_seed_demo_refuses_a_database_that_already_has_users(empty_db, capsys):
    assert cli.main(["seed-demo"]) == 0
    capsys.readouterr()
    assert cli.main(["seed-demo"]) == 1
    assert "ya tiene usuarios" in capsys.readouterr().err
    assert _count(empty_db, User) == 4


def test_seed_demo_refuses_to_run_in_production(empty_db, monkeypatch, capsys):
    monkeypatch.setattr(settings, "app_env", "production")
    assert cli.main(["seed-demo"]) == 1
    assert "producción" in capsys.readouterr().err
    assert _count(empty_db, User) == 0


def test_demo_users_can_log_in_and_see_the_tasks(empty_db, new_client):
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    response = client.post(
        "/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD}
    )
    assert response.status_code == 200
    assert len(client.get("/tasks").json()) == 13


def test_demo_developer_is_at_the_limit_so_a_fourth_task_is_rejected(empty_db, new_client):
    """Ana queda con 3 tareas simultáneas: sirve para ver el 409 del límite."""
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    response = client.post(
        "/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD}
    )
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    with Session(empty_db) as db:
        ana = db.scalar(select(User).where(User.email == "ana@demo.co"))
        beta = db.scalar(select(Client).where(Client.name == "Cliente Beta"))
        ana_id, beta_id = ana.id, beta.id
    conflict = client.post(
        "/tasks",
        json={
            "title": "Una más",
            "client_id": beta_id,
            "assignee_id": ana_id,
            "type": "bot",
            "category": 1,
            "start_date": "2026-11-18",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["conflict_day"] == "2026-11-18"


def test_demo_tasks_show_a_closed_pause_and_an_open_pause(empty_db, new_client):
    """Carla pausó y retomó; Bruno sigue pausado. Se ven con los días hábiles pausados."""
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    response = client.post(
        "/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD}
    )
    assert response.status_code == 200
    by_title = {t["title"]: t for t in client.get("/tasks").json()}

    carla = by_title["Bot de nómina"]
    assert carla["status"] == "in_progress"
    assert [(p["paused_on"], p["resumed_on"]) for p in carla["pauses"]] == [
        ("2026-11-12", "2026-11-16")
    ]
    # Jueves y viernes pausados; el sábado y el domingo no cuentan.
    assert carla["paused_business_days"] == 2
    assert carla["end_date"] == "2026-11-24"

    bruno = by_title["Bot de reportes"]
    assert bruno["status"] == "paused" and bruno["end_date"] is None
    assert [(p["paused_on"], p["resumed_on"]) for p in bruno["pauses"]] == [("2026-11-11", None)]
    # Miércoles, jueves y viernes; el lunes 16 es festivo.
    assert bruno["paused_business_days"] == 3

    assert all(t["paused_business_days"] == 0 for t in by_title.values() if not t["pauses"])


def test_demo_has_an_overdue_task_and_the_gantt_shows_the_whole_story(empty_db, new_client):
    """Tres simultáneas (Ana), una atrasada, una pausa abierta, una cerrada, un Fix y el festivo."""
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    client.post("/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD})
    by_title = {t["title"]: t for t in client.get("/tasks").json()}

    late = by_title["Bot de cobranzas"]
    assert late["status"] == "in_progress" and late["is_overdue"] is True
    assert late["assignee"]["name"] == "Carla Desarrolladora"
    assert late["client"]["name"] == "Cliente Gamma"
    assert (late["category"], late["start_date"], late["end_date"]) == (
        1,
        "2026-11-09",
        "2026-11-11",
    )

    # Sin `from` el Gantt empieza el lunes de la semana anterior (2026-11-09).
    gantt = client.get("/gantt").json()
    assert gantt["range"]["from"] == "2026-11-09"
    assert gantt["navigation"]["today"] == "2026-11-09"
    rows = {row["developer"]["name"]: row for row in gantt["rows"]}
    assert rows["Ana Desarrolladora"]["lanes"] == 3
    assert any(day["holiday"] for day in gantt["days"])

    def segments(title):
        task = next(t for r in gantt["rows"] for t in r["tasks"] if t["title"] == title)
        return [(s["kind"], s["from"], s["to"]) for s in task["segments"]]

    # La atrasada: su trabajo y luego el tramo atrasado hasta hoy.
    assert segments("Bot de cobranzas") == [
        ("work", "2026-11-09", "2026-11-11"),
        ("overdue", "2026-11-12", "2026-11-16"),
    ]
    # La pausa cerrada de Carla y la abierta de Bruno quedan dibujadas completas en el rango.
    assert ("pause", "2026-11-12", "2026-11-15") in segments("Bot de nómina")
    assert segments("Bot de reportes")[-1] == ("pause", "2026-11-11", "2026-11-16")
    kinds = {
        seg["kind"] for row in gantt["rows"] for task in row["tasks"] for seg in task["segments"]
    }
    assert kinds == {"work", "pause", "overdue"}


def test_demo_testing_board_shows_three_bots_with_4_2_and_0_business_days(empty_db, new_client):
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    client.post("/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD})
    board = client.get("/testing").json()
    # Con el reloj de pruebas (lunes festivo 2026-11-16): hace 4, 2 y 0 días hábiles.
    assert [
        (i["task"]["title"], i["entered_on"], i["business_days_in_testing"]) for i in board
    ] == [
        ("Bot G", "2026-11-09", 4),
        ("Bot H", "2026-11-11", 2),
        ("Bot I", "2026-11-13", 0),
    ]
    assert [i["task"]["assignee"]["name"] for i in board] == [
        "Ana Desarrolladora",
        "Bruno Desarrollador",
        "Carla Desarrolladora",
    ]
    assert all(i["task"]["status"] == "testing" for i in board)
    assert all(len(i["task"]["tests"]) == 1 for i in board)
    # En pruebas salen del Gantt y no estorban el límite de nadie.
    gantt = client.get("/gantt").json()
    shown = {t["title"] for row in gantt["rows"] for t in row["tasks"]}
    assert not shown & {"Bot G", "Bot H", "Bot I"}


# --- Historial cerrado (H9) --------------------------------------------------------------------


def _closed_history(engine):
    with Session(engine) as db:
        return list(db.scalars(select(Task).where(Task.status == "closed").order_by(Task.id)))


def test_demo_has_a_closed_history_that_the_gantt_and_the_task_list_do_not_show(
    empty_db, new_client
):
    assert cli.main(["seed-demo"]) == 0
    history = _closed_history(empty_db)
    assert len(history) == 16
    assert sum(t.closed_outcome == "cancelled" for t in history) == 2
    assert sum(t.closed_outcome == "delivered" for t in history) == 14
    # Repartidas entre los tres clientes y los cuatro usuarios, con distintos días de cierre.
    assert len({t.client_id for t in history}) == 3
    assert len({t.assignee_id for t in history}) == 4
    assert len({t.closed_on for t in history}) >= 10
    today = date(2026, 11, 16)  # reloj de las pruebas
    assert all(t.closed_on <= today for t in history)
    assert min(t.closed_on for t in history) >= date(2026, 8, 1)  # unas diez semanas

    client = new_client()
    client.post("/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD})
    assert len(client.get("/tasks").json()) == 13  # las cerradas no se listan
    gantt = client.get("/gantt").json()
    shown = {t["title"] for row in gantt["rows"] for t in row["tasks"]}
    assert not shown & {t.title for t in history}
    assert len(client.get("/testing").json()) == 3
    page = client.get("/tasks/closed").json()
    assert page["total"] == 16 and len(page["facets"]["clients"]) == 3
    assert len(page["facets"]["assignees"]) == 4


def test_demo_history_has_a_failed_test_with_its_correction_and_first_time_approvals(empty_db):
    assert cli.main(["seed-demo"]) == 0
    with Session(empty_db) as db:
        closed_ids = [t.id for t in _closed_history(empty_db) if t.closed_outcome == "delivered"]
        runs = list(db.scalars(select(TestRun).where(TestRun.task_id.in_(closed_ids))))
        failed_tasks = {r.task_id for r in runs if r.result == "failed"}
        first_time = {r.task_id for r in runs if r.result == "passed"} - failed_tasks
        assert len(failed_tasks) == 2  # fallaron una vez y luego aprobaron
        assert len(first_time) >= 8
        for task_id in failed_tasks:
            task = db.get(Task, task_id)
            assert task.type == "fix" and task.closed_outcome == "delivered"
        cancelled = [t for t in _closed_history(empty_db) if t.closed_outcome == "cancelled"]
        assert all(
            not list(db.scalars(select(TestRun).where(TestRun.task_id == t.id))) for t in cancelled
        )


def test_demo_history_created_at_follows_the_start_day(empty_db):
    assert cli.main(["seed-demo"]) == 0
    for task in _closed_history(empty_db):
        created = task.created_at.astimezone(cli.clock.BUSINESS_TZ).date()
        assert created == task.start_date or task.type == "fix", task.title
    # Y las tareas de hoy conservan su fecha de creación real (el reloj de las pruebas).
    with Session(empty_db) as db:
        current = list(db.scalars(select(Task).where(Task.status != "closed")))
    assert all(t.created_at == datetime(2026, 11, 16, 9, 0, tzinfo=UTC) for t in current)


def test_demo_dashboard_has_life(empty_db, new_client):
    assert cli.main(["seed-demo"]) == 0
    client = new_client()
    client.post("/auth/login", json={"email": "lider@demo.co", "password": cli.DEMO_PASSWORD})
    body = client.get("/dashboard", params={"range": "90d"}).json()
    assert body["totals"]["delivered"] == 14 and body["totals"]["cancelled"] == 2
    assert body["totals"]["testing"] == 3
    assert body["totals"]["overdue"] >= 1
    assert body["totals"]["all"] == 13 + 14
    assert sum(1 for p in body["series"] if p["delivered"]) >= 5  # entregas repartidas
    assert body["quality"]["tests_failed"] >= 2 and body["quality"]["first_pass_pct"] is not None
    assert len(body["by_client"]) == 3 and len(body["by_user"]) == 4
    assert body["recent"] and body["recent"][0]["closed_on"] <= "2026-11-16"


@pytest.mark.parametrize(
    "today",
    [
        date(2026, 11, 16),  # lunes festivo
        date(2026, 11, 21),  # sábado
        date(2026, 11, 22),  # domingo
        date(2026, 11, 24),  # martes
        date(2026, 12, 8),  # martes festivo
        date(2027, 1, 1),  # viernes festivo, otro año
    ],
)
def test_demo_history_works_whatever_day_it_is_loaded(empty_db, fake_clock, today):
    fake_clock.current = datetime(today.year, today.month, today.day, 9, 0, tzinfo=UTC)
    assert cli.main(["seed-demo"]) == 0
    history = _closed_history(empty_db)
    assert len(history) == 16
    assert all(t.closed_on <= today for t in history)
    assert all(t.closed_on >= t.start_date or t.closed_outcome == "cancelled" for t in history)
    assert _count(empty_db, Task) == 29


def test_demo_has_an_open_and_a_closed_migration_and_no_old_task_type(empty_db):
    assert cli.main(["seed-demo"]) == 0
    with Session(empty_db) as db:
        types = set(db.scalars(select(Task.type)))
        assert types == {"bot", "migration", "fix"}
        opened = db.scalars(
            select(Task).where(Task.type == "migration", Task.status != "closed")
        ).all()
        closed = db.scalars(
            select(Task).where(Task.type == "migration", Task.status == "closed")
        ).all()
        assert len(opened) >= 1 and all(t.category is not None for t in opened)
        assert len(closed) >= 1 and all(t.closed_outcome == "delivered" for t in closed)
