"""Cálculo de la fecha de fin de las tareas y del límite de tareas activas.

Son funciones puras sobre `datetime.date`: sin base de datos y sin estado. La fecha de fin de una
tarea se calcula solo aquí (y con el calendario de `workdays`); el frontend nunca la recalcula.

Una pausa es una tupla `(paused_on, resumed_on)`: cubre los días `paused_on <= d < resumed_on`.
Con `resumed_on = None` la pausa sigue abierta.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date, timedelta

from app.models.task import CATEGORY_TYPES
from app.services.workdays import (
    MAX_BUSINESS_DAYS,
    MAX_COUNT_SPAN_DAYS,
    MAX_SPAN_DAYS,
    _check_date,
    count_business_days,
    is_business_day,
    next_business_day,
)

# Días hábiles de desarrollo de cada categoría de tarea.
CATEGORY_DAYS: dict[int, int] = {1: 3, 2: 6, 3: 9, 4: 12}

# Tareas activas que un desarrollador puede tener el mismo día.
MAX_ACTIVE_TASKS = 3

Pause = tuple[date, date | None]  # (paused_on, resumed_on); resumed_on None = pausa abierta

_ONE_DAY = timedelta(days=1)


def _is_int(value: object) -> bool:
    # `bool` es subclase de `int`, pero True/False no valen como cantidad de días.
    return isinstance(value, int) and not isinstance(value, bool)


def development_days(task_type: str, category: int | None, fix_days: int | None) -> int:
    """Días hábiles de desarrollo: por categoría en un Bot o una Migración, a mano en un Fix."""
    if task_type in CATEGORY_TYPES:
        if fix_days is not None or not _is_int(category) or category not in CATEGORY_DAYS:
            raise ValueError(
                "Un Bot o una Migración necesita una categoría de 1 a 4 y no lleva días de Fix."
            )
        return CATEGORY_DAYS[category]
    if task_type == "fix":
        if category is not None or not _is_int(fix_days) or not 1 <= fix_days <= MAX_BUSINESS_DAYS:
            raise ValueError("Un Fix necesita sus días hábiles y no lleva categoría.")
        return fix_days
    raise ValueError("El tipo de tarea debe ser «bot», «migration» o «fix».")


def _merged_pauses(pauses: Sequence[Pause], open_until: date) -> list[tuple[date, date]]:
    """Pausas como intervalos [inicio, fin) ordenados y sin solapes.

    Una pausa abierta llega hasta `open_until` (exclusive). Valida cada pausa.
    """
    intervals: list[tuple[date, date]] = []
    for pause in pauses:
        if not isinstance(pause, tuple) or len(pause) != 2:
            raise TypeError("Cada pausa debe ser una tupla (paused_on, resumed_on)")
        paused_on, resumed_on = pause
        _check_date(paused_on, "paused_on")
        if resumed_on is None:
            intervals.append((paused_on, max(open_until, paused_on)))
            continue
        _check_date(resumed_on, "resumed_on")
        if resumed_on <= paused_on:
            raise ValueError("La fecha de reanudación debe ser posterior a la fecha de pausa")
        intervals.append((paused_on, resumed_on))

    intervals.sort()
    merged: list[tuple[date, date]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def compute_end_date(start: date, days: int, pauses: Sequence[Pause] = ()) -> date | None:
    """Fecha de fin: el día en que el conteo de días hábiles de desarrollo llega a `days`.

    El inicio se ajusta al siguiente día hábil y cuenta como el día 1. Los días pausados no
    cuentan. Si alguna pausa sigue abierta no hay fecha de fin y devuelve `None`.
    """
    _check_date(start, "start")
    if not _is_int(days):
        raise ValueError("days debe ser un entero")
    if not 1 <= days <= MAX_BUSINESS_DAYS:
        raise ValueError(f"days debe estar entre 1 y {MAX_BUSINESS_DAYS} días hábiles")

    first = next_business_day(start)
    merged = _merged_pauses(pauses, open_until=first)
    if any(resumed_on is None for _, resumed_on in pauses):
        return None

    limit = first + timedelta(days=MAX_SPAN_DAYS)
    remaining = days
    day = first
    index = 0  # primera pausa que aún puede alcanzar a `day`
    while day <= limit:
        while index < len(merged) and merged[index][1] <= day:
            index += 1
        if index < len(merged) and merged[index][0] <= day:
            day = merged[index][1]  # salta la pausa completa
            continue
        if is_business_day(day):
            remaining -= 1
            if remaining == 0:
                return day
        day += _ONE_DAY
    raise ValueError(f"La fecha de fin supera el máximo de {MAX_SPAN_DAYS} días desde el inicio")


def occupied_days(start: date, end: date, pauses: Sequence[Pause] = ()) -> list[date]:
    """Días hábiles que la tarea ocupa, del inicio ajustado hasta `end` inclusive.

    Los días de pausa no cuentan; una pausa abierta pausa todos los días desde `paused_on` hasta
    `end`. Lista ascendente; vacía si `end` es anterior al inicio ajustado.
    """
    _check_date(start, "start")
    _check_date(end, "end")
    first = next_business_day(start)
    merged = _merged_pauses(pauses, open_until=end + _ONE_DAY if end < date.max else end)
    if end < first:
        return []
    if (end - first).days > MAX_SPAN_DAYS:
        raise ValueError(f"El rango no puede superar el máximo de {MAX_SPAN_DAYS} días")

    result: list[date] = []
    day = first
    index = 0
    while day <= end:
        while index < len(merged) and merged[index][1] <= day:
            index += 1
        if index < len(merged) and merged[index][0] <= day:
            day = merged[index][1]
            continue
        if is_business_day(day):
            result.append(day)
        day += _ONE_DAY
    return result


def paused_business_days(paused_on: date, resumed_on: date | None, today: date) -> int:
    """Días hábiles que suma una pausa.

    Cerrada: de `paused_on` hasta el día anterior a `resumed_on`. Abierta: de `paused_on` hasta
    `today` inclusive (una pausa abierta al terminar el día sigue sumando).
    """
    _check_date(paused_on, "paused_on")
    _check_date(today, "today")
    if resumed_on is None:
        last = today
    else:
        _check_date(resumed_on, "resumed_on")
        last = resumed_on - _ONE_DAY
    if today < paused_on or last < paused_on:
        return 0
    # Una pausa puede durar más que el tope de `count_business_days` (120 años): se cuenta en
    # trozos. Este contador nunca debe fallar por la duración, porque se calcula para mostrar.
    total = 0
    day = paused_on
    while day <= last:
        chunk_end = (
            last
            if (last - day).days <= MAX_COUNT_SPAN_DAYS
            else day + timedelta(MAX_COUNT_SPAN_DAYS)
        )
        total += count_business_days(day, chunk_end)
        if chunk_end == last:
            break
        day = chunk_end + _ONE_DAY
    return total


def first_conflict_day(
    candidate_days: Iterable[date],
    other_tasks_days: Iterable[Iterable[date]],
    limit: int = MAX_ACTIVE_TASKS,
) -> date | None:
    """Primer día de `candidate_days` en que otras tareas ya suman `limit` o más.

    Si ese día otras `limit` tareas están activas, una más sería la `limit + 1`. Cada tarea cuenta
    una sola vez por día aunque repita el día. Devuelve `None` si no hay conflicto.
    """
    if not _is_int(limit) or limit < 1:
        raise ValueError("limit debe ser un entero mayor que 0")
    candidates = sorted(set(candidate_days))
    for day in candidates:
        _check_date(day, "candidate_days")
    if not candidates:
        return None

    wanted = set(candidates)
    counts: Counter[date] = Counter()
    for task_days in other_tasks_days:
        task_set = set(task_days)
        for day in task_set:
            _check_date(day, "other_tasks_days")
        counts.update(task_set & wanted)

    for day in candidates:
        if counts[day] >= limit:
            return day
    return None


def testing_business_days(entered_on: date, until: date) -> int:
    """Días hábiles que lleva una tarea en pruebas: los posteriores a `entered_on` hasta `until`
    inclusive. Entrar hoy son 0 días; entrar el viernes y mirar el martes siguiente son 2 (lunes
    y martes, si el lunes no es festivo). 0 si `until` no es posterior a `entered_on`.
    """
    _check_date(entered_on, "entered_on")
    _check_date(until, "until")
    if until <= entered_on:
        return 0
    first = entered_on + _ONE_DAY
    total = 0
    day = first
    # Se cuenta por trozos, como `paused_business_days`, para que nunca falle por la duración.
    while day <= until:
        chunk_end = (
            until
            if (until - day).days <= MAX_COUNT_SPAN_DAYS
            else day + timedelta(MAX_COUNT_SPAN_DAYS)
        )
        total += count_business_days(day, chunk_end)
        if chunk_end == until:
            break
        day = chunk_end + _ONE_DAY
    return total
