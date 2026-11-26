"""Pruebas del calendario laboral de Colombia (H1).

La lista de festivos de abajo se escribió a mano, a partir de las reglas de la Ley 51 de 1983
(traslado al lunes) y de la Semana Santa de cada año, para que sea independiente de la librería
`holidays`: si la librería o la ley cambian, estas pruebas fallan y se decide qué hacer.
"""

from datetime import date, datetime, timedelta

import pytest

from app.services import workdays
from app.services.workdays import (
    MAX_BUSINESS_DAYS,
    business_days_between,
    count_business_days,
    holidays_of,
    is_business_day,
    next_business_day,
    nth_business_day,
)

# Festivo de la Virgen de Chiquinquirá (9 de julio, trasladado al lunes), Ley 2578 de 2026.
# Se separa para que una decisión de la Corte Constitucional sea fácil de aplicar.
# Verificación a 2026-11-13: la Secretaría del Senado lista la ley (ley_2578_2026.html) y la
# Cámara de Representantes anunció el traslado al lunes 13 de julio de 2026
# (camara.gov.co, nota del 17-06-2026). No se pudo leer el texto completo de la ley (el servidor
# del Senado rechazó la conexión y el PDF de la Presidencia llegó vacío): pendiente confirmar el
# traslado al lunes en el texto oficial, y vigilar una posible demanda ante la Corte.
CHIQUINQUIRA = {
    2026: date(2026, 7, 13),
    2027: date(2027, 7, 12),
}

OFFICIAL_BASE = {
    2026: {
        date(2026, 1, 1),  # Año Nuevo
        date(2026, 1, 12),  # Reyes Magos (trasladado)
        date(2026, 3, 23),  # San José (trasladado)
        date(2026, 4, 2),  # Jueves Santo
        date(2026, 4, 3),  # Viernes Santo
        date(2026, 5, 1),  # Día del Trabajo
        date(2026, 5, 18),  # Ascensión (trasladado)
        date(2026, 6, 8),  # Corpus Christi (trasladado)
        date(2026, 6, 15),  # Sagrado Corazón (trasladado)
        date(2026, 6, 29),  # San Pedro y San Pablo
        date(2026, 7, 20),  # Independencia
        date(2026, 8, 7),  # Batalla de Boyacá
        date(2026, 8, 17),  # Asunción (trasladado)
        date(2026, 10, 12),  # Día de la Raza
        date(2026, 11, 2),  # Todos los Santos (trasladado)
        date(2026, 11, 16),  # Independencia de Cartagena (trasladado)
        date(2026, 12, 8),  # Inmaculada Concepción
        date(2026, 12, 25),  # Navidad
    },
    2027: {
        date(2027, 1, 1),  # Año Nuevo
        date(2027, 1, 11),  # Reyes Magos (trasladado)
        date(2027, 3, 22),  # San José (trasladado)
        date(2027, 3, 25),  # Jueves Santo
        date(2027, 3, 26),  # Viernes Santo
        date(2027, 5, 1),  # Día del Trabajo (sábado)
        date(2027, 5, 10),  # Ascensión (trasladado)
        date(2027, 5, 31),  # Corpus Christi (trasladado)
        date(2027, 6, 7),  # Sagrado Corazón (trasladado)
        date(2027, 7, 5),  # San Pedro y San Pablo (trasladado)
        date(2027, 7, 20),  # Independencia
        date(2027, 8, 7),  # Batalla de Boyacá (sábado)
        date(2027, 8, 16),  # Asunción (trasladado)
        date(2027, 10, 18),  # Día de la Raza (trasladado)
        date(2027, 11, 1),  # Todos los Santos
        date(2027, 11, 15),  # Independencia de Cartagena (trasladado)
        date(2027, 12, 8),  # Inmaculada Concepción
        date(2027, 12, 25),  # Navidad (sábado)
    },
}


@pytest.mark.parametrize("year", [2026, 2027])
def test_holidays_match_official_calendar(year):
    expected = OFFICIAL_BASE[year] | {CHIQUINQUIRA[year]}
    assert holidays_of(year) == expected
    assert len(holidays_of(year)) == 19


def test_holidays_are_cached_per_year():
    assert holidays_of(2026) is holidays_of(2026)


# --- ¿Es día hábil? ---------------------------------------------------------------------------


def test_weekdays_are_business_days_and_weekends_are_not():
    assert is_business_day(date(2026, 11, 13))  # viernes
    assert not is_business_day(date(2026, 11, 14))  # sábado
    assert not is_business_day(date(2026, 11, 15))  # domingo


def test_holiday_on_a_weekday_is_not_a_business_day():
    assert not is_business_day(date(2026, 11, 16))  # lunes festivo trasladado
    assert not is_business_day(date(2026, 7, 13))  # lunes, Chiquinquirá
    assert is_business_day(date(2026, 11, 17))


# --- Inicio ajustado --------------------------------------------------------------------------


def test_next_business_day_keeps_a_business_day():
    assert next_business_day(date(2026, 11, 13)) == date(2026, 11, 13)


def test_start_on_saturday_or_sunday_moves_to_monday():
    assert next_business_day(date(2026, 11, 7)) == date(2026, 11, 9)  # sábado
    assert next_business_day(date(2026, 11, 8)) == date(2026, 11, 9)  # domingo


def test_start_on_holiday_moves_to_next_business_day():
    assert next_business_day(date(2026, 11, 16)) == date(2026, 11, 17)


def test_start_on_weekend_before_holiday_monday_skips_the_holiday():
    # sábado 14 de noviembre de 2026; el lunes 16 es festivo
    assert next_business_day(date(2026, 11, 14)) == date(2026, 11, 17)


# --- Día hábil número N -----------------------------------------------------------------------


def test_first_business_day_is_the_adjusted_start():
    assert nth_business_day(date(2026, 11, 13), 1) == date(2026, 11, 13)
    assert nth_business_day(date(2026, 11, 14), 1) == date(2026, 11, 17)


def test_category_1_from_monday_ends_wednesday():
    # 3 días hábiles: lun, mar, mié
    assert nth_business_day(date(2026, 11, 2 + 7), 3) == date(2026, 11, 11)


def test_category_2_from_monday_ends_next_monday():
    # 6 días hábiles: lun, mar, mié, jue, vie, lun (sin festivos de por medio)
    assert nth_business_day(date(2026, 9, 7), 6) == date(2026, 9, 14)


def test_task_crossing_a_monday_holiday_skips_it():
    # Inicio jueves 12 de noviembre de 2026, 4 días:
    # jue 12, vie 13, mar 17 (el lunes 16 es festivo) y mié 18
    assert nth_business_day(date(2026, 11, 12), 4) == date(2026, 11, 18)


def test_task_crossing_easter_week_skips_thursday_and_friday():
    # Inicio miércoles 1 de abril de 2026; Jueves y Viernes Santo son 2 y 3.
    # mié 1, lun 6, mar 7
    assert nth_business_day(date(2026, 4, 1), 3) == date(2026, 4, 7)


def test_task_crossing_the_new_year():
    # Inicio lunes 21 de diciembre de 2026, 8 días hábiles:
    # 21, 22, 23, 24, (25 festivo) 28, 29, 30, 31, (1 de enero festivo) -> octavo es el 31
    assert nth_business_day(date(2026, 12, 21), 8) == date(2026, 12, 31)
    # Un día más cruza el año: viernes 1 de enero festivo, sigue lunes 4
    assert nth_business_day(date(2026, 12, 21), 9) == date(2027, 1, 4)


def test_saturday_holiday_does_not_remove_an_extra_business_day():
    # 25 de diciembre de 2027 es sábado: del lunes 20 al viernes 24 hay 5 días hábiles
    assert nth_business_day(date(2027, 12, 20), 5) == date(2027, 12, 24)
    assert nth_business_day(date(2027, 12, 20), 6) == date(2027, 12, 27)


def test_new_holiday_in_july_2027_is_skipped():
    # El lunes 12 de julio de 2027 es festivo (Chiquinquirá):
    # desde el viernes 9, el día 2 es el martes 13
    assert nth_business_day(date(2027, 7, 9), 2) == date(2027, 7, 13)


# --- Rangos y conteo --------------------------------------------------------------------------


def test_business_days_between_is_inclusive_and_skips_non_business_days():
    days = business_days_between(date(2026, 11, 12), date(2026, 11, 18))
    assert days == [
        date(2026, 11, 12),
        date(2026, 11, 13),
        date(2026, 11, 17),
        date(2026, 11, 18),
    ]


def test_business_days_between_same_day():
    assert business_days_between(date(2026, 11, 13), date(2026, 11, 13)) == [date(2026, 11, 13)]
    assert business_days_between(date(2026, 11, 14), date(2026, 11, 14)) == []


def test_business_days_between_empty_when_end_before_start():
    assert business_days_between(date(2026, 11, 18), date(2026, 11, 12)) == []


def test_count_business_days_matches_the_list():
    assert count_business_days(date(2026, 11, 12), date(2026, 11, 18)) == 4


def test_pause_counter_over_two_weeks():
    # Pausa del jueves 12 de noviembre al jueves 19 de noviembre de 2026 (el 16 es festivo)
    assert count_business_days(date(2026, 11, 12), date(2026, 11, 19)) == 5


def test_count_business_days_accepts_long_spans_and_adds_up_by_chunks():
    start, end = date(2000, 1, 3), date(2025, 1, 3)  # 25 años: más que el tope de la lista
    middle = date(2012, 6, 15)
    assert count_business_days(start, end) == count_business_days(
        start, middle
    ) + count_business_days(date(2012, 6, 16), end)


def test_count_business_days_cap_is_120_years_but_the_list_keeps_7300_days():
    start = date(2000, 1, 3)
    count_business_days(start, start + timedelta(days=43830))  # justo en el tope: se acepta
    with pytest.raises(ValueError, match="43830"):
        count_business_days(start, start + timedelta(days=43831))
    with pytest.raises(ValueError, match="7300"):
        business_days_between(start, start + timedelta(days=7301))


# --- Validación de entradas -------------------------------------------------------------------


def test_n_must_be_positive():
    with pytest.raises(ValueError, match="mayor"):
        nth_business_day(date(2026, 11, 13), 0)
    with pytest.raises(ValueError, match="mayor"):
        nth_business_day(date(2026, 11, 13), -3)


def test_n_has_an_upper_bound():
    nth_business_day(date(2026, 11, 13), MAX_BUSINESS_DAYS)
    with pytest.raises(ValueError, match="máximo"):
        nth_business_day(date(2026, 11, 13), MAX_BUSINESS_DAYS + 1)


def test_range_has_an_upper_bound():
    with pytest.raises(ValueError, match="máximo"):
        business_days_between(date(2026, 1, 1), date(2066, 1, 1))


def test_n_must_be_an_integer():
    with pytest.raises(TypeError):
        nth_business_day(date(2026, 11, 13), 2.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        nth_business_day(date(2026, 11, 13), True)  # type: ignore[arg-type]


def test_datetime_is_rejected_only_date_is_accepted():
    now = datetime(2026, 11, 13, 10, 30)
    for func in (is_business_day, next_business_day):
        with pytest.raises(TypeError):
            func(now)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        nth_business_day(now, 1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        business_days_between(now, date(2026, 11, 20))  # type: ignore[arg-type]


def test_non_date_values_are_rejected():
    with pytest.raises(TypeError):
        is_business_day("2026-11-13")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        is_business_day(None)  # type: ignore[arg-type]


def test_module_exposes_the_documented_cap():
    assert workdays.MAX_BUSINESS_DAYS == 3650
