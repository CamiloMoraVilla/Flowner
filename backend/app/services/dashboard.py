"""Cifras del dashboard. Solo lectura: no escribe nada ni promueve tareas.

Todo se calcula con agregaciones SQL (el número de consultas no depende de cuántas tareas haya) y
las fechas, semanas y periodos se calculan solo aquí, con `clock.today()` (Bogotá) y el calendario
laboral de `workdays`. El frontend solo muestra lo que recibe.

Estado efectivo: una tarea Programada cuyo inicio ya llegó cuenta como En desarrollo en todas las
cifras (como hace el resto de la app, que la promueve al consultar). Las tareas canceladas no
cuentan en ningún total de tareas ni de entregas. `by_type` cuenta solo las abiertas por tipo.

Periodo y serie (la serie siempre cuadra con `range_totals`):

- `30d` y `90d`: `from` = hoy - 29 / - 89 días. Los periodos son semanas de lunes a domingo, desde
  la semana que contiene `from` hasta la de hoy (5 o 6 semanas en `30d`, 13 o 14 en `90d`). Cada
  periodo conserva sus fechas completas, pero sus conteos se recortan a [`from`, hoy]: la primera
  semana puede ser parcial y la última no cuenta días futuros.
- `year`: `from` = 1 de enero del año en curso; un mes por cada mes desde enero hasta el actual
  (de 1 a 12 periodos).
- `all`: un mes por cada mes desde el de la primera tarea (el más antiguo entre `created_at` en
  Bogotá y `closed_on`) hasta el actual, como máximo `MAX_MONTHS`. Con más meses, `from` pasa a ser
  el primer día del primer mes mostrado y todo lo del periodo (`range_totals`, calidad) se calcula
  con ese mismo `from`; si no, `from` es `null`.
- Por eso la suma de `series[].delivered` es `range_totals.delivered` y la de `series[].created`
  es `range_totals.created`.

Promedios y porcentajes se redondean a 1 decimal «mitad hacia arriba» (`Decimal`). El ciclo medio
no cuenta las entregadas con `closed_on` anterior a su inicio (cerradas antes de empezar).
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import ColumnElement, and_, case, false, func, or_, select
from sqlalchemy.orm import Session

from app import clock
from app.models import Client, Task, TestRun, User
from app.models.task import TASK_TYPES
from app.services import scheduling, workdays
from app.services.dates_es import format_month_year_es, format_short_date_es
from app.services.sorting import name_key

RANGE_KEYS = ("30d", "90d", "year", "all")
DEFAULT_RANGE = "90d"
LIST_LIMIT = 8  # filas de «próximos», «atrasadas» y «últimas entregas»
WEEK_RANGES = ("30d", "90d")
MAX_MONTHS = 36
DUE_WINDOW_BUSINESS_DAYS = 2  # «por vencer»: hoy o dentro de a lo sumo 2 días hábiles
DUE_SOON_LIMIT = 20  # filas máximas del aviso (`total` cuenta todas)
_ONE_DAY = timedelta(days=1)


@dataclass(frozen=True)
class Period:
    """Un periodo de la serie: semana (lunes a domingo) o mes calendario."""

    start: date
    end: date
    label: str


# --- Predicados del estado efectivo -------------------------------------------------------------


def _predicates(today: date) -> dict[str, ColumnElement[bool]]:
    """Condiciones SQL de cada estado, ya con la Programada que empezó contada En desarrollo."""
    in_progress = or_(
        Task.status == "in_progress", and_(Task.status == "scheduled", Task.start_date <= today)
    )
    delivered = and_(Task.status == "closed", Task.closed_outcome == "delivered")
    cancelled = and_(Task.status == "closed", Task.closed_outcome == "cancelled")
    scheduled = and_(Task.status == "scheduled", Task.start_date > today)
    paused = Task.status == "paused"
    testing = Task.status == "testing"
    return {
        "in_progress": in_progress,
        "delivered": delivered,
        "cancelled": cancelled,
        "scheduled": scheduled,
        "paused": paused,
        "testing": testing,
        "overdue": and_(in_progress, Task.end_date.is_not(None), Task.end_date < today),
    }


def _count(condition: ColumnElement[bool]) -> ColumnElement[int]:
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _count_columns(today: date) -> dict[str, ColumnElement[int]]:
    p = _predicates(today)
    return {
        "delivered": _count(p["delivered"]),
        "cancelled": _count(p["cancelled"]),
        "scheduled": _count(p["scheduled"]),
        "in_progress": _count(p["in_progress"]),
        "paused": _count(p["paused"]),
        "testing": _count(p["testing"]),
        "overdue": _count(p["overdue"]),
    }


# --- Rango y periodos ---------------------------------------------------------------------------


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _shift_month(first_of_month: date, months: int) -> date:
    index = first_of_month.year * 12 + (first_of_month.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def _week_periods(first_day: date, today: date) -> list[Period]:
    """Semanas de lunes a domingo desde la que contiene `first_day` hasta la de `today`."""
    first = first_day - timedelta(days=first_day.weekday())
    last = today - timedelta(days=today.weekday())
    periods = []
    start = first
    while start <= last:
        periods.append(Period(start, start + timedelta(days=6), format_short_date_es(start)))
        start += timedelta(weeks=1)
    return periods


def _month_periods(first_month: date, today: date) -> list[Period]:
    """Meses calendario desde el de `first_month` hasta el de `today`."""
    periods = []
    start = _month_start(first_month)
    last = _month_start(today)
    while start <= last:
        end = _shift_month(start, 1) - _ONE_DAY
        periods.append(Period(start, end, format_month_year_es(start)))
        start = _shift_month(start, 1)
    return periods


def _bogota_day(value: datetime) -> date:
    return value.astimezone(clock.BUSINESS_TZ).date()


def _day_start(day: date) -> datetime:
    """Inicio del día calendario de Bogotá (con zona horaria, para comparar con `created_at`)."""
    return datetime.combine(day, time.min, tzinfo=clock.BUSINESS_TZ)


def _first_month(db: Session, scope: list[Any], today: date) -> date:
    """Primer mes de la serie «todo»: el de la primera tarea (la más antigua entre la creación y el
    cierre) o, sin tareas, el actual.
    """
    first_created, first_closed = db.execute(
        select(func.min(Task.created_at), func.min(Task.closed_on)).where(*scope)
    ).one()
    firsts = []
    if first_created is not None:
        firsts.append(_bogota_day(first_created))
    if first_closed is not None:
        firsts.append(first_closed)
    return _month_start(min(firsts)) if firsts else _month_start(today)


def _range_and_periods(
    db: Session, range_key: str, today: date, scope: list[Any]
) -> tuple[date | None, list[Period]]:
    """`from` del periodo y los periodos de la serie (ver el docstring del módulo)."""
    if range_key in WEEK_RANGES:
        start = today - timedelta(days=29 if range_key == "30d" else 89)
        return start, _week_periods(start, today)
    if range_key == "year":
        january = date(today.year, 1, 1)
        return january, _month_periods(january, today)
    first = _first_month(db, scope, today)
    oldest_allowed = _shift_month(_month_start(today), -(MAX_MONTHS - 1))
    if first < oldest_allowed:
        return oldest_allowed, _month_periods(oldest_allowed, today)
    return None, _month_periods(first, today)


# --- Consultas ----------------------------------------------------------------------------------


def _totals(db: Session, today: date, scope: list[Any]) -> dict[str, int]:
    columns = _count_columns(today)
    row = db.execute(select(*columns.values()).where(*scope)).one()
    values = dict(zip(columns, (int(v) for v in row), strict=True))
    counted = (
        values["scheduled"]
        + values["in_progress"]
        + values["paused"]
        + values["testing"]
        + values["delivered"]
    )
    return {
        "all": counted,
        "scheduled": values["scheduled"],
        "in_progress": values["in_progress"],
        "paused": values["paused"],
        "testing": values["testing"],
        "delivered": values["delivered"],
        "cancelled": values["cancelled"],
        "overdue": values["overdue"],
        "active_today": values["in_progress"],
    }


def _by_type(db: Session, today: date, scope: list[Any]) -> dict[str, int]:
    """Tareas ABIERTAS por tipo: Programada (inicio futuro), En desarrollo, Pausada y En pruebas;
    sin entregadas ni canceladas. La suma es `scheduled + in_progress + paused + testing`.
    """
    p = _predicates(today)
    is_open = or_(p["scheduled"], p["in_progress"], p["paused"], p["testing"])
    columns = [_count(and_(is_open, Task.type == task_type)) for task_type in TASK_TYPES]
    row = db.execute(select(*columns).where(*scope)).one()
    return dict(zip(TASK_TYPES, (int(v) for v in row), strict=True))


def _range_totals(db: Session, today: date, start: date | None, scope: list[Any]) -> dict[str, int]:
    delivered = and_(Task.closed_outcome == "delivered", Task.closed_on <= today)
    cancelled = and_(Task.closed_outcome == "cancelled", Task.closed_on <= today)
    created: ColumnElement[bool] = Task.created_at < _day_start(today + _ONE_DAY)
    if start is not None:
        delivered = and_(delivered, Task.closed_on >= start)
        cancelled = and_(cancelled, Task.closed_on >= start)
        created = and_(created, Task.created_at >= _day_start(start))
    row = db.execute(
        select(_count(delivered), _count(cancelled), _count(created)).where(*scope)
    ).one()
    return {"delivered": int(row[0]), "cancelled": int(row[1]), "created": int(row[2])}


def _series(
    db: Session, periods: list[Period], start: date | None, today: date, scope: list[Any]
) -> list[dict[str, Any]]:
    """Entregas (por `closed_on`) y tareas creadas (por día de `created_at` en Bogotá) de cada
    periodo, recortadas al rango [`start`, `today`], en UNA consulta de una fila con una suma
    condicional por periodo.
    """
    columns: list[ColumnElement[int]] = []
    for period in periods:
        first = max(period.start, start) if start is not None else period.start
        last = min(period.end, today)
        if first > last:  # no ocurre con los periodos de `_range_and_periods`; por si acaso
            columns += [_count(false()), _count(false())]
            continue
        columns.append(
            _count(
                and_(
                    Task.closed_outcome == "delivered",
                    Task.closed_on >= first,
                    Task.closed_on <= last,
                )
            )
        )
        columns.append(
            _count(
                and_(
                    Task.created_at >= _day_start(first),
                    Task.created_at < _day_start(last + _ONE_DAY),
                )
            )
        )
    row = db.execute(select(*columns).where(*scope)).one()
    return [
        {
            "start": period.start,
            "end": period.end,
            "label": period.label,
            "delivered": int(row[2 * index]),
            "created": int(row[2 * index + 1]),
        }
        for index, period in enumerate(periods)
    ]


def _groups(
    db: Session,
    today: date,
    scope: list[Any],
    key: Any,
    name: Any,
    joined: Any,
) -> dict[int, dict[str, Any]]:
    """Cifras por grupo (cliente o responsable) en UNA consulta agrupada."""
    columns = _count_columns(today)
    rows = db.execute(
        select(key, name, *columns.values())
        .select_from(Task)
        .join(joined, key == joined.id)
        .where(*scope)
        .group_by(key, name)
    ).all()
    groups: dict[int, dict[str, Any]] = {}
    for key_value, name_value, *values in rows:
        counts = dict(zip(columns, (int(v) for v in values), strict=True))
        counts["total"] = (
            counts["delivered"]
            + counts["scheduled"]
            + counts["in_progress"]
            + counts["paused"]
            + counts["testing"]
        )
        groups[key_value] = {"id": key_value, "name": name_value, **counts}
    return groups


def _group_rows(groups: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Filas ordenadas (total descendente, luego nombre) con su porcentaje del total de todos."""
    grand_total = sum(group["total"] for group in groups.values())
    rows = []
    for group in sorted(
        groups.values(), key=lambda g: (-g["total"], *name_key(g["name"]), g["id"])
    ):
        share = _ratio(group["total"] * 100, grand_total) if grand_total else 0.0
        rows.append(
            {
                "id": group["id"],
                "name": group["name"],
                "total": group["total"],
                "delivered": group["delivered"],
                "scheduled": group["scheduled"],
                "in_progress": group["in_progress"],
                "paused": group["paused"],
                "testing": group["testing"],
                "overdue": group["overdue"],
                "share_pct": share,
            }
        )
    return rows


def _ratio(numerator: int, denominator: int) -> float:
    """`numerator / denominator` a 1 decimal, «mitad hacia arriba» (no el redondeo de Python)."""
    value = Decimal(numerator) / Decimal(denominator)
    return float(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _average(total: int, count: int) -> float | None:
    return _ratio(total, count) if count else None


def _quality(db: Session, start: date | None, today: date, scope: list[Any]) -> dict[str, Any]:
    """Calidad dentro del periodo: ciclo de lo entregado y resultado de las pruebas."""
    delivered_in_range: list[ColumnElement[bool]] = [
        Task.closed_outcome == "delivered",
        Task.closed_on <= today,
    ]
    resolved_in_range: list[ColumnElement[bool]] = [
        TestRun.result.in_(("passed", "failed")),
        TestRun.resolved_on <= today,
    ]
    if start is not None:
        delivered_in_range.append(Task.closed_on >= start)
        resolved_in_range.append(TestRun.resolved_on >= start)

    cycle_rows = db.execute(
        select(Task.start_date, Task.closed_on, func.count())
        # Las cerradas antes de su inicio (Programadas cerradas) no tienen ciclo: no cuentan.
        .where(*scope, *delivered_in_range, Task.closed_on >= Task.start_date)
        .group_by(Task.start_date, Task.closed_on)
    ).all()
    cycle_total = cycle_count = 0
    for start_date, closed_on, count in cycle_rows:
        cycle_total += workdays.count_business_days(start_date, closed_on) * count
        cycle_count += count

    test_rows = db.execute(
        select(TestRun.entered_on, TestRun.resolved_on, TestRun.result, func.count())
        .join(Task, Task.id == TestRun.task_id)
        .where(*scope, *resolved_in_range)
        .group_by(TestRun.entered_on, TestRun.resolved_on, TestRun.result)
    ).all()
    passed = failed = testing_total = 0
    for entered_on, resolved_on, result, count in test_rows:
        testing_total += scheduling.testing_business_days(entered_on, resolved_on) * count
        if result == "passed":
            passed += count
        else:
            failed += count
    return {
        "avg_cycle_business_days": _average(cycle_total, cycle_count),
        "avg_testing_business_days": _average(testing_total, passed + failed),
        "tests_passed": passed,
        "tests_failed": failed,
        "first_pass_pct": _ratio(passed * 100, passed + failed) if passed + failed else None,
    }


def _lists(
    db: Session, today: date, scope: list[Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Próximos vencimientos, atrasadas y últimas entregas (hasta `LIST_LIMIT` cada una)."""
    p = _predicates(today)
    base = (
        select(Task.id, Task.title, Client.name, User.name)
        .select_from(Task)
        .join(Client, Client.id == Task.client_id)
        .join(User, User.id == Task.assignee_id)
    )
    upcoming_rows = db.execute(
        base.add_columns(Task.end_date)
        .where(*scope, p["in_progress"], Task.end_date.is_not(None), Task.end_date >= today)
        .order_by(Task.end_date, Task.id)
        .limit(LIST_LIMIT)
    ).all()
    overdue_rows = db.execute(
        base.add_columns(Task.end_date)
        .where(*scope, p["overdue"])
        .order_by(Task.end_date, Task.id)
        .limit(LIST_LIMIT)
    ).all()
    recent_rows = db.execute(
        base.add_columns(Task.closed_on, Task.closed_outcome)
        .where(*scope, Task.status == "closed")
        .order_by(Task.closed_on.desc(), Task.id.desc())
        .limit(LIST_LIMIT)
    ).all()
    upcoming = [
        {
            "id": task_id,
            "title": title,
            "client": client,
            "assignee": assignee,
            "end_date": end_date,
            "status": "in_progress",
        }
        for task_id, title, client, assignee, end_date in upcoming_rows
    ]
    overdue = [
        {
            "id": task_id,
            "title": title,
            "client": client,
            "assignee": assignee,
            "end_date": end_date,
            # Días hábiles posteriores al fin hasta hoy (los festivos no cuentan).
            "overdue_business_days": workdays.count_business_days(end_date + _ONE_DAY, today),
        }
        for task_id, title, client, assignee, end_date in overdue_rows
    ]
    recent = [
        {
            "id": task_id,
            "title": title,
            "client": client,
            "assignee": assignee,
            "closed_on": closed_on,
            "outcome": outcome,
        }
        for task_id, title, client, assignee, closed_on, outcome in recent_rows
    ]
    return upcoming, overdue, recent


def due_soon_limit(today: date) -> date:
    """Último día de calendario cuyo conteo `count_business_days(today + 1, día)` es a lo sumo
    `DUE_WINDOW_BUSINESS_DAYS`: el día anterior al tercer día hábil posterior a `today`.
    """
    third = workdays.nth_business_day(today + _ONE_DAY, DUE_WINDOW_BUSINESS_DAYS + 1)
    return third - _ONE_DAY


def get_due_soon(db: Session, user: User, today: date) -> dict[str, Any]:
    """Tareas En desarrollo atrasadas o que vencen hoy o en a lo sumo 2 días hábiles (aviso al
    ingresar). El líder (`is_admin`) recibe las de todos; los demás, solo las suyas: el alcance se
    decide aquí, no en la ruta ni en el cliente.

    Cuenta: `business_days_left = count_business_days(today + 1, end_date)` para
    `end_date >= today` (0 = vence hoy). El conteo parte siempre del día SIGUIENTE a hoy, sea hoy
    hábil o no: el viernes, el lunes y el martes valen 1 y 2; un sábado «hoy», el lunes vale 1 y
    el martes 2; si hoy es festivo o domingo pasa igual. Los fines de semana y festivos de Colombia
    no cuentan. Una fecha de fin no hábil (no la produce el calendario, pero se tolera) toma el
    conteo del día hábil previo.

    Atrasada = `end_date < today` (el mismo predicado del dashboard); `overdue_business_days` son
    los días hábiles posteriores al fin hasta hoy (0 si el fin fue el viernes y hoy es fin de
    semana). Como las atrasadas terminan antes que las que vencen, el orden por (`end_date`, `id`)
    ya pone primero las atrasadas, de más a menos atraso.

    Dos consultas: el total real y las primeras `DUE_SOON_LIMIT` filas (con cliente y responsable
    unidos; solo nombres).
    """
    limit_day = due_soon_limit(today)
    conditions: list[ColumnElement[bool]] = [
        _predicates(today)["in_progress"],
        Task.end_date.is_not(None),
        Task.end_date <= limit_day,
    ]
    if not user.is_admin:
        conditions.append(Task.assignee_id == user.id)

    total = int(db.execute(select(func.count()).select_from(Task).where(*conditions)).scalar_one())
    rows = db.execute(
        select(Task.id, Task.title, Client.name, User.name, Task.end_date)
        .select_from(Task)
        .join(Client, Client.id == Task.client_id)
        .join(User, User.id == Task.assignee_id)
        .where(*conditions)
        .order_by(Task.end_date, Task.id)
        .limit(DUE_SOON_LIMIT)
    ).all()
    items = []
    for task_id, title, client, assignee, end_date in rows:
        overdue = end_date < today
        items.append(
            {
                "id": task_id,
                "title": title,
                "client": client,
                "assignee": assignee,
                "end_date": end_date,
                "state": "overdue" if overdue else "due",
                "business_days_left": None
                if overdue
                else workdays.count_business_days(today + _ONE_DAY, end_date),
                "overdue_business_days": (
                    workdays.count_business_days(end_date + _ONE_DAY, today) if overdue else None
                ),
            }
        )
    return {
        "today": today,
        "window_business_days": DUE_WINDOW_BUSINESS_DAYS,
        "total": total,
        "items": items,
    }


def get_dashboard(db: Session, range_key: str, developer_id: int | None) -> dict[str, Any]:
    """Cifras del dashboard del periodo `range_key` (`30d`, `90d`, `year` o `all`). Con
    `developer_id` todo se limita a las tareas de ese responsable (si no existe, todo en cero).
    """
    today = clock.today()
    scope: list[Any] = [] if developer_id is None else [Task.assignee_id == developer_id]
    start, periods = _range_and_periods(db, range_key, today, scope)

    by_client = _group_rows(
        {
            client_id: group
            for client_id, group in _groups(
                db, today, scope, Task.client_id, Client.name, Client
            ).items()
            if group["total"] > 0
        }
    )

    # Responsables: todos los desarrolladores activos (aunque no tengan tareas) y quien más tenga
    # tareas (por ejemplo, alguien ya desactivado).
    user_groups = _groups(db, today, scope, Task.assignee_id, User.name, User)
    developers = db.execute(
        select(User.id, User.name).where(User.is_developer.is_(True), User.is_active.is_(True))
    ).all()
    empty = dict.fromkeys(
        ("total", "delivered", "scheduled", "in_progress", "paused", "testing", "overdue"), 0
    )
    groups = {key: group for key, group in user_groups.items() if group["total"] > 0}
    for user_id, name in developers:
        groups.setdefault(
            user_id, user_groups.get(user_id) or {"id": user_id, "name": name, **empty}
        )
    by_user = _group_rows(groups)

    workload = [
        {
            "id": user_id,
            "name": name,
            "active_today": user_groups[user_id]["in_progress"] if user_id in user_groups else 0,
            "limit": scheduling.MAX_ACTIVE_TASKS,
        }
        for user_id, name in sorted(developers, key=lambda d: (*name_key(d[1]), d[0]))
    ]

    upcoming, overdue, recent = _lists(db, today, scope)
    return {
        "range": {
            "key": range_key,
            "from": start,
            "to": today,
            "granularity": "week" if range_key in WEEK_RANGES else "month",
        },
        "generated_on": today,
        "totals": _totals(db, today, scope),
        "by_type": _by_type(db, today, scope),
        "range_totals": _range_totals(db, today, start, scope),
        "by_client": by_client,
        "by_user": by_user,
        "series": _series(db, periods, start, today, scope),
        "quality": _quality(db, start, today, scope),
        "workload": workload,
        "upcoming": upcoming,
        "overdue": overdue,
        "recent": recent,
    }
