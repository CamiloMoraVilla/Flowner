"""Fechas en español (`format_date_es`) y «hoy» en Bogotá (`clock.today`)."""

from datetime import UTC, date, datetime

import pytest

from app import clock
from app.services.dates_es import format_date_es
from tests.conftest import FakeClock


def test_example_from_design() -> None:
    assert format_date_es(date(2026, 11, 18)) == "miércoles 18 de noviembre de 2026"


@pytest.mark.parametrize(
    ("month", "name"),
    [
        (1, "enero"),
        (2, "febrero"),
        (3, "marzo"),
        (4, "abril"),
        (5, "mayo"),
        (6, "junio"),
        (7, "julio"),
        (8, "agosto"),
        (9, "septiembre"),
        (10, "octubre"),
        (11, "noviembre"),
        (12, "diciembre"),
    ],
)
def test_all_twelve_months(month: int, name: str) -> None:
    assert format_date_es(date(2026, month, 15)).split()[3] == name


@pytest.mark.parametrize(
    ("day", "name"),
    [
        (16, "lunes"),
        (17, "martes"),
        (18, "miércoles"),
        (19, "jueves"),
        (20, "viernes"),
        (21, "sábado"),
        (22, "domingo"),
    ],
)
def test_all_seven_weekdays(day: int, name: str) -> None:
    assert format_date_es(date(2026, 11, day)).split()[0] == name


def test_single_digit_day_has_no_leading_zero() -> None:
    assert format_date_es(date(2026, 12, 8)) == "martes 8 de diciembre de 2026"
    assert format_date_es(date(2027, 1, 1)) == "viernes 1 de enero de 2027"


def test_leap_day() -> None:
    assert format_date_es(date(2028, 2, 29)) == "martes 29 de febrero de 2028"


def test_datetime_is_rejected() -> None:
    with pytest.raises(TypeError):
        format_date_es(datetime(2026, 11, 18, 9, 0))  # type: ignore[arg-type]


def test_non_date_is_rejected() -> None:
    with pytest.raises(TypeError):
        format_date_es("2026-11-18")  # type: ignore[arg-type]


def test_today_same_day_in_bogota(fake_clock: FakeClock) -> None:
    # 09:00 UTC son las 04:00 en Bogotá (UTC-5): el mismo día.
    assert fake_clock.now() == datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
    assert clock.today() == date(2026, 11, 16)


def test_today_still_previous_day_in_bogota(fake_clock: FakeClock) -> None:
    # 03:00 UTC del día siguiente son las 22:00 del día anterior en Bogotá.
    fake_clock.advance(hours=18)
    assert fake_clock.now() == datetime(2026, 11, 17, 3, 0, tzinfo=UTC)
    assert clock.today() == date(2026, 11, 16)


def test_today_changes_at_midnight_bogota(fake_clock: FakeClock) -> None:
    # 05:00 UTC son las 00:00 en Bogotá: empieza el día siguiente.
    fake_clock.advance(hours=20)
    assert fake_clock.now() == datetime(2026, 11, 17, 5, 0, tzinfo=UTC)
    assert clock.today() == date(2026, 11, 17)


def test_short_date_and_month_year_labels_for_the_dashboard():
    from datetime import date

    from app.services.dates_es import format_month_year_es, format_short_date_es

    assert format_short_date_es(date(2026, 11, 17)) == "17 nov"
    assert format_short_date_es(date(2026, 1, 5)) == "5 ene"
    assert format_month_year_es(date(2026, 11, 1)) == "nov 2026"
    assert [format_month_year_es(date(2026, m, 1))[:3] for m in range(1, 13)] == [
        "ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic",
    ]  # fmt: skip
    with pytest.raises(TypeError):
        format_short_date_es("2026-11-17")  # type: ignore[arg-type]
