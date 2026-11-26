"""Ayudantes de las pruebas de contrato de H9 (cerradas, `GET /tasks/closed` y `GET /dashboard`).

Escritas desde `h9-contract.md`, sin mirar la implementación. Este módulo no tiene pruebas: lo
importan `test_h9_contract_closing.py`, `..._migration.py`, `..._closed_list.py` y
`..._dashboard.py`.

Contiene:

- `World`: construye datos directamente en la base (tareas, pruebas, pausas, usuarios, clientes)
  con las fechas exactas que pide cada prueba.
- `reference_dashboard`: referencia INGENUA de `GET /dashboard`. Lee las tablas, recorre todo con
  bucles de Python (sin agregaciones) y arma la respuesta que dice el contrato. Los porcentajes y
  promedios quedan SIN redondear: `diff` los compara con la tolerancia de un decimal.
- Escenario a mano (`build_hand_world`) con cifras calculadas a mano, y escenarios al azar con
  semilla (`build_random_world`).

Calendario (Colombia) que usan las pruebas, calculado a mano:

- «Hoy» de los escenarios: martes 2026-11-24. Festivos cercanos: lun 2026-10-12, lun 2026-11-02,
  lun 2026-11-16, mar 2026-12-08, vie 2026-12-25 y vie 2027-01-01.
- Semanas de lunes a domingo: la de hoy empieza el lunes 2026-11-23.
- `30d`: desde 2026-10-26 (= hoy - 29, un lunes: coincide con el inicio de la primera semana).
  `90d`: desde 2026-08-27; sus 13 semanas empiezan el lunes 2026-08-31.
"""

import json
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import holidays
from sqlalchemy import event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models import Client, Pause, Task, TestRun, User
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL

BOGOTA = ZoneInfo("America/Bogota")
TODAY = date(2026, 11, 24)
LIMIT = 3
RANGES = ("30d", "90d", "year", "all")

_CO = holidays.country_holidays("CO", years=range(1999, 2102))

DASHBOARD_KEYS = {
    "range",
    "generated_on",
    "totals",
    "by_type",
    "range_totals",
    "by_client",
    "by_user",
    "series",
    "quality",
    "workload",
    "upcoming",
    "overdue",
    "recent",
}
RANGE_KEYS = {"key", "from", "to", "granularity"}
TOTALS_KEYS = {
    "all",
    "scheduled",
    "in_progress",
    "paused",
    "testing",
    "delivered",
    "cancelled",
    "overdue",
    "active_today",
}
BY_TYPE_KEYS = {"bot", "migration", "fix"}
RANGE_TOTALS_KEYS = {"delivered", "cancelled", "created"}
GROUP_KEYS = {
    "id",
    "name",
    "total",
    "delivered",
    "scheduled",
    "in_progress",
    "paused",
    "testing",
    "overdue",
    "share_pct",
}
SERIES_KEYS = {"start", "end", "label", "delivered", "created"}
QUALITY_KEYS = {
    "avg_cycle_business_days",
    "avg_testing_business_days",
    "tests_passed",
    "tests_failed",
    "first_pass_pct",
}
WORKLOAD_KEYS = {"id", "name", "active_today", "limit"}
UPCOMING_KEYS = {"id", "title", "client", "assignee", "end_date", "status"}
OVERDUE_KEYS = {"id", "title", "client", "assignee", "end_date", "overdue_business_days"}
RECENT_KEYS = {"id", "title", "client", "assignee", "closed_on", "outcome"}

MONTH_ABBR = {
    1: "ene",
    2: "feb",
    3: "mar",
    4: "abr",
    5: "may",
    6: "jun",
    7: "jul",
    8: "ago",
    9: "sep",
    10: "oct",
    11: "nov",
    12: "dic",
}


# --- Fechas ------------------------------------------------------------------------------------


def d(text: str) -> date:
    return date.fromisoformat(text)


def utc(year: int, month: int, day: int, hour: int = 14, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def bog(day: date | str, hour: int = 10) -> datetime:
    """Una hora de Bogotá (UTC-5, sin horario de verano) como instante en UTC."""
    if isinstance(day, str):
        day = d(day)
    return datetime.combine(day, time(hour), tzinfo=BOGOTA).astimezone(UTC)


def is_business(day: date) -> bool:
    return day.weekday() < 5 and day not in _CO


def business_days(first: date, last: date) -> int:
    """Días hábiles de `first` a `last`, ambos incluidos (0 si `last < first`)."""
    total, day = 0, first
    while day <= last:
        total += is_business(day)
        day += timedelta(days=1)
    return total


def _testing_days(entered: date, resolved: date) -> int:
    """Días hábiles posteriores a `entered` hasta `resolved` inclusive."""
    return business_days(entered + timedelta(days=1), resolved)


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_label(start: date) -> str:
    return f"{start.day} {MONTH_ABBR[start.month]}"


def month_label(start: date) -> str:
    return f"{MONTH_ABBR[start.month]} {start.year}"


def month_start(year: int, month: int) -> date:
    return date(year, month, 1)


def add_months(start: date, count: int) -> date:
    index = start.year * 12 + (start.month - 1) + count
    return date(index // 12, index % 12 + 1, 1)


def month_end(start: date) -> date:
    return add_months(start, 1) - timedelta(days=1)


# --- Construcción de datos ---------------------------------------------------------------------


class World:
    """Inserta datos directamente en la base, sin pasar por la API."""

    def __init__(self, engine: Engine, password_hash: str) -> None:
        self.engine = engine
        self.password_hash = password_hash
        self.db = Session(engine, expire_on_commit=False)
        self.users: dict[str, int] = {}
        self.clients: dict[str, int] = {}
        self.tasks: dict[str, int] = {}

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    def adopt_users(self, users: dict[str, int]) -> None:
        """Los usuarios del fixture `users` (líder, desarrollador 1 y 2)."""
        self.users["L"] = users[ADMIN_EMAIL]
        self.users["D1"] = users[DEV_EMAIL]
        self.users["D2"] = users[DEV2_EMAIL]

    def user(
        self, key: str, name: str, *, admin=False, developer=True, active=True, email=None
    ) -> int:
        user = User(
            name=name,
            email=email or f"{key.lower()}@h9.empresa.co",
            password_hash=self.password_hash,
            is_admin=admin,
            is_developer=developer,
            is_active=active,
        )
        self.db.add(user)
        self.db.flush()
        self.users[key] = user.id
        return user.id

    def client(self, name: str) -> int:
        client = Client(name=name)
        self.db.add(client)
        self.db.flush()
        self.clients[name] = client.id
        return client.id

    def task(
        self,
        key: str,
        title: str,
        client: str,
        assignee: str,
        status: str,
        start: date | str,
        end: date | str | None,
        *,
        kind: str = "bot",
        category: int = 1,
        fix_days: int = 3,
        created: datetime | None = None,
        closed_on: date | str | None = None,
        outcome: str | None = None,
        priority: str = "medium",
    ) -> int:
        start, end = (d(v) if isinstance(v, str) else v for v in (start, end))
        closed_on = d(closed_on) if isinstance(closed_on, str) else closed_on
        task = Task(
            title=title,
            client_id=self.clients[client],
            assignee_id=self.users[assignee],
            created_by_id=self.users[assignee],
            type=kind,
            category=category if kind != "fix" else None,
            fix_days=fix_days if kind == "fix" else None,
            priority=priority,
            status=status,
            start_date=start,
            end_date=end,
            created_at=created or bog(start),
        )
        # Los campos de cierre existen desde la migración 0004 (contrato H9).
        task.closed_on = closed_on
        task.closed_outcome = outcome
        self.db.add(task)
        self.db.flush()
        self.tasks[key] = task.id
        return task.id

    def run(
        self,
        task: str,
        entered: date | str,
        result: str | None = None,
        resolved: date | str | None = None,
        registered_by: str | None = None,
    ) -> None:
        entered = d(entered) if isinstance(entered, str) else entered
        resolved = d(resolved) if isinstance(resolved, str) else resolved
        row: dict[str, Any] = {"task_id": self.tasks[task], "entered_on": entered}
        if result is not None:
            row.update(
                result=result,
                resolved_on=resolved,
                registered_by_id=self.users[registered_by or "L"],
                registered_at=datetime.combine(resolved, time(15), tzinfo=UTC),
            )
            if result == "failed":
                row.update(
                    correction_days=2,
                    previous_cycle={
                        "type": "bot",
                        "category": 1,
                        "fix_days": None,
                        "start_date": entered.isoformat(),
                        "end_date": entered.isoformat(),
                        "paused_business_days": 0,
                        "pauses": [],
                    },
                )
        self.db.add(TestRun(**row))
        self.db.flush()

    def pause(self, task: str, paused_on: date | str, resumed_on: date | str | None) -> None:
        paused_on = d(paused_on) if isinstance(paused_on, str) else paused_on
        resumed_on = d(resumed_on) if isinstance(resumed_on, str) else resumed_on
        self.db.add(Pause(task_id=self.tasks[task], paused_on=paused_on, resumed_on=resumed_on))
        self.db.flush()


def set_today(fake_clock, day: date | str, hour: int = 9) -> None:
    """Fija el reloj en `day` a las `hour` UTC (04:00 en Bogotá con la hora por omisión)."""
    day = d(day) if isinstance(day, str) else day
    fake_clock.current = datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC)


# --- Escenario a mano --------------------------------------------------------------------------


def build_hand_world(engine, password_hash, users) -> World:
    """El escenario de `test_h9_contract_dashboard.py`. Hoy = martes 2026-11-24.

    Usuarios: Líder (L), Desarrollador 1 (D1), Desarrollador 2 (D2), Zeta (Z, inactivo, con una
    tarea entregada), Cero (C0, desarrollador activo sin tareas) y Admin Puro (AP, líder que no
    es desarrollador, sin tareas). Clientes: Alfa, Beta, Gamma (solo una cancelada) y Delta
    (sin tareas).
    """
    world = World(engine, password_hash)
    world.adopt_users(users)
    world.user("Z", "Zeta", active=False)
    world.user("C0", "Cero")
    world.user("AP", "Admin Puro", admin=True, developer=False)
    for name in ("Alfa", "Beta", "Gamma", "Delta"):
        world.client(name)
    t = world.task
    # Programada de verdad (inicio futuro).
    t(
        "t1",
        "Alfa-prog",
        "Alfa",
        "D1",
        "scheduled",
        "2026-11-26",
        "2026-11-30",
        created=bog("2026-11-20"),
    )
    # Programada con inicio hoy sin promover (cuenta como En desarrollo). Creada el domingo 22 a
    # las 22:00 en Bogotá (= lunes 23 a las 03:00 UTC): cuenta en la semana del 16.
    t(
        "t2",
        "Beta-prog-hoy",
        "Beta",
        "L",
        "scheduled",
        "2026-11-24",
        "2026-11-26",
        created=utc(2026, 11, 23, 3),
    )
    t(
        "t3",
        "Alfa-dev-fix",
        "Alfa",
        "D1",
        "in_progress",
        "2026-11-23",
        "2026-11-25",
        kind="fix",
        fix_days=3,
        created=bog("2026-11-23"),
    )
    t(
        "t4",
        "Alfa-atrasada",
        "Alfa",
        "D1",
        "in_progress",
        "2026-11-09",
        "2026-11-13",
        created=bog("2026-11-09"),
    )
    t(
        "t5",
        "Beta-atrasada",
        "Beta",
        "D2",
        "in_progress",
        "2026-11-09",
        "2026-11-12",
        kind="migration",
        created=bog("2026-11-09"),
    )
    t("t6", "Beta-pausada", "Beta", "D2", "paused", "2026-11-10", None, created=bog("2026-11-10"))
    world.pause("t6", "2026-11-18", None)
    t(
        "t7",
        "Beta-pruebas",
        "Beta",
        "L",
        "testing",
        "2026-11-09",
        "2026-11-13",
        created=bog("2026-11-09"),
    )
    world.run("t7", "2026-11-13")
    t(
        "t8",
        "Alfa-entregada-1",
        "Alfa",
        "D1",
        "closed",
        "2026-11-03",
        "2026-11-06",
        created=bog("2026-11-03"),
        closed_on="2026-11-09",
        outcome="delivered",
    )
    world.run("t8", "2026-11-06", "passed", "2026-11-09", "D1")
    t(
        "t9",
        "Alfa-entregada-2-fix",
        "Alfa",
        "D2",
        "closed",
        "2026-11-10",
        "2026-11-13",
        kind="fix",
        fix_days=8,
        created=bog("2026-11-10"),
        closed_on="2026-11-20",
        outcome="delivered",
    )
    world.run("t9", "2026-11-11", "failed", "2026-11-12", "D2")
    world.run("t9", "2026-11-13", "passed", "2026-11-20", "D2")
    t(
        "t10",
        "Beta-entregada-3",
        "Beta",
        "L",
        "closed",
        "2026-10-05",
        "2026-10-16",
        created=bog("2026-10-05"),
        closed_on="2026-10-23",
        outcome="delivered",
    )
    world.run("t10", "2026-10-21", "passed", "2026-10-23", "L")
    t(
        "t11",
        "Gamma-cancelada",
        "Gamma",
        "D2",
        "closed",
        "2026-11-10",
        "2026-11-13",
        created=bog("2026-11-10"),
        closed_on="2026-11-18",
        outcome="cancelled",
    )
    # Creada el sábado 31 de octubre a las 23:00 en Bogotá (= domingo 1 de noviembre 04:00 UTC).
    t(
        "t12",
        "Beta-cancelada-fix",
        "Beta",
        "D1",
        "closed",
        "2026-11-03",
        "2026-11-04",
        kind="fix",
        fix_days=2,
        created=utc(2026, 11, 1, 4),
        closed_on="2026-11-05",
        outcome="cancelled",
    )
    t(
        "t13",
        "Alfa-vieja",
        "Alfa",
        "Z",
        "closed",
        "2026-02-02",
        "2026-02-27",
        created=bog("2026-02-02"),
        closed_on="2026-03-06",
        outcome="delivered",
    )
    world.run("t13", "2026-03-04", "passed", "2026-03-06", "L")
    t(
        "t14",
        "Alfa-d90",
        "Alfa",
        "L",
        "closed",
        "2026-09-28",
        "2026-09-30",
        created=bog("2026-09-28"),
        closed_on="2026-09-30",
        outcome="delivered",
    )
    t(
        "t15",
        "Beta-2025",
        "Beta",
        "D1",
        "closed",
        "2025-09-01",
        "2025-09-26",
        created=bog("2025-09-01"),
        closed_on="2025-09-26",
        outcome="delivered",
    )
    world.run("t15", "2025-09-25", "passed", "2025-09-26", "D1")
    world.close()
    return world


# --- Escenarios al azar ------------------------------------------------------------------------


def build_random_world(engine, password_hash, users, seed: int, today: date) -> World:
    """~70 tareas al azar (con semilla) alrededor de `today`.

    Ajustes para que el contrato no deje empates sin resolver: los `closed_on` son distintos
    entre sí y los `end_date` de las atrasadas también (el orden de `recent` y `overdue` no
    define desempate); el responsable inactivo solo tiene tareas entregadas; la fecha de
    creación en Bogotá es el día de inicio (o hoy si el inicio es futuro), con hora al azar, así
    que el instante UTC cae a veces en el día siguiente.
    """
    rng = random.Random(seed)  # noqa: S311 (datos de prueba, no criptografía)
    world = World(engine, password_hash)
    world.adopt_users(users)
    world.user("A", "Ana")
    world.user("Z", "Zeta", active=False)
    world.user("AP", "Admin Puro", admin=True, developer=False)
    names = ("Alfa", "Beta", "Gamma", "Delta", "Epsilon")
    for name in names:
        world.client(name)
    active = ["L", "D1", "D2", "A"]

    days_back = [today - timedelta(days=n) for n in range(0, 330)]
    closed_pool = days_back[:]
    rng.shuffle(closed_pool)
    overdue_pool = [x for x in days_back[1:130] if is_business(x)]
    rng.shuffle(overdue_pool)

    def created_at(start: date) -> datetime:
        return bog(min(start, today), rng.randrange(0, 24))

    def common() -> dict[str, Any]:
        roll = rng.random()
        kind = "fix" if roll < 0.25 else "migration" if roll < 0.5 else "bot"
        return {"kind": kind, "category": rng.randint(1, 4), "fix_days": rng.randint(1, 9)}

    plan = (
        ["scheduled_future"] * 8
        + ["scheduled_stale"] * 4
        + ["upcoming"] * 14
        + ["overdue"] * 12
        + ["paused"] * 6
        + ["testing"] * 6
        + ["delivered"] * 26
        + ["cancelled"] * 6
    )
    rng.shuffle(plan)
    for index, kind in enumerate(plan):
        key = f"r{index}"
        title = f"Tarea {index:02d} {kind}"
        client = rng.choice(names[:4]) if kind != "cancelled" else rng.choice(names)
        assignee = rng.choice(active)
        extra = common()
        if kind == "scheduled_future":
            start = today + timedelta(days=rng.randint(1, 40))
            world.task(
                key,
                title,
                client,
                assignee,
                "scheduled",
                start,
                start + timedelta(days=rng.randint(2, 20)),
                created=created_at(start),
                **extra,
            )
        elif kind == "scheduled_stale":
            start = today - timedelta(days=rng.randint(0, 10))
            end = today + timedelta(days=rng.randint(0, 15))  # sin atraso: no choca con `overdue`
            world.task(
                key,
                title,
                client,
                assignee,
                "scheduled",
                start,
                end,
                created=created_at(start),
                **extra,
            )
        elif kind == "upcoming":
            start = today - timedelta(days=rng.randint(0, 15))
            end = today + timedelta(days=rng.randint(0, 25))
            world.task(
                key,
                title,
                client,
                assignee,
                "in_progress",
                start,
                end,
                created=created_at(start),
                **extra,
            )
            if rng.random() < 0.2:
                failed_day = start - timedelta(days=rng.randint(1, 5))
                world.run(key, failed_day - timedelta(days=1), "failed", failed_day, assignee)
        elif kind == "overdue":
            end = overdue_pool.pop()
            start = end - timedelta(days=rng.randint(1, 20))
            world.task(
                key,
                title,
                client,
                assignee,
                "in_progress",
                start,
                end,
                created=created_at(start),
                **extra,
            )
        elif kind == "paused":
            start = today - timedelta(days=rng.randint(5, 60))
            world.task(
                key,
                title,
                client,
                assignee,
                "paused",
                start,
                None,
                created=created_at(start),
                **extra,
            )
            world.pause(key, start + timedelta(days=rng.randint(1, 4)), None)
        elif kind == "testing":
            start = today - timedelta(days=rng.randint(5, 40))
            end = start + timedelta(days=rng.randint(2, 15))
            world.task(
                key,
                title,
                client,
                assignee,
                "testing",
                start,
                end,
                created=created_at(start),
                **extra,
            )
            world.run(key, start + timedelta(days=rng.randint(1, 4)))
        else:
            closed = closed_pool.pop()
            start = closed - timedelta(days=rng.randint(0, 30))
            end = max(start, closed - timedelta(days=rng.randint(0, 3)))
            outcome = "delivered" if kind == "delivered" else "cancelled"
            if kind == "delivered" and rng.random() < 0.15:
                assignee = "Z"
            world.task(
                key,
                title,
                client,
                assignee,
                "closed",
                start,
                end,
                created=created_at(start),
                closed_on=closed,
                outcome=outcome,
                **extra,
            )
            if kind == "delivered" and rng.random() < 0.7:
                entered = max(start, closed - timedelta(days=rng.randint(0, 6)))
                if rng.random() < 0.3 and entered > start:
                    failed_entered = start
                    failed_resolved = start + timedelta(days=rng.randint(0, (entered - start).days))
                    world.run(key, failed_entered, "failed", failed_resolved, assignee)
                    entered = max(entered, failed_resolved)
                world.run(key, entered, "passed", closed, assignee)
            elif kind == "cancelled" and rng.random() < 0.3:
                world.run(key, start, "cancelled", max(start, closed), assignee)
    world.close()
    return world


# --- Referencia ingenua de GET /dashboard ------------------------------------------------------


def _eff(task: Task, today: date) -> str:
    """Estado efectivo: una Programada cuyo inicio ya llegó cuenta como En desarrollo."""
    if task.status == "scheduled" and task.start_date <= today:
        return "in_progress"
    return task.status


def reference_dashboard(
    engine: Engine, today: date, key: str, developer_id: int | None = None
) -> dict[str, Any]:
    """Recalcula todo desde las tablas, con bucles de Python. Pct y promedios sin redondear."""
    with Session(engine) as db:
        users = list(db.scalars(select(User).order_by(User.id)))
        clients = {c.id: c.name for c in db.scalars(select(Client))}
        tasks = list(db.scalars(select(Task).order_by(Task.id)))
        runs = list(db.scalars(select(TestRun).order_by(TestRun.id)))
    names = {u.id: u.name for u in users}
    if developer_id is not None:
        tasks = [t for t in tasks if t.assignee_id == developer_id]
        kept = {t.id for t in tasks}
        runs = [r for r in runs if r.task_id in kept]

    if key == "30d":
        start, granularity = today - timedelta(days=29), "week"
    elif key == "90d":
        start, granularity = today - timedelta(days=89), "week"
    elif key == "year":
        start, granularity = date(today.year, 1, 1), "month"
    else:
        start, granularity = None, "month"

    def created_day(task: Task) -> date:
        return task.created_at.astimezone(BOGOTA).date()

    # Periodos de la serie (decisión del coordinador: cubren `from`; en «todo» con más de 36 meses,
    # `from` pasa al primer día del primer mes mostrado).
    series, start = _reference_series(tasks, today, key, created_day, start)

    def in_range(day: date) -> bool:
        return (start is None or day >= start) and day <= today

    live = [t for t in tasks if not (t.status == "closed" and t.closed_outcome == "cancelled")]

    def count(status: str) -> int:
        return sum(1 for t in live if t.status != "closed" and _eff(t, today) == status)

    delivered = [t for t in tasks if t.status == "closed" and t.closed_outcome == "delivered"]
    cancelled = [t for t in tasks if t.status == "closed" and t.closed_outcome == "cancelled"]
    in_progress = [t for t in tasks if _eff(t, today) == "in_progress"]
    overdue_tasks = [t for t in in_progress if t.end_date is not None and t.end_date < today]
    totals = {
        "all": len(live),
        "scheduled": count("scheduled"),
        "in_progress": count("in_progress"),
        "paused": count("paused"),
        "testing": count("testing"),
        "delivered": len(delivered),
        "cancelled": len(cancelled),
        "overdue": len(overdue_tasks),
        "active_today": len(in_progress),
    }
    by_type = {
        kind: sum(
            1
            for t in live
            if t.type == kind
            and t.status != "closed"
            and _eff(t, today) in ("scheduled", "in_progress", "paused", "testing")
        )
        for kind in ("bot", "migration", "fix")
    }
    range_totals = {
        "delivered": sum(1 for t in delivered if in_range(t.closed_on)),
        "cancelled": sum(1 for t in cancelled if in_range(t.closed_on)),
        "created": sum(1 for t in tasks if in_range(created_day(t))),
    }

    def group_row(ident: int, name: str, members: list[Task], grand_total: int) -> dict[str, Any]:
        def eff_count(status: str) -> int:
            return sum(1 for t in members if t.status != "closed" and _eff(t, today) == status)

        return {
            "id": ident,
            "name": name,
            "total": len(members),
            "delivered": sum(1 for t in members if t.status == "closed"),
            "scheduled": eff_count("scheduled"),
            "in_progress": eff_count("in_progress"),
            "paused": eff_count("paused"),
            "testing": eff_count("testing"),
            "overdue": sum(1 for t in members if t in overdue_tasks),
            "share_pct": (len(members) / grand_total * 100) if grand_total else 0.0,
        }

    by_client = []
    for client_id, name in clients.items():
        members = [t for t in live if t.client_id == client_id]
        if members:
            by_client.append(group_row(client_id, name, members, len(live)))
    by_client.sort(key=lambda row: (-row["total"], row["name"]))

    assignees = {u.id for u in users if u.is_developer and u.is_active}
    assignees |= {t.assignee_id for t in live}
    by_user = [
        group_row(uid, names[uid], [t for t in live if t.assignee_id == uid], len(live))
        for uid in sorted(assignees)
    ]
    by_user.sort(key=lambda row: (-row["total"], row["name"]))

    for period in series:
        # Los conteos de cada periodo se recortan al rango [from, hoy].
        first, last = d(period["start"]), min(d(period["end"]), today)
        if start is not None:
            first = max(first, start)
        period["delivered"] = sum(1 for t in delivered if first <= t.closed_on <= last)
        period["created"] = sum(1 for t in tasks if first <= created_day(t) <= last)

    cycles = [
        business_days(t.start_date, t.closed_on)
        for t in delivered
        if in_range(t.closed_on) and t.closed_on >= t.start_date  # cerradas antes de iniciar: no
    ]
    resolved = [r for r in runs if r.result in ("passed", "failed") and in_range(r.resolved_on)]
    passed = sum(1 for r in resolved if r.result == "passed")
    failed = len(resolved) - passed
    quality = {
        "avg_cycle_business_days": (sum(cycles) / len(cycles)) if cycles else None,
        "avg_testing_business_days": (
            sum(_testing_days(r.entered_on, r.resolved_on) for r in resolved) / len(resolved)
            if resolved
            else None
        ),
        "tests_passed": passed,
        "tests_failed": failed,
        "first_pass_pct": (passed / (passed + failed) * 100) if resolved else None,
    }

    developers = sorted((u for u in users if u.is_developer and u.is_active), key=lambda u: u.name)
    workload = [
        {
            "id": u.id,
            "name": u.name,
            "active_today": sum(1 for t in in_progress if t.assignee_id == u.id),
            "limit": LIMIT,
        }
        for u in developers
    ]

    def person(task: Task) -> dict[str, Any]:
        return {
            "id": task.id,
            "title": task.title,
            "client": clients[task.client_id],
            "assignee": names[task.assignee_id],
        }

    upcoming_tasks = [t for t in in_progress if t.end_date is not None and t.end_date >= today]
    upcoming_tasks.sort(key=lambda t: (t.end_date, t.id))
    overdue_sorted = sorted(overdue_tasks, key=lambda t: (t.end_date, t.id))
    closed_tasks = sorted(
        (t for t in tasks if t.status == "closed"), key=lambda t: (t.closed_on, t.id), reverse=True
    )
    return {
        "range": {
            "key": key,
            "from": start.isoformat() if start else None,
            "to": today.isoformat(),
            "granularity": granularity,
        },
        "generated_on": today.isoformat(),
        "totals": totals,
        "by_type": by_type,
        "range_totals": range_totals,
        "by_client": by_client,
        "by_user": by_user,
        "series": series,
        "quality": quality,
        "workload": workload,
        "upcoming": [
            {**person(t), "end_date": t.end_date.isoformat(), "status": "in_progress"}
            for t in upcoming_tasks[:8]
        ],
        "overdue": [
            {
                **person(t),
                "end_date": t.end_date.isoformat(),
                "overdue_business_days": _testing_days(t.end_date, today),
            }
            for t in overdue_sorted[:8]
        ],
        "recent": [
            {**person(t), "closed_on": t.closed_on.isoformat(), "outcome": t.closed_outcome}
            for t in closed_tasks[:8]
        ],
    }


def _reference_series(
    tasks, today: date, key: str, created_day, start: date | None
) -> tuple[list[dict[str, Any]], date | None]:
    """Periodos de la serie (sin conteos) y el `from` definitivo del periodo."""
    periods: list[dict[str, Any]] = []
    if key in ("30d", "90d"):
        week = monday_of(start)
        while week <= today:
            periods.append(
                {
                    "start": week.isoformat(),
                    "end": (week + timedelta(days=6)).isoformat(),
                    "label": week_label(week),
                }
            )
            week += timedelta(days=7)
    else:
        current = month_start(today.year, today.month)
        if key == "year":
            first = month_start(today.year, 1)
        else:
            dates = [created_day(t) for t in tasks] + [t.start_date for t in tasks]
            earliest = min(dates) if dates else today
            first = month_start(earliest.year, earliest.month)
            oldest = add_months(current, -35)
            if first < oldest:
                first, start = oldest, oldest
        month = first
        while month <= current:
            periods.append(
                {
                    "start": month.isoformat(),
                    "end": month_end(month).isoformat(),
                    "label": month_label(month),
                }
            )
            month = add_months(month, 1)
    return periods, start


# --- Comparación -------------------------------------------------------------------------------


def diff(actual: Any, expected: Any, path: str = "", tol: float = 0.0501) -> list[str]:
    """Diferencias entre dos estructuras JSON. Los decimales se comparan con `tol` y la respuesta
    debe traerlos con un solo decimal; booleanos y enteros se comparan exactos.
    """
    problems: list[str] = []
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [f"{path}: se esperaba un objeto y llegó {actual!r}"]
        for missing in sorted(set(expected) - set(actual)):
            problems.append(f"{path}.{missing}: falta")
        for extra in sorted(set(actual) - set(expected)):
            problems.append(f"{path}.{extra}: sobra (valor {actual[extra]!r})")
        for name in expected:
            if name in actual:
                problems += diff(actual[name], expected[name], f"{path}.{name}", tol)
    elif isinstance(expected, list):
        if not isinstance(actual, list):
            return [f"{path}: se esperaba una lista y llegó {actual!r}"]
        if len(actual) != len(expected):
            problems.append(f"{path}: {len(actual)} elementos y se esperaban {len(expected)}")
        for index, (a, e) in enumerate(zip(actual, expected, strict=False)):
            problems += diff(a, e, f"{path}[{index}]", tol)
    elif isinstance(expected, bool) or expected is None or isinstance(expected, str):
        if actual != expected or type(actual) is not type(expected):
            problems.append(f"{path}: {actual!r} y se esperaba {expected!r}")
    elif isinstance(expected, float):
        if not isinstance(actual, int | float) or isinstance(actual, bool):
            problems.append(f"{path}: {actual!r} y se esperaba {expected!r}")
        elif abs(actual - expected) > tol:
            problems.append(f"{path}: {actual!r} y se esperaba {expected!r} (tolerancia {tol})")
        elif tol > 0.01 and round(actual, 1) != actual:
            problems.append(f"{path}: {actual!r} tiene más de un decimal")
    elif isinstance(expected, int):
        if type(actual) is not int or actual != expected:
            problems.append(f"{path}: {actual!r} y se esperaba {expected!r}")
    return problems


def assert_same(actual: Any, expected: Any, what: str = "", tol: float = 0.0501) -> None:
    problems = diff(actual, expected, what, tol)
    assert not problems, "\n".join(problems[:25]) + (
        f"\n... y {len(problems) - 25} diferencias más" if len(problems) > 25 else ""
    )


def dashboard(api, range_key: str | None = None, **params):
    if range_key is not None:
        params["range"] = range_key
    return api.get("/dashboard", params=params)


def dashboard_ok(api, range_key: str | None = None, **params):
    response = dashboard(api, range_key, **params)
    assert response.status_code == 200, response.text
    return response.json()


def assert_no_personal_data(body: Any) -> None:
    """Sin correos ni nada que se les parezca en ninguna parte de la respuesta."""
    text = json.dumps(body, ensure_ascii=False)
    assert "@" not in text, "la respuesta contiene un correo"
    for forbidden in ("email", "password", "hash", "is_admin", "is_active", "token"):
        assert forbidden not in text.lower(), forbidden


# --- Consultas ---------------------------------------------------------------------------------


@dataclass
class StatementLog:
    statements: list[str] = field(default_factory=list)

    @property
    def selects(self) -> list[str]:
        return [s for s in self.statements if s.lstrip().startswith("select")]

    @property
    def writes(self) -> list[str]:
        return [s for s in self.statements if s.lstrip().startswith(("insert", "update", "delete"))]


def record_statements(engine: Engine, call: Callable[[], Any]) -> StatementLog:
    log = StatementLog()

    def record(conn, cursor, statement, parameters, context, executemany):
        log.statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", record)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return log
