"""Regresión de `scheduling.py` contra una referencia ingenua día a día.

La referencia de abajo no usa `workdays.py` ni `scheduling.py`: lee los festivos directamente de la
librería `holidays` (país `CO`) y recorre el calendario de a un día. Los casos salen de un generador
con semilla fija (`random.Random(12345)`), así que la prueba es determinista. Si algo difiere, el
mensaje del fallo trae el caso más pequeño que se encontró.
"""

# ruff: noqa: S311  (semilla fija para casos reproducibles; no es criptografía)
import random
from datetime import date, timedelta

import holidays
import pytest

from app.services.scheduling import (
    compute_end_date,
    first_conflict_day,
    occupied_days,
    paused_business_days,
)

SEED = 12345
CASES = 800  # casos de fecha de fin (cada uno también prueba días ocupados y días pausados)
CONFLICT_CASES = 600

ONE_DAY = timedelta(days=1)
RANGE_START = date(2026, 10, 1)
RANGE_END = date(2028, 3, 31)

# Fechas cercanas a festivos y a fines de semana largos, para que salgan con más frecuencia.
SPECIAL_DATES = [
    date(2026, 11, 16),
    date(2026, 12, 8),
    date(2026, 12, 25),
    date(2026, 12, 31),
    date(2027, 1, 1),
    date(2027, 1, 11),
    date(2027, 3, 25),
    date(2027, 3, 26),
    date(2027, 12, 31),
    date(2028, 1, 1),
    date(2028, 1, 10),
]

_HOLIDAYS = frozenset(holidays.country_holidays("CO", years=range(2026, 2060)))


# --- Referencia ingenua -----------------------------------------------------------------------


def _is_business(day):
    return day.weekday() < 5 and day not in _HOLIDAYS


def _first_business(day):
    while not _is_business(day):
        day += ONE_DAY
    return day


def _paused_set(pauses, until):
    """Días pausados; una pausa abierta pausa hasta `until` inclusive."""
    paused = set()
    for paused_on, resumed_on in pauses:
        stop = until + ONE_DAY if resumed_on is None else resumed_on
        day = paused_on
        while day < stop:
            paused.add(day)
            day += ONE_DAY
    return paused


def ref_end(start, days, pauses):
    first = _first_business(start)
    if any(resumed_on is None for _, resumed_on in pauses):
        return None
    paused = _paused_set(pauses, first)
    day, worked = first, 0
    while True:
        assert (day - first).days <= 7300, "la referencia no debería pasar del tope"
        if _is_business(day) and day not in paused:
            worked += 1
            if worked == days:
                return day
        day += ONE_DAY


def ref_occupied(start, end, pauses):
    first = _first_business(start)
    if end < first:
        return []
    paused = _paused_set(pauses, end)
    result = []
    day = first
    while day <= end:
        if _is_business(day) and day not in paused:
            result.append(day)
        day += ONE_DAY
    return result


def ref_paused_business_days(paused_on, resumed_on, today):
    last = today if resumed_on is None else resumed_on - ONE_DAY
    if today < paused_on or last < paused_on:
        return 0
    count, day = 0, paused_on
    while day <= last:
        if _is_business(day):
            count += 1
        day += ONE_DAY
    return count


def ref_first_conflict(candidates, others, limit):
    for day in sorted(set(candidates)):
        if sum(1 for other in others if day in other) >= limit:
            return day
    return None


# --- Generador de casos -----------------------------------------------------------------------


def _random_date(rnd, low=RANGE_START, high=RANGE_END):
    if rnd.random() < 0.25:
        return rnd.choice(SPECIAL_DATES) + timedelta(days=rnd.randint(-4, 4))
    return low + timedelta(days=rnd.randint(0, (high - low).days))


def _random_pauses(rnd, first):
    pauses = []
    for _ in range(rnd.choice([0, 0, 1, 1, 2, 3, 4, 5])):
        # Alrededor del inicio (incluye antes del inicio), o en cualquier fecha del rango.
        base = (
            _random_date(rnd)
            if rnd.random() < 0.1
            else first + timedelta(days=rnd.randint(-10, 40))
        )
        if rnd.random() < 0.15:
            pauses.append((base, None))
        else:
            length = rnd.choice([1, 1, 2, 3, 7, 14, rnd.randint(1, 60)])
            pauses.append((base, base + timedelta(days=length)))
    rnd.shuffle(pauses)  # desordenadas; las solapadas salen solas por los largos y las bases
    return pauses


def _size(case):
    """Tamaño de un caso fallido, para reportar el más pequeño."""
    return (len(case["pauses"]), case.get("days", 0), str(case))


def _report(name, failures):
    assert not failures, (
        f"{len(failures)} diferencias en {name} contra la referencia; caso mínimo: "
        f"{min(failures, key=_size)}"
    )


# --- Pruebas ----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def end_cases():
    rnd = random.Random(SEED)
    cases = []
    for _ in range(CASES):
        start = _random_date(rnd)
        days = rnd.choice([1, 2, 3, 6, 9, 12, rnd.randint(1, 60)])
        cases.append((start, days, _random_pauses(rnd, _first_business(start)), rnd.random()))
    return cases


def test_compute_end_date_matches_the_naive_reference(end_cases):
    failures = []
    for start, days, pauses, _ in end_cases:
        expected = ref_end(start, days, pauses)
        got = compute_end_date(start, days, pauses)
        if expected != got:
            failures.append(
                {"start": start, "days": days, "pauses": pauses, "expected": expected, "got": got}
            )
    _report("compute_end_date", failures)


def test_occupied_days_match_the_naive_reference(end_cases):
    rnd = random.Random(SEED + 1)
    failures = []
    for start, days, pauses, _ in end_cases:
        first = _first_business(start)
        end = ref_end(start, days, pauses)
        if end is None:
            end = first + timedelta(days=rnd.randint(-3, 80))  # pausa abierta: fin arbitrario
        else:
            end += timedelta(days=rnd.choice([0, 0, 0, 3, -1, -5]))
        expected = ref_occupied(start, end, pauses)
        got = occupied_days(start, end, pauses)
        if expected != got:
            failures.append(
                {"start": start, "end": end, "pauses": pauses, "expected": expected, "got": got}
            )
        # Sin cambiar el fin, la cantidad de días ocupados es la de días de desarrollo.
        exact_end = ref_end(start, days, pauses)
        if exact_end is not None and end == exact_end and len(got) != days:
            failures.append({"start": start, "days": days, "pauses": pauses, "got": len(got)})
    _report("occupied_days", failures)


def test_paused_business_days_match_the_naive_reference(end_cases):
    rnd = random.Random(SEED + 2)
    failures = []
    for _ in end_cases:
        paused_on = _random_date(rnd)
        resumed_on = None if rnd.random() < 0.3 else paused_on + timedelta(days=rnd.randint(1, 40))
        today = paused_on + timedelta(days=rnd.randint(-5, 50))
        expected = ref_paused_business_days(paused_on, resumed_on, today)
        got = paused_business_days(paused_on, resumed_on, today)
        if expected != got:
            failures.append(
                {
                    "paused_on": paused_on,
                    "resumed_on": resumed_on,
                    "today": today,
                    "pauses": [],
                    "expected": expected,
                    "got": got,
                }
            )
    _report("paused_business_days", failures)


def test_first_conflict_day_matches_the_naive_reference():
    rnd = random.Random(SEED + 3)
    failures = []
    for _ in range(CONFLICT_CASES):
        if rnd.random() < 0.5:  # fechas apretadas para que haya conflictos
            candidates = [
                date(2026, 11, 10) + timedelta(days=rnd.randint(0, 10))
                for _ in range(rnd.randint(0, 6))
            ]
        else:
            candidates = [_random_date(rnd) for _ in range(rnd.randint(0, 6))]
        others = [
            [
                _random_date(rnd, date(2026, 11, 10), date(2026, 11, 20))
                for _ in range(rnd.randint(0, 8))
            ]
            for _ in range(rnd.randint(0, 6))
        ]
        limit = rnd.choice([1, 2, 3, 3, 3, 4])
        expected = ref_first_conflict(candidates, [set(other) for other in others], limit)
        got = first_conflict_day(iter(candidates), [iter(other) for other in others], limit)
        if expected != got:
            failures.append(
                {
                    "candidates": candidates,
                    "others": others,
                    "limit": limit,
                    "pauses": [],
                    "expected": expected,
                    "got": got,
                }
            )
    _report("first_conflict_day", failures)
