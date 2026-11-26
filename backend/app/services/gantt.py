"""Datos del Gantt: tramos de las barras, carriles y navegación.

Toda la aritmética de calendario del Gantt vive aquí (el frontend solo dibuja). Las funciones
puras (`build_segments`, `assign_lanes`, `navigation`) no tocan la base de datos; `get_gantt` arma
la respuesta completa con tres consultas, sin N+1.
"""

import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock
from app.errors import ServiceError
from app.models import Client, User
from app.models.task import Pause, Task
from app.services import tasks, workdays

WEEK_CHOICES = (2, 4, 8)
DEFAULT_WEEKS = 4
VISIBLE_STATUSES = ("scheduled", "in_progress", "paused")
# Primer y último lunes con navegación válida: `from` admite 2000-01-01 a 2100-12-31.
MIN_MONDAY = date(2000, 1, 3)
MAX_MONDAY = date(2100, 12, 27)
BAD_WEEKS = "Semanas: Valor no permitido."

_ONE_DAY = timedelta(days=1)


def monday_of(day: date) -> date:
    """Lunes de la semana de `day`."""
    return day - timedelta(days=day.weekday())


# --- Funciones puras ---------------------------------------------------------------------------


def build_segments(
    task_start: date,
    end_date: date | None,
    pauses: Sequence[tuple[date, date | None]],
    today: date,
) -> list[dict[str, Any]]:
    """Tramos `work` y `pause` de una tarea, contiguos y sin solapes, con días de calendario.

    Cubren `[task_start, span_end]`, y `from` y `to` son inclusivos. Con todas las pausas
    cerradas, `span_end` es el mayor entre `end_date` y el último día de pausa; si además la
    tarea está atrasada (`end_date < today`) se añade un tramo `overdue` desde el día siguiente
    al último tramo hasta `today`. Con una pausa abierta `span_end` es `max(today, paused_on)` de
    esa pausa, no hay `work` final ni tramo atrasado. Los segmentos no se recortan al rango
    visible ni se descuentan los días no hábiles.
    """
    ordered = sorted(pauses, key=lambda pause: pause[0])
    last_day = end_date if end_date is not None else task_start
    open_pause = next((paused_on for paused_on, resumed_on in ordered if resumed_on is None), None)

    if open_pause is not None:
        span_end = max(today, open_pause)
    else:
        closed_ends = [resumed_on - _ONE_DAY for _, resumed_on in ordered if resumed_on is not None]
        span_end = max([last_day, *closed_ends])

    segments: list[dict[str, Any]] = []
    cursor = task_start
    for paused_on, resumed_on in ordered:
        if paused_on > cursor:
            segments.append({"kind": "work", "from": cursor, "to": paused_on - _ONE_DAY})
        if resumed_on is None:
            segments.append({"kind": "pause", "from": paused_on, "to": span_end})
            return segments
        segments.append({"kind": "pause", "from": paused_on, "to": resumed_on - _ONE_DAY})
        cursor = resumed_on
    if cursor <= last_day:
        segments.append({"kind": "work", "from": cursor, "to": last_day})
    # Atrasada (fin anterior a hoy y sin pausa abierta): sigue En desarrollo y ocupando cupo, así
    # que el tramo continúa hasta hoy.
    if end_date is not None and end_date < today and segments and segments[-1]["to"] < today:
        segments.append({"kind": "overdue", "from": segments[-1]["to"] + _ONE_DAY, "to": today})
    return segments


def assign_lanes(spans: Sequence[tuple[date, date]]) -> list[int]:
    """Carril de cada tramo `(inicio, fin)`, en el orden recibido.

    Reparto voraz por intervalos: se recorren por (inicio, fin, posición) y cada uno toma el menor
    carril cuyo último fin sea estrictamente anterior a su inicio. Dos tramos que comparten algún
    día nunca comparten carril.
    """
    order = sorted(range(len(spans)), key=lambda i: (spans[i][0], spans[i][1], i))
    lane_ends: list[date] = []
    lanes = [0] * len(spans)
    for index in order:
        start, end = spans[index]
        for lane, lane_end in enumerate(lane_ends):
            if lane_end < start:
                lane_ends[lane] = end
                lanes[index] = lane
                break
        else:
            lane_ends.append(end)
            lanes[index] = len(lane_ends) - 1
    return lanes


def navigation(monday: date, weeks: int, today_monday: date | None = None) -> dict[str, date]:
    """Valores de `from` para «anterior», «siguiente» y «hoy».

    `previous` y `next` se acotan al rango válido: `previous` nunca baja de `MIN_MONDAY` ni `next`
    sube de `MAX_MONDAY`. Sin `today_monday`, `today` es el propio `monday`.
    """
    step = timedelta(days=7 * weeks)
    return {
        "previous": max(monday - step, MIN_MONDAY),
        "next": min(monday + step, MAX_MONDAY),
        "today": today_monday if today_monday is not None else monday,
    }


# --- Respuesta completa ------------------------------------------------------------------------


def _day_view(day: date) -> dict[str, Any]:
    return {
        "date": day,
        "weekday": day.weekday(),
        "business": workdays.is_business_day(day),
        "holiday": workdays.holiday_name(day),
    }


def get_gantt(db: Session, start_from: date | None, weeks: int) -> dict[str, Any]:
    """Gantt de `weeks` semanas desde el lunes de `start_from` (o de hoy si es `None`)."""
    if weeks not in WEEK_CHOICES:
        raise ServiceError(422, BAD_WEEKS)
    today = clock.today()
    tasks.promote_due_tasks(db, today)  # el estado que se dibuja es el de hoy

    # Sin `from` se empieza el lunes de la semana anterior, para ver pausas y atrasos recientes.
    # Un `from` cuyo lunes quedaría antes de 2000-01-03 se acota a ese día.
    default_from = max(monday_of(today) - timedelta(days=7), MIN_MONDAY)
    monday = default_from if start_from is None else max(monday_of(start_from), MIN_MONDAY)
    range_to = monday + timedelta(days=7 * weeks - 1)

    # Una consulta de tareas con su cliente y su responsable. El filtro de la base es amplio
    # (el tramo depende de las pausas); el exacto se aplica abajo con los segmentos.
    open_or_late_pause = select(Pause.task_id).where(
        (Pause.resumed_on.is_(None)) | (Pause.resumed_on > monday)
    )
    stmt = (
        select(Task, Client, User)
        .join(Client, Client.id == Task.client_id)
        .join(User, User.id == Task.assignee_id)
        .where(
            Task.status.in_(VISIBLE_STATUSES),
            Task.start_date <= range_to,
            (Task.end_date.is_(None))
            | (Task.end_date >= monday)
            | (Task.status == "in_progress")  # una atrasada se dibuja hasta hoy
            | Task.id.in_(open_or_late_pause),
        )
        .order_by(Task.id)
    )
    found = db.execute(stmt).all()
    # Una consulta de pausas de todas esas tareas.
    ids = [task.id for task, _, _ in found]
    pauses = tasks._pause_rows(db, ids)
    # Una consulta de pruebas de todas esas tareas (el historial de cada una va en `tests`).
    test_runs = tasks._test_rows(db, ids)

    by_developer: dict[int, list[dict[str, Any]]] = defaultdict(list)
    assignees: dict[int, User] = {}
    for task, client, assignee in found:
        pause_pairs = [(p.paused_on, p.resumed_on) for p in pauses[task.id]]
        segments = build_segments(task.start_date, task.end_date, pause_pairs, today)
        span = (segments[0]["from"], segments[-1]["to"])
        if span[1] < monday or span[0] > range_to:
            continue
        view = tasks._view(task, client, assignee, pauses[task.id], test_runs[task.id], today)
        view["segments"] = segments
        view["_span"] = span
        by_developer[assignee.id].append(view)
        assignees[assignee.id] = assignee

    # Una consulta de usuarios: los desarrolladores activos.
    developers = list(
        db.scalars(select(User).where(User.is_developer.is_(True), User.is_active.is_(True)))
    )

    def sort_key(user: User) -> tuple[str, int]:
        # Sin acentos ni mayúsculas: «Álvaro», «Ana», «Ñandú», «Zoe».
        decomposed = unicodedata.normalize("NFKD", user.name)
        plain = "".join(c for c in decomposed if not unicodedata.combining(c))
        return (plain.casefold(), user.id)

    active_ids = {user.id for user in developers}
    extras = [user for user_id, user in assignees.items() if user_id not in active_ids]
    rows = []
    for user in sorted(developers, key=sort_key) + sorted(extras, key=sort_key):
        row_tasks = by_developer.get(user.id, [])
        lanes = assign_lanes([view["_span"] for view in row_tasks])
        for view, lane in zip(row_tasks, lanes, strict=True):
            view["lane"] = lane
            del view["_span"]
        rows.append(
            {
                "developer": {"id": user.id, "name": user.name, "is_admin": user.is_admin},
                "lanes": max(lanes, default=0) + 1,
                "tasks": row_tasks,
            }
        )

    return {
        "range": {"from": monday, "to": range_to, "weeks": weeks},
        "today": today,
        "navigation": navigation(monday, weeks, default_from),
        "days": [_day_view(monday + timedelta(days=i)) for i in range(7 * weeks)],
        "rows": rows,
    }
