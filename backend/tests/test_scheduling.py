"""Pruebas del cálculo de fechas de las tareas (H3): `app/services/scheduling.py`.

Las fechas esperadas se calcularon a mano con el calendario de Colombia 2026-2027, no con la función
bajo prueba. Referencias que se usan abajo (festivos entre paréntesis):

- noviembre de 2026: lunes 2 (festivo), 9, 16 (festivo), 23 y 30; diciembre: lunes 7, martes 8
  (festivo), lunes 14, 21 y 28; viernes 25 (festivo).
- enero de 2027: viernes 1 (festivo), lunes 4, lunes 11 (festivo).
- 25 de diciembre de 2027 es sábado (festivo en fin de semana); el lunes 20 inicia esa semana.

Los helpers de `workdays` solo se usan para propiedades y topes, nunca para el valor esperado de un
ejemplo escrito a mano.
"""

from datetime import date, datetime, timedelta

import pytest

from app.services.scheduling import (
    CATEGORY_DAYS,
    MAX_ACTIVE_TASKS,
    compute_end_date,
    development_days,
    first_conflict_day,
    occupied_days,
    paused_business_days,
)
from app.services.workdays import count_business_days, is_business_day, next_business_day

NOW = datetime(2026, 11, 13, 10, 30)


# --- Constantes -------------------------------------------------------------------------------


def test_constants_match_the_design():
    assert CATEGORY_DAYS == {1: 3, 2: 6, 3: 9, 4: 12}
    assert MAX_ACTIVE_TASKS == 3


# --- Días de desarrollo -----------------------------------------------------------------------


@pytest.mark.parametrize(("category", "expected"), [(1, 3), (2, 6), (3, 9), (4, 12)])
def test_task_days_come_from_the_category(category, expected):
    assert development_days("bot", category, None) == expected


@pytest.mark.parametrize("fix_days", [1, 2, 5, 3650])
def test_fix_days_are_used_as_given(fix_days):
    assert development_days("fix", None, fix_days) == fix_days


@pytest.mark.parametrize(
    ("task_type", "category", "fix_days"),
    [
        ("bot", None, None),  # tarea sin categoría
        ("bot", 0, None),
        ("bot", 5, None),
        ("bot", -1, None),
        ("bot", 2, 4),  # tarea con días de Fix
        ("bot", None, 4),
        ("fix", None, None),  # Fix sin días
        ("fix", 2, None),  # Fix con categoría y sin días
        ("fix", 2, 4),  # Fix con ambos
        ("fix", None, 0),
        ("fix", None, -1),
        ("fix", None, 3651),
    ],
)
def test_incoherent_combinations_are_rejected(task_type, category, fix_days):
    with pytest.raises(ValueError):
        development_days(task_type, category, fix_days)


@pytest.mark.parametrize("task_type", ["bug", "", "TASK", "Fix", None, 1])
def test_unknown_type_is_rejected(task_type):
    with pytest.raises(ValueError):
        development_days(task_type, 1, None)
    with pytest.raises(ValueError):
        development_days(task_type, None, 3)


def test_bool_is_not_a_valid_integer():
    with pytest.raises(ValueError):
        development_days("bot", True, None)  # True == 1 pero no es una categoría
    with pytest.raises(ValueError):
        development_days("fix", None, True)
    with pytest.raises(ValueError):
        development_days("fix", None, False)


# --- Fecha de fin: ejemplos del diseño --------------------------------------------------------


def test_category_1_from_monday_ends_wednesday():
    # 3 días: lun 9, mar 10, mié 11 de noviembre de 2026
    assert compute_end_date(date(2026, 11, 9), 3) == date(2026, 11, 11)


def test_category_2_from_monday_ends_next_monday():
    # 6 días: lun 23, mar 24, mié 25, jue 26, vie 27, lun 30 de noviembre de 2026
    assert compute_end_date(date(2026, 11, 23), 6) == date(2026, 11, 30)


def test_category_2_with_pause_thursday_to_monday_ends_next_wednesday():
    # Trabaja lun 23, mar 24, mié 25; pausa jue 26 y vie 27; retoma lun 30, mar 1, mié 2.
    pauses = [(date(2026, 11, 26), date(2026, 11, 30))]
    assert compute_end_date(date(2026, 11, 23), 6, pauses) == date(2026, 12, 2)


def test_one_day_task_ends_on_its_start():
    assert compute_end_date(date(2026, 11, 9), 1) == date(2026, 11, 9)


# --- Fecha de fin: inicio en día no hábil -----------------------------------------------------


def test_start_on_saturday_counts_the_next_monday_as_day_one():
    assert compute_end_date(date(2026, 11, 7), 1) == date(2026, 11, 9)
    assert compute_end_date(date(2026, 11, 7), 3) == date(2026, 11, 11)


def test_start_on_sunday_counts_the_next_monday_as_day_one():
    assert compute_end_date(date(2026, 11, 8), 2) == date(2026, 11, 10)


def test_start_on_holiday_moves_to_the_next_business_day():
    # Lunes 16 de noviembre de 2026 es festivo: día 1 = martes 17.
    assert compute_end_date(date(2026, 11, 16), 1) == date(2026, 11, 17)
    assert compute_end_date(date(2026, 11, 16), 3) == date(2026, 11, 19)


def test_start_on_saturday_before_a_holiday_monday_skips_it():
    assert compute_end_date(date(2026, 11, 14), 1) == date(2026, 11, 17)


def test_start_on_new_year_holiday_moves_to_monday():
    # Viernes 1 de enero de 2027 festivo: día 1 = lunes 4.
    assert compute_end_date(date(2027, 1, 1), 1) == date(2027, 1, 4)


def test_start_on_weekend_before_monday_holiday_skips_both():
    # Sábado 9 de enero de 2027; el lunes 11 es festivo: día 1 = martes 12, día 2 = miércoles 13.
    assert compute_end_date(date(2027, 1, 9), 1) == date(2027, 1, 12)
    assert compute_end_date(date(2027, 1, 9), 2) == date(2027, 1, 13)


def test_start_on_christmas_friday_holiday_moves_to_monday():
    assert compute_end_date(date(2026, 12, 25), 1) == date(2026, 12, 28)


# --- Fecha de fin: festivos y cambio de año ---------------------------------------------------


def test_task_crossing_a_monday_holiday_skips_it():
    # jue 12, vie 13, (lun 16 festivo) mar 17, mié 18
    assert compute_end_date(date(2026, 11, 12), 4) == date(2026, 11, 18)


def test_task_crossing_a_midweek_holiday_skips_it():
    # Martes 8 de diciembre de 2026 es festivo: lun 7, mié 9, jue 10
    assert compute_end_date(date(2026, 12, 7), 3) == date(2026, 12, 10)


def test_task_crossing_christmas_and_new_year():
    # lun 21, 22, 23, 24, (25 festivo) 28, 29, 30, 31 -> el día 8 es el 31 de diciembre
    assert compute_end_date(date(2026, 12, 21), 8) == date(2026, 12, 31)
    # (1 de enero festivo, sáb 2, dom 3) lun 4 de enero de 2027
    assert compute_end_date(date(2026, 12, 21), 9) == date(2027, 1, 4)
    assert compute_end_date(date(2026, 12, 21), 10) == date(2027, 1, 5)


def test_task_starting_on_the_last_week_of_the_year_ends_in_january():
    # lun 28, mar 29, mié 30, jue 31 de diciembre de 2026
    assert compute_end_date(date(2026, 12, 28), 4) == date(2026, 12, 31)
    assert compute_end_date(date(2026, 12, 28), 5) == date(2027, 1, 4)


def test_task_crossing_a_holiday_that_falls_on_saturday():
    # 25 de diciembre de 2027 es sábado: lun 20 a vie 24 son 5 días hábiles
    assert compute_end_date(date(2027, 12, 20), 5) == date(2027, 12, 24)
    assert compute_end_date(date(2027, 12, 20), 6) == date(2027, 12, 27)


def test_task_crossing_the_january_2027_holiday():
    # jue 7, vie 8, (lun 11 festivo) mar 12
    assert compute_end_date(date(2027, 1, 7), 3) == date(2027, 1, 12)


# --- Fecha de fin: pausas ---------------------------------------------------------------------


def test_repeated_pauses_are_all_discounted():
    # Trabaja lun 23 (1); pausa mar 24; mié 25 (2); pausa jue 26; vie 27 (3); lun 30 (4);
    # mar 1 (5); mié 2 de diciembre (6).
    pauses = [
        (date(2026, 11, 24), date(2026, 11, 25)),
        (date(2026, 11, 26), date(2026, 11, 27)),
    ]
    assert compute_end_date(date(2026, 11, 23), 6, pauses) == date(2026, 12, 2)


def test_pause_that_resumes_on_a_holiday_continues_on_the_next_business_day():
    # Trabaja lun 9, mar 10, mié 11 (3); pausa jue 12 y vie 13; retoma el lun 16 (festivo):
    # mar 17 (4), mié 18 (5), jue 19 (6).
    pauses = [(date(2026, 11, 12), date(2026, 11, 16))]
    assert compute_end_date(date(2026, 11, 9), 6, pauses) == date(2026, 11, 19)


def test_pause_across_the_new_year():
    # lun 28 (1); pausa mar 29, mié 30, jue 31 (y festivo 1 de enero); retoma lun 4 (2),
    # mar 5 (3), mié 6 de enero de 2027 (4).
    pauses = [(date(2026, 12, 29), date(2027, 1, 4))]
    assert compute_end_date(date(2026, 12, 28), 4, pauses) == date(2027, 1, 6)


def test_pause_that_starts_on_the_first_day_delays_the_start():
    # Pausa lun 23 y mar 24; mié 25 es el día 1.
    pauses = [(date(2026, 11, 23), date(2026, 11, 25))]
    assert compute_end_date(date(2026, 11, 23), 1, pauses) == date(2026, 11, 25)


def test_pause_after_the_end_does_not_change_it():
    pauses = [(date(2026, 11, 19), date(2026, 11, 23))]
    assert compute_end_date(date(2026, 11, 9), 3, pauses) == date(2026, 11, 11)


def test_pause_before_the_start_does_not_change_the_end():
    pauses = [(date(2026, 11, 3), date(2026, 11, 9))]
    assert compute_end_date(date(2026, 11, 23), 3, pauses) == date(2026, 11, 25)


def test_pause_that_starts_before_the_start_still_covers_it():
    # Pausa vie 20 a mar 24 (días 20..24); lun 23 y mar 24 están pausados:
    # mié 25 (1), jue 26 (2), vie 27 (3).
    pauses = [(date(2026, 11, 20), date(2026, 11, 25))]
    assert compute_end_date(date(2026, 11, 23), 3, pauses) == date(2026, 11, 27)


def test_pause_on_a_weekend_does_not_consume_days():
    # Pausa sábado 28 a lunes 30: solo cubre sábado y domingo, que ya no se trabajan.
    pauses = [(date(2026, 11, 28), date(2026, 11, 30))]
    assert compute_end_date(date(2026, 11, 23), 6, pauses) == date(2026, 11, 30)


def test_pause_on_a_holiday_does_not_consume_days():
    # Pausa del sábado 14 al martes 17 (cubre sáb, dom y el lunes festivo 16): el día 17 trabaja.
    pauses = [(date(2026, 11, 14), date(2026, 11, 17))]
    assert compute_end_date(date(2026, 11, 12), 4, pauses) == date(2026, 11, 18)


def test_overlapping_pauses_count_each_day_once():
    # Pausa 1 cubre 24, 25, 26; pausa 2 cubre 25 a 29. Unión: 24..29.
    # lun 23 (1), lun 30 (2), mar 1 de diciembre (3).
    pauses = [
        (date(2026, 11, 24), date(2026, 11, 27)),
        (date(2026, 11, 25), date(2026, 11, 30)),
    ]
    assert compute_end_date(date(2026, 11, 23), 3, pauses) == date(2026, 12, 1)


def test_unordered_pauses_give_the_same_result():
    pauses = [
        (date(2026, 11, 25), date(2026, 11, 30)),
        (date(2026, 11, 24), date(2026, 11, 27)),
    ]
    assert compute_end_date(date(2026, 11, 23), 3, pauses) == date(2026, 12, 1)
    assert compute_end_date(date(2026, 11, 23), 3, reversed(pauses)) == date(2026, 12, 1)


def test_nested_pauses_count_once():
    pauses = [
        (date(2026, 11, 25), date(2026, 11, 26)),
        (date(2026, 11, 24), date(2026, 11, 30)),
    ]
    assert compute_end_date(date(2026, 11, 23), 3, pauses) == date(2026, 12, 1)


def test_identical_pauses_count_once():
    pause = (date(2026, 11, 26), date(2026, 11, 30))
    assert compute_end_date(date(2026, 11, 23), 6, [pause, pause]) == date(2026, 12, 2)


def test_open_pause_returns_none():
    pauses = [(date(2026, 11, 25), None)]
    assert compute_end_date(date(2026, 11, 23), 6, pauses) is None


def test_open_pause_returns_none_even_if_the_count_already_reached_the_end():
    # El día 1 (lun 23) llega antes de la pausa abierta del mié 25, pero igual no hay fin.
    pauses = [(date(2026, 11, 25), None)]
    assert compute_end_date(date(2026, 11, 23), 1, pauses) is None


def test_open_pause_before_the_start_returns_none():
    assert compute_end_date(date(2026, 11, 23), 1, [(date(2026, 11, 20), None)]) is None


def test_open_pause_among_closed_pauses_returns_none():
    pauses = [
        (date(2026, 11, 24), date(2026, 11, 25)),
        (date(2026, 11, 27), None),
    ]
    assert compute_end_date(date(2026, 11, 23), 3, pauses) is None


def test_no_pauses_argument_and_empty_pauses_are_the_same():
    assert compute_end_date(date(2026, 11, 9), 3, []) == compute_end_date(date(2026, 11, 9), 3)
    assert compute_end_date(date(2026, 11, 9), 3, ()) == date(2026, 11, 11)


# --- Fecha de fin: validaciones ---------------------------------------------------------------


@pytest.mark.parametrize("days", [0, -1, -100, 3651, True, False, 3.0, 2.5])
def test_invalid_days_are_rejected(days):
    with pytest.raises(ValueError):
        compute_end_date(date(2026, 11, 9), days)


def test_days_upper_bound_is_accepted():
    start = date(2026, 11, 9)
    end = compute_end_date(start, 3650)
    assert end is not None
    assert is_business_day(end)
    assert count_business_days(start, end) == 3650


@pytest.mark.parametrize("delta", [0, -1])
def test_pause_resumed_on_or_before_it_starts_is_rejected(delta):
    paused_on = date(2026, 11, 25)
    with pytest.raises(ValueError):
        compute_end_date(date(2026, 11, 23), 3, [(paused_on, paused_on + timedelta(days=delta))])


def test_invalid_pause_is_rejected_even_when_it_is_irrelevant():
    pauses = [(date(2026, 11, 3), date(2026, 11, 2))]  # lejos del inicio y al revés
    with pytest.raises(ValueError):
        compute_end_date(date(2026, 11, 23), 3, pauses)


def test_datetime_is_rejected():
    with pytest.raises(TypeError):
        compute_end_date(NOW, 3)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        compute_end_date(date(2026, 11, 9), 3, [(NOW, date(2026, 11, 30))])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        compute_end_date(date(2026, 11, 9), 3, [(date(2026, 11, 12), NOW)])  # type: ignore[list-item]


def test_non_date_start_is_rejected():
    with pytest.raises(TypeError):
        compute_end_date("2026-11-09", 3)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        compute_end_date(None, 3)  # type: ignore[arg-type]


def test_end_more_than_7300_days_after_the_start_is_rejected():
    # Una pausa que dura más de 20 años empuja el fin más allá del tope de calendario.
    start = date(2026, 11, 9)
    with pytest.raises(ValueError):
        compute_end_date(start, 1, [(start, start + timedelta(days=8000))])


def test_calendar_span_cap_is_exactly_7300_days():
    # Se busca un inicio hábil cuyo día +7300 también sea hábil.
    start = date(2026, 11, 9)
    while not (is_business_day(start) and is_business_day(start + timedelta(days=7300))):
        start += timedelta(days=1)
    limit = start + timedelta(days=7300)
    # El fin cae exactamente a 7300 días: se acepta.
    assert compute_end_date(start, 1, [(start, limit)]) == limit
    # Un día más de pausa deja el fin a más de 7300 días: se rechaza.
    with pytest.raises(ValueError):
        compute_end_date(start, 1, [(start, limit + timedelta(days=1))])


# --- Días ocupados ----------------------------------------------------------------------------


def test_occupied_days_without_pauses_are_the_business_days_of_the_range():
    # jue 12, vie 13, (lun 16 festivo) mar 17, mié 18
    assert occupied_days(date(2026, 11, 12), date(2026, 11, 18)) == [
        date(2026, 11, 12),
        date(2026, 11, 13),
        date(2026, 11, 17),
        date(2026, 11, 18),
    ]


def test_occupied_days_single_day():
    assert occupied_days(date(2026, 11, 9), date(2026, 11, 9)) == [date(2026, 11, 9)]


def test_occupied_days_start_on_a_non_business_day_uses_the_adjusted_start():
    # Sábado 14 -> el inicio ajustado es el martes 17.
    assert occupied_days(date(2026, 11, 14), date(2026, 11, 18)) == [
        date(2026, 11, 17),
        date(2026, 11, 18),
    ]


def test_occupied_days_skip_the_paused_days():
    pauses = [(date(2026, 11, 26), date(2026, 11, 30))]
    assert occupied_days(date(2026, 11, 23), date(2026, 12, 2), pauses) == [
        date(2026, 11, 23),
        date(2026, 11, 24),
        date(2026, 11, 25),
        date(2026, 11, 30),
        date(2026, 12, 1),
        date(2026, 12, 2),
    ]


def test_occupied_days_with_overlapping_and_unordered_pauses():
    pauses = [
        (date(2026, 11, 25), date(2026, 11, 30)),
        (date(2026, 11, 24), date(2026, 11, 27)),
    ]
    assert occupied_days(date(2026, 11, 23), date(2026, 12, 1), pauses) == [
        date(2026, 11, 23),
        date(2026, 11, 30),
        date(2026, 12, 1),
    ]


def test_occupied_days_pause_on_a_weekend_changes_nothing():
    pauses = [(date(2026, 11, 28), date(2026, 11, 30))]
    assert occupied_days(date(2026, 11, 27), date(2026, 11, 30), pauses) == [
        date(2026, 11, 27),
        date(2026, 11, 30),
    ]


def test_occupied_days_pause_before_the_start_changes_nothing():
    pauses = [(date(2026, 11, 3), date(2026, 11, 9))]
    assert occupied_days(date(2026, 11, 23), date(2026, 11, 24), pauses) == [
        date(2026, 11, 23),
        date(2026, 11, 24),
    ]


def test_occupied_days_pause_that_starts_before_the_start_covers_it():
    pauses = [(date(2026, 11, 20), date(2026, 11, 25))]
    assert occupied_days(date(2026, 11, 23), date(2026, 11, 26), pauses) == [
        date(2026, 11, 25),
        date(2026, 11, 26),
    ]


def test_occupied_days_end_before_the_start_is_empty():
    assert occupied_days(date(2026, 11, 23), date(2026, 11, 20)) == []


def test_occupied_days_end_before_the_adjusted_start_is_empty():
    # El sábado 14 se ajusta al martes 17, que es posterior al fin (domingo 15).
    assert occupied_days(date(2026, 11, 14), date(2026, 11, 15)) == []
    # El lunes 16 es festivo: el inicio ajustado es el 17.
    assert occupied_days(date(2026, 11, 16), date(2026, 11, 16)) == []


def test_occupied_days_open_pause_removes_every_day_from_it_to_the_end():
    pauses = [(date(2026, 11, 25), None)]
    assert occupied_days(date(2026, 11, 23), date(2026, 12, 2), pauses) == [
        date(2026, 11, 23),
        date(2026, 11, 24),
    ]


def test_occupied_days_open_pause_before_the_start_leaves_nothing():
    assert occupied_days(date(2026, 11, 23), date(2026, 11, 27), [(date(2026, 11, 20), None)]) == []


def test_occupied_days_open_pause_together_with_a_closed_one():
    pauses = [(date(2026, 11, 24), date(2026, 11, 25)), (date(2026, 11, 27), None)]
    assert occupied_days(date(2026, 11, 23), date(2026, 12, 2), pauses) == [
        date(2026, 11, 23),
        date(2026, 11, 25),
        date(2026, 11, 26),
    ]


def test_occupied_days_is_ascending_and_a_list():
    result = occupied_days(date(2026, 11, 9), date(2026, 12, 15))
    assert isinstance(result, list)
    assert result == sorted(result)
    assert len(result) == len(set(result))


def test_occupied_days_rejects_invalid_input():
    with pytest.raises(TypeError):
        occupied_days(NOW, date(2026, 11, 20))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        occupied_days(date(2026, 11, 9), NOW)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        occupied_days(
            date(2026, 11, 9), date(2026, 11, 20), [(date(2026, 11, 12), date(2026, 11, 12))]
        )


# --- Días hábiles en pausa --------------------------------------------------------------------


def test_closed_pause_counts_business_days_before_the_resume_day():
    # jue 26 y vie 27; el lunes 30 ya se trabaja
    assert paused_business_days(date(2026, 11, 26), date(2026, 11, 30), date(2026, 12, 31)) == 2


def test_closed_pause_of_two_weeks():
    # lun 23 a vie 4 de diciembre: 5 + 5 días hábiles
    assert paused_business_days(date(2026, 11, 23), date(2026, 12, 7), date(2026, 12, 31)) == 10


def test_closed_pause_over_the_december_holiday():
    # vie 4 (1), lun 7 (2), (mar 8 festivo), mié 9 (3); retoma el jueves 10
    assert paused_business_days(date(2026, 12, 4), date(2026, 12, 10), date(2026, 12, 31)) == 3


def test_closed_pause_with_a_holiday_in_the_middle():
    # vie 13 (1), (sáb, dom, lun 16 festivo); retoma el martes 17
    assert paused_business_days(date(2026, 11, 13), date(2026, 11, 17), date(2026, 12, 31)) == 1


def test_closed_pause_of_a_single_business_day():
    assert paused_business_days(date(2026, 11, 25), date(2026, 11, 26), date(2026, 12, 31)) == 1


def test_closed_pause_over_a_pure_weekend_is_zero():
    assert paused_business_days(date(2026, 11, 28), date(2026, 11, 30), date(2026, 12, 31)) == 0


def test_closed_pause_that_resumes_on_a_holiday():
    # jue 12 y vie 13; el sábado y el domingo no cuentan; retoma el festivo lunes 16
    assert paused_business_days(date(2026, 11, 12), date(2026, 11, 16), date(2026, 12, 31)) == 2


def test_closed_pause_with_today_before_it_is_zero():
    assert paused_business_days(date(2026, 11, 26), date(2026, 11, 30), date(2026, 11, 20)) == 0


def test_open_pause_counts_up_to_today_inclusive():
    # jue 26, vie 27, (sáb, dom) lun 30
    paused_on = date(2026, 11, 26)
    assert paused_business_days(paused_on, None, date(2026, 11, 26)) == 1
    assert paused_business_days(paused_on, None, date(2026, 11, 27)) == 2
    assert paused_business_days(paused_on, None, date(2026, 11, 30)) == 3


def test_open_pause_today_on_a_weekend_does_not_add_days():
    paused_on = date(2026, 11, 26)
    assert paused_business_days(paused_on, None, date(2026, 11, 28)) == 2
    assert paused_business_days(paused_on, None, date(2026, 11, 29)) == 2


def test_open_pause_with_a_holiday_in_the_middle():
    # vie 13 (1), lun 16 festivo, mar 17 (2)
    assert paused_business_days(date(2026, 11, 13), None, date(2026, 11, 17)) == 2


def test_open_pause_with_today_before_it_is_zero():
    assert paused_business_days(date(2026, 11, 26), None, date(2026, 11, 25)) == 0


def test_open_pause_over_a_pure_weekend_is_zero():
    assert paused_business_days(date(2026, 11, 28), None, date(2026, 11, 29)) == 0
    assert paused_business_days(date(2026, 11, 28), None, date(2026, 11, 28)) == 0


def test_open_pause_started_and_checked_the_same_business_day_counts_one():
    assert paused_business_days(date(2026, 11, 25), None, date(2026, 11, 25)) == 1


def test_paused_business_days_rejects_datetime():
    with pytest.raises(TypeError):
        paused_business_days(NOW, None, date(2026, 11, 30))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        paused_business_days(date(2026, 11, 26), NOW, date(2026, 11, 30))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        paused_business_days(date(2026, 11, 26), None, NOW)  # type: ignore[arg-type]


# --- Primer día en conflicto ------------------------------------------------------------------

MON, TUE, WED, THU = date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25), date(2026, 11, 26)


def test_no_conflict_when_other_tasks_are_below_the_limit():
    others = [[MON, TUE], [MON, TUE]]  # dos tareas cada día: la candidata sería la tercera
    assert first_conflict_day([MON, TUE], others) is None


def test_conflict_on_the_first_candidate_day():
    others = [[MON, TUE], [MON], [MON, WED]]
    assert first_conflict_day([MON, TUE, WED], others) == MON


def test_conflict_on_an_intermediate_day():
    others = [[MON, TUE, WED], [TUE, WED], [TUE]]
    assert first_conflict_day([MON, TUE, WED], others) == TUE


def test_conflict_on_the_last_candidate_day():
    others = [[WED], [WED], [WED]]
    assert first_conflict_day([MON, TUE, WED], others) == WED


def test_returns_the_first_conflict_when_there_are_several():
    others = [[TUE, WED], [TUE, WED], [TUE, WED]]
    assert first_conflict_day([MON, TUE, WED], others) == TUE


def test_unordered_candidates_still_give_the_earliest_conflict():
    others = [[TUE, WED], [TUE, WED], [TUE, WED]]
    assert first_conflict_day([WED, MON, TUE], others) == TUE


def test_days_outside_the_candidates_are_ignored():
    others = [[THU], [THU], [THU]]
    assert first_conflict_day([MON, TUE, WED], others) is None


def test_limit_of_one():
    assert first_conflict_day([MON, TUE], [[TUE]], limit=1) == TUE
    assert first_conflict_day([MON, TUE], [[THU]], limit=1) is None


def test_limit_of_two():
    others = [[MON, TUE], [TUE]]
    assert first_conflict_day([MON, TUE], others, limit=2) == TUE
    assert first_conflict_day([MON, TUE], others, limit=3) is None


def test_limit_larger_than_three():
    others = [[MON], [MON], [MON], [MON]]
    assert first_conflict_day([MON], others, limit=5) is None
    assert first_conflict_day([MON], others + [[MON]], limit=5) == MON


def test_default_limit_is_the_maximum_of_active_tasks():
    others = [[MON]] * MAX_ACTIVE_TASKS
    assert first_conflict_day([MON], others) == MON
    assert first_conflict_day([MON], others[:-1]) is None


def test_empty_inputs_give_no_conflict():
    assert first_conflict_day([], [[MON], [MON], [MON]]) is None
    assert first_conflict_day([MON, TUE], []) is None
    assert first_conflict_day([], []) is None
    assert first_conflict_day([MON], [[], [], []]) is None


def test_repeated_days_inside_one_task_count_once():
    # Una sola otra tarea que repite el lunes tres veces sigue siendo una tarea.
    assert first_conflict_day([MON], [[MON, MON, MON]]) is None
    assert first_conflict_day([MON], [[MON, MON], [MON, MON], [MON]]) == MON
    assert first_conflict_day([MON], [[MON, MON], [MON, MON]]) is None


def test_repeated_candidate_days_do_not_change_the_result():
    others = [[TUE], [TUE], [TUE]]
    assert first_conflict_day([MON, TUE, TUE, WED], others) == TUE


def test_accepts_any_iterable():
    others = ({MON}, (MON,), iter([MON]))
    assert first_conflict_day(iter([MON, TUE]), others) == MON
    generated = ([day for day in (MON, TUE)] for _ in range(3))
    assert first_conflict_day((day for day in (MON,)), generated) == MON


def test_first_conflict_rejects_datetime():
    with pytest.raises(TypeError):
        first_conflict_day([NOW], [[MON], [MON], [MON]])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        first_conflict_day([MON], [[NOW], [MON], [MON]])  # type: ignore[list-item]


# --- Propiedades (bucles ligeros) -------------------------------------------------------------


def _dates(first: date, last: date):
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def test_property_occupied_days_match_development_days():
    for start in _dates(date(2026, 11, 1), date(2027, 2, 28)):
        adjusted = next_business_day(start)
        for days in range(1, 13):
            end = compute_end_date(start, days)
            assert end is not None
            assert is_business_day(end), (start, days)
            assert end >= adjusted
            occupied = occupied_days(start, end)
            assert len(occupied) == days, (start, days)
            assert occupied[0] == adjusted
            assert occupied[-1] == end
            assert all(is_business_day(day) for day in occupied)
            assert occupied == sorted(set(occupied))


def test_property_a_closed_pause_never_advances_the_end():
    for start in _dates(date(2026, 11, 1), date(2027, 2, 28)):
        adjusted = next_business_day(start)
        for days in (1, 3, 6, 12):
            plain_end = compute_end_date(start, days)
            for offset in (0, 1, 3, 6):
                for length in (1, 2, 5, 9):
                    paused_on = start + timedelta(days=offset)
                    resumed_on = paused_on + timedelta(days=length)
                    pauses = [(paused_on, resumed_on)]
                    end = compute_end_date(start, days, pauses)
                    assert end is not None
                    assert end >= plain_end, (start, days, pauses)
                    assert is_business_day(end)
                    occupied = occupied_days(start, end, pauses)
                    assert len(occupied) == days, (start, days, pauses)
                    assert all(not (paused_on <= day < resumed_on) for day in occupied)
                    # Si la pausa interrumpe el trabajo, el fin se corre exactamente los días
                    # hábiles pausados (todos los días hábiles de [paused_on, resumed_on)).
                    if adjusted <= paused_on <= plain_end:
                        shift = paused_business_days(paused_on, resumed_on, resumed_on)
                        assert count_business_days(adjusted, end) == days + shift, (start, pauses)
                    else:
                        assert end == plain_end or paused_on < adjusted, (start, days, pauses)


def test_property_pause_split_in_two_equals_the_whole_pause():
    # Dos pausas contiguas (en cualquier orden) equivalen a una sola pausa.
    for start in _dates(date(2026, 11, 2), date(2026, 12, 20)):
        for days in (3, 6, 9):
            paused_on = start + timedelta(days=1)
            middle = paused_on + timedelta(days=3)
            resumed_on = middle + timedelta(days=2)
            whole = compute_end_date(start, days, [(paused_on, resumed_on)])
            split = compute_end_date(start, days, [(middle, resumed_on), (paused_on, middle)])
            assert whole == split, (start, days)


def test_property_adjusting_the_start_by_hand_does_not_change_the_end():
    for start in _dates(date(2026, 11, 1), date(2027, 2, 28)):
        for days in (1, 3, 6):
            assert compute_end_date(start, days) == compute_end_date(next_business_day(start), days)


def test_paused_business_days_counts_spans_longer_than_the_workdays_cap():
    """Un contador que solo se muestra no puede fallar por una pausa muy larga (más de 7300
    días): se cuenta por trozos y da lo mismo que contar año por año.
    """
    paused_on = date(2006, 11, 24)
    today = date(2026, 11, 20)
    assert (today - paused_on).days > 7300
    expected = sum(
        count_business_days(max(paused_on, date(y, 1, 1)), min(today, date(y, 12, 31)))
        for y in range(2006, 2027)
    )
    assert paused_business_days(paused_on, None, today) == expected
    assert paused_business_days(paused_on, today + timedelta(days=1), today) == expected


def test_paused_business_days_around_the_chunk_boundary():
    start = date(2006, 11, 24)
    for extra in (7299, 7300, 7301, 7302):
        end = start + timedelta(days=extra)
        assert paused_business_days(start, None, end) == count_year_by_year(start, end)


def count_year_by_year(start, end):
    return sum(
        count_business_days(max(start, date(y, 1, 1)), min(end, date(y, 12, 31)))
        for y in range(start.year, end.year + 1)
    )
