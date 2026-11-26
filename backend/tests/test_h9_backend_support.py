"""Ayudantes de las pruebas de H9 del backend: tareas insertadas a mano (con su cierre y su
`created_at`), pruebas de la tarea y una referencia ingenua del dashboard escrita desde cero.

La referencia lee las tablas y recalcula todo con bucles de Python y `workdays.is_business_day`
(no usa `services/dashboard.py` ni `count_business_days`), para comparar con la API.
"""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models import Client, Task, TestRun, User
from app.services import workdays

BOGOTA = timezone(timedelta(hours=-5))
TODAY = date(2026, 11, 24)  # martes; el reloj de las pruebas se fija a las 04:00 de Bogotá
# Instantánea de la vuelta anterior de una prueba fallida, como la guarda `services/tasks.py`.
PREVIOUS_CYCLE = {
    "type": "bot",
    "category": 1,
    "fix_days": None,
    "start_date": "2026-11-02",
    "end_date": "2026-11-04",
    "paused_business_days": 0,
    "pauses": [],
}
SHORT_MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def set_today(fake_clock, day: date) -> None:
    """Reloj a las 09:00 UTC (04:00 en Bogotá) del día."""
    fake_clock.current = datetime(day.year, day.month, day.day, 9, 0, tzinfo=UTC)


def local(day: date, hour: int = 10, minute: int = 0) -> datetime:
    """Instante a la hora de Bogotá de ese día (con zona horaria)."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=BOGOTA)


# --- Inserción directa -------------------------------------------------------------------------


def add_user(engine: Engine, name: str, email: str, *, active=True, developer=True, admin=False):
    with Session(engine, expire_on_commit=False) as db:
        user = User(
            name=name,
            email=email,
            password_hash="x",
            is_admin=admin,
            is_developer=developer,
            is_active=active,
        )
        db.add(user)
        db.commit()
        return user.id


def add_client(engine: Engine, name: str) -> int:
    with Session(engine, expire_on_commit=False) as db:
        client = Client(name=name)
        db.add(client)
        db.commit()
        return client.id


def add_task(
    engine: Engine,
    *,
    title: str,
    client_id: int,
    assignee_id: int,
    start: date,
    end: date | None,
    status: str = "in_progress",
    kind: str = "bot",
    days: int | None = None,
    closed_on: date | None = None,
    outcome: str | None = None,
    created: datetime | None = None,
) -> int:
    """Inserta una tarea tal cual (sin pasar por los servicios). `days` es la categoría de una
    tarea o los días de un Fix.
    """
    with Session(engine, expire_on_commit=False) as db:
        task = Task(
            title=title,
            client_id=client_id,
            assignee_id=assignee_id,
            created_by_id=assignee_id,
            type=kind,
            category=(days or 1) if kind != "fix" else None,
            fix_days=(days or 2) if kind == "fix" else None,
            status=status,
            start_date=start,
            end_date=end,
            closed_on=closed_on,
            closed_outcome=outcome,
            created_at=created or local(start, 9),
        )
        db.add(task)
        db.commit()
        return task.id


def add_run(
    engine: Engine,
    task_id: int,
    entered_on: date,
    result: str | None,
    resolved_on: date | None,
    user_id: int | None,
) -> None:
    """Inserta una prueba: abierta (`result=None`), aprobada, fallida o cancelada."""
    with Session(engine, expire_on_commit=False) as db:
        db.add(
            TestRun(
                task_id=task_id,
                entered_on=entered_on,
                result=result,
                registered_by_id=user_id if result else None,
                registered_at=datetime(2026, 11, 20, 14, 0, tzinfo=UTC) if result else None,
                resolved_on=resolved_on,
                correction_days=2 if result == "failed" else None,
                previous_cycle=PREVIOUS_CYCLE if result == "failed" else None,
            )
        )
        db.commit()


class QueryCounter:
    """Cuenta los SELECT que se ejecutan contra el motor mientras se usa como contexto."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.count = 0

    def _on_execute(self, conn, cursor, statement, parameters, context, executemany):  # noqa: ARG002
        if statement.lstrip().upper().startswith("SELECT"):
            self.count += 1

    def __enter__(self) -> QueryCounter:
        event.listen(self.engine, "before_cursor_execute", self._on_execute)
        return self

    def __exit__(self, *exc: object) -> None:
        event.remove(self.engine, "before_cursor_execute", self._on_execute)


# --- Referencia ingenua del dashboard ----------------------------------------------------------


def business_days_naive(first: date, last: date) -> int:
    """Días hábiles de [first, last], contados uno por uno."""
    count = 0
    day = first
    while day <= last:
        if workdays.is_business_day(day):
            count += 1
        day += timedelta(days=1)
    return count


def _name_key(name: str) -> tuple[str, str]:
    import unicodedata

    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return (plain.casefold(), name)


def half_up(numerator: int, denominator: int) -> float:
    """`numerator / denominator` a 1 decimal, «mitad hacia arriba» (con fracciones exactas)."""
    from fractions import Fraction

    tenths = Fraction(numerator, denominator) * 10 + Fraction(1, 2)
    return (tenths.numerator // tenths.denominator) / 10


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _month_first(day: date) -> date:
    return day.replace(day=1)


def _add_months(first: date, months: int) -> date:
    month_index = first.year * 12 + first.month - 1 + months
    return date(month_index // 12, month_index % 12 + 1, 1)


def naive_dashboard(
    engine: Engine, today: date, range_key: str, developer_id: int | None
) -> dict[str, Any]:
    """Lo que debe devolver `GET /dashboard`, recalculado desde las tablas."""
    with Session(engine) as db:
        clients = {c.id: c.name for c in db.scalars(select(Client))}
        users = {u.id: u for u in db.scalars(select(User))}
        all_tasks = list(db.scalars(select(Task)))
        all_runs = list(db.scalars(select(TestRun)))
    tasks = [t for t in all_tasks if developer_id is None or t.assignee_id == developer_id]
    by_id = {t.id: t for t in tasks}
    runs = [r for r in all_runs if r.task_id in by_id]

    def state(t: Task) -> str:
        """delivered, cancelled, scheduled, in_progress, paused o testing."""
        if t.status == "closed":
            return t.closed_outcome or "?"
        if t.status == "scheduled" and t.start_date <= today:
            return "in_progress"
        return t.status

    def created_day(t: Task) -> date:
        return t.created_at.astimezone(BOGOTA).date()

    start: date | None = {
        "30d": today - timedelta(days=29),
        "90d": today - timedelta(days=89),
        "year": date(today.year, 1, 1),
        "all": None,
    }[range_key]
    if range_key == "all":
        firsts = [created_day(t) for t in tasks] + [
            t.closed_on for t in tasks if t.closed_on is not None
        ]
        first_month = _month_first(min(firsts)) if firsts else _month_first(today)
        oldest = _add_months(_month_first(today), -35)
        if first_month < oldest:  # más de 36 meses: el periodo arranca en el primer mes mostrado
            first_month, start = oldest, oldest
    elif range_key == "year":
        first_month = date(today.year, 1, 1)

    def in_range(day: date) -> bool:
        return day <= today and (start is None or day >= start)

    counted = [t for t in tasks if state(t) != "cancelled"]
    totals = {
        "all": len(counted),
        "scheduled": sum(1 for t in tasks if state(t) == "scheduled"),
        "in_progress": sum(1 for t in tasks if state(t) == "in_progress"),
        "paused": sum(1 for t in tasks if state(t) == "paused"),
        "testing": sum(1 for t in tasks if state(t) == "testing"),
        "delivered": sum(1 for t in tasks if state(t) == "delivered"),
        "cancelled": sum(1 for t in tasks if state(t) == "cancelled"),
        "overdue": sum(
            1 for t in tasks if state(t) == "in_progress" and t.end_date and t.end_date < today
        ),
        "active_today": sum(1 for t in tasks if state(t) == "in_progress"),
    }
    by_type = {
        kind: sum(
            1
            for t in tasks
            if t.type == kind and state(t) in ("scheduled", "in_progress", "paused", "testing")
        )
        for kind in ("bot", "migration", "fix")
    }
    range_totals = {
        "delivered": sum(1 for t in tasks if state(t) == "delivered" and in_range(t.closed_on)),
        "cancelled": sum(1 for t in tasks if state(t) == "cancelled" and in_range(t.closed_on)),
        "created": sum(1 for t in tasks if in_range(created_day(t))),
    }

    def group_row(group_id: int, name: str, group_tasks: list[Task]) -> dict[str, Any]:
        row = {
            "id": group_id,
            "name": name,
            "total": sum(1 for t in group_tasks if state(t) != "cancelled"),
            "delivered": sum(1 for t in group_tasks if state(t) == "delivered"),
            "scheduled": sum(1 for t in group_tasks if state(t) == "scheduled"),
            "in_progress": sum(1 for t in group_tasks if state(t) == "in_progress"),
            "paused": sum(1 for t in group_tasks if state(t) == "paused"),
            "testing": sum(1 for t in group_tasks if state(t) == "testing"),
            "overdue": sum(
                1
                for t in group_tasks
                if state(t) == "in_progress" and t.end_date and t.end_date < today
            ),
        }
        return row

    def finish(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grand = sum(row["total"] for row in rows)
        for row in rows:
            row["share_pct"] = half_up(row["total"] * 100, grand) if grand else 0.0
        rows.sort(key=lambda r: (-r["total"], *_name_key(r["name"]), r["id"]))
        return rows

    by_client_tasks: dict[int, list[Task]] = defaultdict(list)
    by_user_tasks: dict[int, list[Task]] = defaultdict(list)
    for t in tasks:
        by_client_tasks[t.client_id].append(t)
        by_user_tasks[t.assignee_id].append(t)
    by_client = [
        group_row(cid, clients[cid], group)
        for cid, group in by_client_tasks.items()
        if group_row(cid, clients[cid], group)["total"] > 0
    ]
    developers = [u for u in users.values() if u.is_developer and u.is_active]
    user_rows = {}
    for uid, group in by_user_tasks.items():
        row = group_row(uid, users[uid].name, group)
        if row["total"] > 0:
            user_rows[uid] = row
    for dev in developers:
        user_rows.setdefault(dev.id, group_row(dev.id, dev.name, by_user_tasks.get(dev.id, [])))

    # Periodos de la serie: semanas desde la que contiene `from` hasta la de hoy, o meses.
    periods: list[tuple[date, date, str]] = []
    if range_key in ("30d", "90d"):
        week = start - timedelta(days=start.weekday())
        while week <= today:
            periods.append(
                (week, week + timedelta(days=6), f"{week.day} {SHORT_MONTHS[week.month - 1]}")
            )
            week += timedelta(days=7)
    else:
        month = first_month
        while month <= _month_first(today):
            last = _add_months(month, 1) - timedelta(days=1)
            periods.append((month, last, f"{SHORT_MONTHS[month.month - 1]} {month.year}"))
            month = _add_months(month, 1)
    # Los conteos de cada periodo se recortan al rango [from, hoy].
    series = []
    for first, last, label in periods:
        lo = max(first, start) if start is not None else first
        hi = min(last, today)
        series.append(
            {
                "start": _iso(first),
                "end": _iso(last),
                "label": label,
                "delivered": sum(
                    1 for t in tasks if state(t) == "delivered" and lo <= t.closed_on <= hi
                ),
                "created": sum(1 for t in tasks if lo <= created_day(t) <= hi),
            }
        )

    # Calidad.
    delivered_here = [t for t in tasks if state(t) == "delivered" and in_range(t.closed_on)]
    cycles = [
        business_days_naive(t.start_date, t.closed_on)
        for t in delivered_here
        if t.closed_on >= t.start_date  # las cerradas antes de iniciar no tienen ciclo
    ]
    resolved = [
        r
        for r in runs
        if r.result in ("passed", "failed") and r.resolved_on and in_range(r.resolved_on)
    ]
    testing_days = []
    for r in resolved:
        # Días hábiles posteriores al ingreso hasta la fecha del resultado, ésta incluida.
        testing_days.append(business_days_naive(r.entered_on + timedelta(days=1), r.resolved_on))
    passed = sum(1 for r in resolved if r.result == "passed")
    failed = sum(1 for r in resolved if r.result == "failed")
    quality = {
        "avg_cycle_business_days": half_up(sum(cycles), len(cycles)) if cycles else None,
        "avg_testing_business_days": (
            half_up(sum(testing_days), len(testing_days)) if testing_days else None
        ),
        "tests_passed": passed,
        "tests_failed": failed,
        "first_pass_pct": half_up(passed * 100, passed + failed) if passed + failed else None,
    }

    workload = [
        {
            "id": dev.id,
            "name": dev.name,
            "active_today": sum(
                1 for t in by_user_tasks.get(dev.id, []) if state(t) == "in_progress"
            ),
            "limit": 3,
        }
        for dev in sorted(developers, key=lambda u: (*_name_key(u.name), u.id))
    ]

    def names(t: Task) -> dict[str, Any]:
        return {"id": t.id, "title": t.title, "client": clients[t.client_id]}

    running = [t for t in tasks if state(t) == "in_progress" and t.end_date]
    upcoming = [
        {
            **names(t),
            "assignee": users[t.assignee_id].name,
            "end_date": _iso(t.end_date),
            "status": "in_progress",
        }
        for t in sorted(
            (t for t in running if t.end_date >= today), key=lambda t: (t.end_date, t.id)
        )
    ][:8]
    overdue = [
        {
            **names(t),
            "assignee": users[t.assignee_id].name,
            "end_date": _iso(t.end_date),
            "overdue_business_days": business_days_naive(t.end_date + timedelta(days=1), today),
        }
        for t in sorted(
            (t for t in running if t.end_date < today), key=lambda t: (t.end_date, t.id)
        )
    ][:8]
    recent = [
        {
            **names(t),
            "assignee": users[t.assignee_id].name,
            "closed_on": _iso(t.closed_on),
            "outcome": t.closed_outcome,
        }
        for t in sorted(
            (t for t in tasks if t.status == "closed"),
            key=lambda t: (t.closed_on, t.id),
            reverse=True,
        )
    ][:8]

    return {
        "range": {
            "key": range_key,
            "from": _iso(start),
            "to": _iso(today),
            "granularity": "week" if range_key in ("30d", "90d") else "month",
        },
        "generated_on": _iso(today),
        "totals": totals,
        "by_type": by_type,
        "range_totals": range_totals,
        "by_client": finish(by_client),
        "by_user": finish(list(user_rows.values())),
        "series": series,
        "quality": quality,
        "workload": workload,
        "upcoming": upcoming,
        "overdue": overdue,
        "recent": recent,
    }


# --- Escenario del dashboard -------------------------------------------------------------------


def build_world(engine: Engine, users: dict[str, int]) -> dict[str, int]:
    """Clientes, personas y tareas del escenario. Devuelve los ids por nombre.

    `users` son el líder (`lider@empresa.co`), el desarrollador 1 y el 2 de `tests/conftest.py`.
    Cada tarea lleva una fecha de creación a la hora de Bogotá; las hay en los bordes de los
    periodos (domingo 23:30, lunes 00:30) y fuera de los tres años de la serie «todo».
    """
    lead, d1, d2 = users["lider@empresa.co"], users["dev1@empresa.co"], users["dev2@empresa.co"]
    ex = add_user(engine, "Álvaro Antiguo", "ex@empresa.co", active=False)
    ids: dict[str, int] = {"lead": lead, "d1": d1, "d2": d2, "ex": ex}
    alli = ids["allianz"] = add_client(engine, "Allianz")
    boli = ids["bolivar"] = add_client(engine, "Bolívar")
    ids["cafam"] = add_client(engine, "Cafam")  # sin tareas
    davi = ids["davivienda"] = add_client(engine, "Davivienda")  # solo canceladas
    D = date

    def task(key: str, **kwargs: Any) -> None:
        ids[key] = add_task(engine, title=key, **kwargs)

    # Abiertas.
    task("T01", client_id=alli, assignee_id=d1, start=D(2026, 11, 17), end=D(2026, 11, 24), days=2)
    task("T02", client_id=alli, assignee_id=d1, start=D(2026, 11, 9), end=D(2026, 11, 20), days=3)
    task(
        "T03", client_id=boli, assignee_id=d1, start=D(2026, 11, 23), end=D(2026, 11, 25),
        status="scheduled", created=local(D(2026, 11, 20)),
    )  # fmt: skip
    task(
        "T04", client_id=boli, assignee_id=d1, start=D(2026, 12, 1), end=D(2026, 12, 3),
        status="scheduled", created=local(D(2026, 11, 24), 8),
    )  # fmt: skip
    task(
        "T05", client_id=alli, assignee_id=d2, start=D(2026, 11, 10), end=None,
        status="paused", days=2,
    )  # fmt: skip
    task(
        "T06", client_id=boli, assignee_id=d2, start=D(2026, 11, 3), end=D(2026, 11, 5),
        status="testing",
    )  # fmt: skip
    add_run(engine, ids["T06"], D(2026, 11, 6), None, None, None)
    task(
        "T07", client_id=alli, assignee_id=lead, start=D(2026, 11, 23), end=D(2026, 11, 24),
        kind="fix", days=2, created=local(D(2026, 11, 22), 23, 30),
    )  # fmt: skip
    task(
        "T08", client_id=boli, assignee_id=d2, start=D(2026, 11, 17), end=D(2026, 11, 19),
        kind="migration",
    )  # fmt: skip
    task(
        "T09", client_id=alli, assignee_id=d2, start=D(2026, 11, 24), end=D(2026, 11, 26),
        status="scheduled", created=local(D(2026, 11, 24), 0, 30),
    )  # fmt: skip
    # Entregadas.
    for key, client, who, start, end, closed, kind, created in (
        ("C01", alli, d1, D(2026, 11, 9), D(2026, 11, 13), D(2026, 11, 20), "bot", None),
        ("C02", boli, d2, D(2026, 11, 3), D(2026, 11, 5), D(2026, 11, 10), "bot", None),
        ("C03", alli, d1, D(2026, 10, 19), D(2026, 10, 21), D(2026, 10, 26), "bot", None),
        ("C04", alli, lead, D(2026, 10, 19), D(2026, 10, 21), D(2026, 10, 25), "bot", None),
        ("C05", boli, d1, D(2026, 8, 25), D(2026, 8, 27), D(2026, 9, 1), "bot", None),
        ("C06", alli, d2, D(2026, 8, 24), D(2026, 8, 26), D(2026, 8, 27), "bot", None),
        ("C07", alli, d2, D(2026, 8, 20), D(2026, 8, 24), D(2026, 8, 26), "bot", None),
        ("C08", boli, lead, D(2026, 3, 9), D(2026, 3, 11), D(2026, 3, 15), "bot", None),
        ("C09", alli, d1, D(2025, 12, 15), D(2025, 12, 17), D(2025, 12, 20), "bot", None),
        (
            "C10", boli, d2, D(2023, 5, 1), D(2023, 5, 3), D(2023, 5, 10), "bot",
            local(D(2023, 5, 1), 8),
        ),
        ("C11", boli, ex, D(2026, 11, 2), D(2026, 11, 4), D(2026, 11, 5), "bot", None),
        ("C12", alli, lead, D(2026, 11, 16), D(2026, 11, 18), D(2026, 11, 18), "fix", None),
    ):  # fmt: skip
        task(
            key, client_id=client, assignee_id=who, start=start, end=end, status="closed",
            closed_on=closed, outcome="delivered", kind=kind, days=2, created=created,
        )  # fmt: skip
    # Canceladas (no cuentan en ningún total).
    task(
        "X01", client_id=alli, assignee_id=d1, start=D(2026, 11, 9), end=D(2026, 11, 11),
        status="closed", closed_on=D(2026, 11, 12), outcome="cancelled",
    )  # fmt: skip
    task(
        "X02", client_id=davi, assignee_id=d2, start=D(2026, 11, 10), end=D(2026, 11, 12),
        status="closed", closed_on=D(2026, 11, 18), outcome="cancelled",
    )  # fmt: skip
    task(
        "X03", client_id=davi, assignee_id=ex, start=D(2026, 10, 27), end=D(2026, 10, 29),
        status="closed", closed_on=D(2026, 10, 30), outcome="cancelled",
    )  # fmt: skip

    # Pruebas: C01 falló una vez antes de aprobar; C02, C03 y C05 aprobaron a la primera; C07 fuera
    # del periodo de 90 días; una cancelada que no cuenta.
    add_run(engine, ids["C01"], D(2026, 11, 5), "failed", D(2026, 11, 9), d1)
    add_run(engine, ids["C01"], D(2026, 11, 13), "passed", D(2026, 11, 20), d1)
    add_run(engine, ids["C02"], D(2026, 11, 6), "passed", D(2026, 11, 10), d2)
    add_run(engine, ids["C03"], D(2026, 10, 21), "passed", D(2026, 10, 26), d1)
    add_run(engine, ids["C05"], D(2026, 8, 27), "passed", D(2026, 9, 1), d1)
    add_run(engine, ids["C07"], D(2026, 8, 24), "failed", D(2026, 8, 26), d2)
    add_run(engine, ids["C12"], D(2026, 11, 17), "passed", D(2026, 11, 18), lead)
    add_run(engine, ids["X01"], D(2026, 11, 11), "cancelled", D(2026, 11, 12), lead)
    return ids
