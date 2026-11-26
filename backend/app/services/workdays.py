"""Calendario laboral de Colombia.

Día hábil = lunes a viernes que no sea festivo de Colombia. Los festivos salen de la librería
`holidays` (país `CO`), que aplica el traslado al lunes y la Semana Santa de cada año.

Son funciones puras sobre `datetime.date`: sin base de datos y sin estado, salvo la caché de
festivos por año. La fecha de fin de las tareas se calcula solo aquí y en `scheduling.py`.
"""

from bisect import bisect_left, bisect_right
from datetime import date, timedelta
from functools import lru_cache

import holidays

# Tope de días hábiles que se aceptan en un cálculo: evita que un valor absurdo deje al servidor
# recorriendo calendario. 3650 días hábiles son unos catorce años.
MAX_BUSINESS_DAYS = 3650

# Tope de un rango en días de calendario (unos veinte años), por la misma razón.
MAX_SPAN_DAYS = 7300

# `count_business_days` no construye una lista: solo trabaja por años (festivos de cada año), así
# que admite tramos de hasta 120 años.
MAX_COUNT_SPAN_DAYS = 43830

_SATURDAY = 5  # date.weekday(): lunes=0 ... sábado=5, domingo=6


def _check_date(value: date, name: str = "fecha") -> None:
    # `datetime` es subclase de `date`, pero se rechaza: una hora cambiaría comparaciones.
    if type(value) is not date:
        raise TypeError(f"{name} debe ser una fecha (datetime.date), no {type(value).__name__}")


@lru_cache(maxsize=64)
def holidays_of(year: int) -> frozenset[date]:
    """Festivos de Colombia del año, en caché por año."""
    return frozenset(holidays.country_holidays("CO", years=year))


@lru_cache(maxsize=64)
def _holiday_names(year: int) -> dict[date, str]:
    # Los nombres salen tal cual de la librería (país CO, en español).
    return dict(holidays.country_holidays("CO", years=year))


def holiday_name(day: date) -> str | None:
    """Nombre del festivo de Colombia de ese día, o `None` si no es festivo."""
    _check_date(day)
    return _holiday_names(day.year).get(day)


def holidays_with_names(year: int) -> list[tuple[date, str]]:
    """Festivos de Colombia del año con su nombre, ordenados por fecha."""
    return sorted(_holiday_names(year).items())


def is_business_day(day: date) -> bool:
    """Lunes a viernes y no festivo de Colombia."""
    _check_date(day)
    return day.weekday() < _SATURDAY and day not in holidays_of(day.year)


def next_business_day(day: date) -> date:
    """El mismo día si es hábil; si no, el siguiente día hábil (el «inicio ajustado»)."""
    _check_date(day)
    while not is_business_day(day):
        day += timedelta(days=1)
    return day


def nth_business_day(start: date, n: int) -> date:
    """Día hábil número `n`, contando el inicio (ya ajustado) como el día 1."""
    _check_date(start, "start")
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("n debe ser un entero")
    if n < 1:
        raise ValueError("n debe ser mayor que 0")
    if n > MAX_BUSINESS_DAYS:
        raise ValueError(f"n no puede superar el máximo de {MAX_BUSINESS_DAYS} días hábiles")

    day = next_business_day(start)
    for _ in range(n - 1):
        day = next_business_day(day + timedelta(days=1))
    return day


def business_days_between(start: date, end: date) -> list[date]:
    """Días hábiles del rango inclusivo [start, end]; lista vacía si `end` es anterior."""
    _check_date(start, "start")
    _check_date(end, "end")
    if (end - start).days > MAX_SPAN_DAYS:
        raise ValueError(f"El rango no puede superar el máximo de {MAX_SPAN_DAYS} días")

    days: list[date] = []
    day = start
    while day <= end:
        if is_business_day(day):
            days.append(day)
        day += timedelta(days=1)
    return days


@lru_cache(maxsize=128)
def _weekday_holidays(year: int) -> tuple[date, ...]:
    """Festivos del año que caen de lunes a viernes, ordenados. `is_business_day` solo mira los
    festivos del año del propio día, por eso se descartan los de otro año.
    """
    return tuple(sorted(h for h in holidays_of(year) if h.year == year and h.weekday() < _SATURDAY))


def count_business_days(start: date, end: date) -> int:
    """Cantidad de días hábiles del rango inclusivo [start, end].

    Es aritmética, no recorre día a día: lunes a viernes por fórmula y se restan los festivos que
    caen entre semana. Da lo mismo que `len(business_days_between(...))`.
    """
    _check_date(start, "start")
    _check_date(end, "end")
    if (end - start).days > MAX_COUNT_SPAN_DAYS:
        raise ValueError(f"El rango no puede superar el máximo de {MAX_COUNT_SPAN_DAYS} días")
    if end < start:
        return 0

    weeks, extra = divmod((end - start).days + 1, 7)
    first = start.weekday()
    count = weeks * 5 + sum(1 for offset in range(extra) if (first + offset) % 7 < _SATURDAY)
    for year in range(start.year, end.year + 1):
        listed = _weekday_holidays(year)
        count -= bisect_right(listed, end) - bisect_left(listed, start)
    return count
