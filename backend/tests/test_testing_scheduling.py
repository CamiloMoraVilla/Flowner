"""`testing_business_days(entered_on, until)` (H6): días hábiles en pruebas. Puro, sin base.

Es el número de días hábiles POSTERIORES al ingreso hasta `until` inclusive; 0 si `until` no es
posterior al ingreso. Calendario (Colombia), calculado a mano: noviembre de 2026 tiene festivos
el lunes 2 y el lunes 16; diciembre, el martes 8 y el viernes 25; 2027, el viernes 1 de enero y
el lunes 11 de enero.
"""

import random
from datetime import date, timedelta

import holidays
import pytest

from app.services.scheduling import testing_business_days as days_in_testing

_CO = holidays.country_holidays("CO", years=range(1999, 2102))


def naive(entered_on, until):
    """Referencia ingenua día a día: días hábiles en (entered_on, until]."""
    total, day = 0, entered_on + timedelta(days=1)
    while day <= until:
        total += day.weekday() < 5 and day not in _CO
        day += timedelta(days=1)
    return total


def test_entering_today_is_zero_days():
    assert days_in_testing(date(2026, 11, 17), date(2026, 11, 17)) == 0


def test_one_business_day_later_is_one_day():
    assert days_in_testing(date(2026, 11, 17), date(2026, 11, 18)) == 1


def test_two_business_days_later_is_two_days():
    assert days_in_testing(date(2026, 11, 11), date(2026, 11, 13)) == 2


def test_friday_to_tuesday_with_a_holiday_monday_is_one_day():
    # Ingreso el viernes 13; 14 y 15 son fin de semana, el 16 festivo y el 17 cuenta.
    assert days_in_testing(date(2026, 11, 13), date(2026, 11, 17)) == 1


@pytest.mark.parametrize(
    ("entered_on", "until"),
    [
        (date(2026, 11, 13), date(2026, 11, 14)),  # sábado
        (date(2026, 11, 13), date(2026, 11, 15)),  # domingo
        (date(2026, 11, 13), date(2026, 11, 16)),  # lunes festivo
        (date(2026, 12, 7), date(2026, 12, 8)),  # festivo entre semana
    ],
)
def test_weekends_and_holidays_do_not_count(entered_on, until):
    assert days_in_testing(entered_on, until) == 0


def test_entering_on_a_weekend_or_a_holiday():
    assert days_in_testing(date(2026, 11, 14), date(2026, 11, 17)) == 1  # sábado
    assert days_in_testing(date(2026, 11, 16), date(2026, 11, 17)) == 1  # festivo
    assert days_in_testing(date(2026, 11, 16), date(2026, 11, 16)) == 0


def test_a_friday_to_the_next_monday_is_one_day():
    assert days_in_testing(date(2026, 11, 20), date(2026, 11, 23)) == 1


@pytest.mark.parametrize("until", [date(2026, 11, 12), date(2026, 11, 1), date(2020, 1, 1)])
def test_until_before_the_entry_is_zero(until):
    assert days_in_testing(date(2026, 11, 13), until) == 0


@pytest.mark.parametrize(
    ("entered_on", "until", "expected"),
    [
        # 25 festivo, 26 y 27 fin de semana, 28 a 31 (4), 1 de enero festivo, 2 y 3 fin de
        # semana, lunes 4 (1).
        (date(2026, 12, 24), date(2027, 1, 4), 5),
        # 1 festivo, 4 a 8 (5), 11 festivo, 12 (1).
        (date(2026, 12, 31), date(2027, 1, 12), 6),
        (date(2027, 1, 8), date(2027, 1, 12), 1),  # el lunes 11 es festivo
        (date(2026, 12, 25), date(2027, 1, 1), 4),  # 28, 29, 30 y 31
    ],
)
def test_across_the_year_end(entered_on, until, expected):
    assert days_in_testing(entered_on, until) == expected


def test_random_ranges_match_a_day_by_day_reference():
    rng = random.Random(20261118)  # noqa: S311  (semilla fija; no es criptografía)
    for _ in range(500):
        entered_on = date(2000, 1, 3) + timedelta(days=rng.randint(0, 9500))
        until = entered_on + timedelta(days=rng.randint(-20, 90))
        assert days_in_testing(entered_on, until) == naive(entered_on, until), (
            entered_on,
            until,
        )


def test_long_ranges_of_years_match_a_day_by_day_reference():
    rng = random.Random(99)  # noqa: S311  (semilla fija; no es criptografía)
    for _ in range(30):
        entered_on = date(2000, 1, 1) + timedelta(days=rng.randint(0, 3000))
        until = entered_on + timedelta(days=rng.randint(365, 6000))
        assert days_in_testing(entered_on, until) == naive(entered_on, until), (
            entered_on,
            until,
        )
