"""Funciones puras del Gantt (H5): tramos, carriles y navegación. Sin base de datos.

Supuestos de firma tomados del contrato (si no coinciden, estas pruebas fallan a propósito):

- `build_segments(task_start, end_date, pauses, today)`: `pauses` es una lista de
  `(paused_on, resumed_on | None)`; devuelve `[{"kind", "from", "to"}, ...]` con `date`.
- `assign_lanes(spans)`: `spans` es una lista de `(inicio, fin)` de fechas; devuelve el carril de
  cada elemento en el mismo orden de entrada.
- `navigation(monday, weeks, today_monday)`: devuelve `{"previous", "next", "today"}`.

Las fechas esperadas de los ejemplos se calcularon a mano (noviembre de 2026: lunes 2, 9, 16, 23
y 30; diciembre: martes 1). Las propiedades aleatorias usan una referencia ingenua día por día.
"""

import random
from datetime import date, timedelta

import pytest

from app.services.gantt import assign_lanes, build_segments, navigation


def seg(kind, first, last):
    return {"kind": kind, "from": first, "to": last}


def d(day):
    return date.fromisoformat(day)


def as_date(value):
    """La navegación puede devolver `date` o texto ISO; se compara siempre como `date`."""
    return date.fromisoformat(value) if isinstance(value, str) else value


# --- build_segments: ejemplos a mano -----------------------------------------------------------


def test_without_pauses_there_is_a_single_work_segment():
    segments = build_segments(d("2026-11-17"), d("2026-11-19"), [], d("2026-11-16"))
    assert segments == [seg("work", d("2026-11-17"), d("2026-11-19"))]


def test_one_closed_pause_in_the_middle():
    # El ejemplo del diseño: lunes 23 a miércoles 25, pausa de jueves 26 a domingo 29 (retoma el
    # lunes 30) y trabajo del 30 de noviembre al miércoles 2 de diciembre.
    segments = build_segments(
        d("2026-11-23"), d("2026-12-02"), [(d("2026-11-26"), d("2026-11-30"))], d("2026-12-01")
    )
    assert segments == [
        seg("work", d("2026-11-23"), d("2026-11-25")),
        seg("pause", d("2026-11-26"), d("2026-11-29")),
        seg("work", d("2026-11-30"), d("2026-12-02")),
    ]


def test_several_closed_pauses():
    pauses = [(d("2026-11-05"), d("2026-11-09")), (d("2026-11-16"), d("2026-11-18"))]
    segments = build_segments(d("2026-11-03"), d("2026-11-30"), pauses, d("2026-11-30"))
    assert segments == [
        seg("work", d("2026-11-03"), d("2026-11-04")),
        seg("pause", d("2026-11-05"), d("2026-11-08")),
        seg("work", d("2026-11-09"), d("2026-11-15")),
        seg("pause", d("2026-11-16"), d("2026-11-17")),
        seg("work", d("2026-11-18"), d("2026-11-30")),
    ]


def test_an_open_pause_lasts_until_today():
    segments = build_segments(d("2026-11-17"), None, [(d("2026-11-19"), None)], d("2026-11-25"))
    assert segments == [
        seg("work", d("2026-11-17"), d("2026-11-18")),
        seg("pause", d("2026-11-19"), d("2026-11-25")),
    ]


def test_an_open_pause_that_starts_after_today_is_one_day_long_at_least():
    segments = build_segments(d("2026-11-17"), None, [(d("2026-11-19"), None)], d("2026-11-18"))
    assert segments == [
        seg("work", d("2026-11-17"), d("2026-11-18")),
        seg("pause", d("2026-11-19"), d("2026-11-19")),
    ]


def test_an_open_pause_after_a_closed_one():
    pauses = [(d("2026-11-18"), d("2026-11-19")), (d("2026-11-23"), None)]
    segments = build_segments(d("2026-11-17"), None, pauses, d("2026-11-26"))
    assert segments == [
        seg("work", d("2026-11-17"), d("2026-11-17")),
        seg("pause", d("2026-11-18"), d("2026-11-18")),
        seg("work", d("2026-11-19"), d("2026-11-22")),
        seg("pause", d("2026-11-23"), d("2026-11-26")),
    ]


def test_a_pause_on_the_start_day_has_no_work_before_it():
    segments = build_segments(
        d("2026-11-17"), d("2026-11-30"), [(d("2026-11-17"), d("2026-11-19"))], d("2026-11-30")
    )
    assert segments == [
        seg("pause", d("2026-11-17"), d("2026-11-18")),
        seg("work", d("2026-11-19"), d("2026-11-30")),
    ]


def test_unsorted_pauses_give_the_same_segments_as_sorted_ones():
    pauses = [(d("2026-11-05"), d("2026-11-09")), (d("2026-11-16"), d("2026-11-18"))]
    expected = build_segments(d("2026-11-03"), d("2026-11-30"), pauses, d("2026-11-30"))
    shuffled = build_segments(d("2026-11-03"), d("2026-11-30"), pauses[::-1], d("2026-11-30"))
    assert shuffled == expected


def test_a_pause_after_the_end_extends_the_span_and_overdue_follows_it():
    # Fin el 19, pausa del 23 al 25 (retoma el 26): el trabajo llega hasta el día anterior a la
    # pausa y el tramo termina en el último día de pausa.
    segments = build_segments(
        d("2026-11-17"), d("2026-11-19"), [(d("2026-11-23"), d("2026-11-26"))], d("2026-12-01")
    )
    assert segments == [
        seg("work", d("2026-11-17"), d("2026-11-22")),
        seg("pause", d("2026-11-23"), d("2026-11-25")),
        seg("overdue", d("2026-11-26"), d("2026-12-01")),  # el fin (19) ya pasó
    ]


def test_the_today_argument_does_not_matter_while_the_task_is_not_overdue():
    pauses = [(d("2026-11-24"), d("2026-11-26"))]
    early = build_segments(d("2026-11-23"), d("2026-12-01"), pauses, d("2026-11-01"))
    on_the_end = build_segments(d("2026-11-23"), d("2026-12-01"), pauses, d("2026-12-01"))
    assert early == on_the_end


# --- build_segments: tramo atrasado ------------------------------------------------------------


def test_an_overdue_task_without_pauses_gets_an_overdue_segment_until_today():
    segments = build_segments(d("2026-11-03"), d("2026-11-05"), [], d("2026-11-16"))
    assert segments == [
        seg("work", d("2026-11-03"), d("2026-11-05")),
        seg("overdue", d("2026-11-06"), d("2026-11-16")),
    ]


def test_an_overdue_task_with_a_closed_pause_in_the_middle():
    segments = build_segments(
        d("2026-11-03"), d("2026-11-10"), [(d("2026-11-05"), d("2026-11-09"))], d("2026-11-16")
    )
    assert segments == [
        seg("work", d("2026-11-03"), d("2026-11-04")),
        seg("pause", d("2026-11-05"), d("2026-11-08")),
        seg("work", d("2026-11-09"), d("2026-11-10")),
        seg("overdue", d("2026-11-11"), d("2026-11-16")),
    ]


def test_an_open_pause_never_gets_an_overdue_segment():
    # Aunque el fin (19) sea anterior a hoy, la pausa abierta llega hasta hoy sin tramo atrasado.
    pauses = [(d("2026-11-18"), None)]
    segments = build_segments(d("2026-11-17"), d("2026-11-19"), pauses, d("2026-11-25"))
    assert segments == [
        seg("work", d("2026-11-17"), d("2026-11-17")),
        seg("pause", d("2026-11-18"), d("2026-11-25")),
    ]


@pytest.mark.parametrize("today", ["2026-11-20", "2026-11-25"])
def test_no_overdue_segment_when_the_last_segment_reaches_today_or_beyond(today):
    # Fin el 19 y pausa del 23 al 25 (retoma el 26): el último tramo llega hasta el 25.
    segments = build_segments(
        d("2026-11-17"), d("2026-11-19"), [(d("2026-11-23"), d("2026-11-26"))], d(today)
    )
    assert [s["kind"] for s in segments] == ["work", "pause"]
    assert segments[-1] == seg("pause", d("2026-11-23"), d("2026-11-25"))


def test_the_day_after_the_last_segment_gives_a_one_day_overdue_segment():
    pauses = [(d("2026-11-23"), d("2026-11-26"))]
    segments = build_segments(d("2026-11-17"), d("2026-11-19"), pauses, d("2026-11-26"))
    assert segments[-1] == seg("overdue", d("2026-11-26"), d("2026-11-26"))


def test_the_day_after_the_end_gives_a_one_day_overdue_segment():
    segments = build_segments(d("2026-11-17"), d("2026-11-19"), [], d("2026-11-20"))
    assert segments == [
        seg("work", d("2026-11-17"), d("2026-11-19")),
        seg("overdue", d("2026-11-20"), d("2026-11-20")),
    ]


@pytest.mark.parametrize("today", ["2026-11-19", "2026-11-18", "2026-11-01"])
def test_no_overdue_segment_when_the_end_is_today_or_later(today):
    segments = build_segments(d("2026-11-17"), d("2026-11-19"), [], d(today))
    assert segments == [seg("work", d("2026-11-17"), d("2026-11-19"))]


# --- build_segments: propiedad contra una referencia ingenua -----------------------------------


def reference_segments(start, end, pauses, today):
    """Recorre los días uno a uno; no usa ninguna función de la aplicación."""
    ordered = sorted(pauses, key=lambda p: p[0])
    open_pause = next((p for p in ordered if p[1] is None), None)
    overdue_task = open_pause is None and end < today
    if open_pause is not None:
        span_end = max(today, open_pause[0])
    else:
        span_end = max([end] + [resumed - timedelta(days=1) for _, resumed in ordered])
        if overdue_task:
            span_end = max(span_end, today)
    kinds = []
    day = start
    while day <= span_end:
        in_pause = any(a <= day and (b is None or day < b) for a, b in ordered)
        if in_pause:
            kinds.append((day, "pause"))
        elif any(a > day for a, _ in ordered) or (open_pause is None and day <= end):
            kinds.append((day, "work"))
        else:
            assert overdue_task and day > end, (day, "día sin estado")
            kinds.append((day, "overdue"))
        day += timedelta(days=1)
    runs = []
    for day, kind in kinds:
        if runs and runs[-1]["kind"] == kind and runs[-1]["to"] == day - timedelta(days=1):
            runs[-1]["to"] = day
        else:
            runs.append({"kind": kind, "from": day, "to": day})
    return runs


def random_case(rng):
    start = date(2026, 11, 2) + timedelta(days=rng.randint(0, 400))
    pauses = []
    cursor = start
    for index in range(rng.randint(0, 4)):
        paused_on = cursor + timedelta(days=rng.randint(0 if index == 0 else 1, 6))
        resumed_on = paused_on + timedelta(days=rng.randint(1, 6))
        pauses.append((paused_on, resumed_on))
        cursor = resumed_on
    end = start + timedelta(days=rng.randint(0, 30))
    if pauses and rng.random() < 0.3:
        pauses[-1] = (pauses[-1][0], None)
        end = None
    today = start + timedelta(days=rng.randint(0, 60))
    return start, end, pauses, today


def test_segments_match_a_day_by_day_reference_on_random_cases():
    rng = random.Random(20261117)  # noqa: S311  (semilla fija; no es criptografía)
    for _ in range(600):
        start, end, pauses, today = random_case(rng)
        shuffled = list(pauses)
        rng.shuffle(shuffled)
        segments = build_segments(start, end, shuffled, today)
        assert segments == reference_segments(start, end, pauses, today), (start, end, pauses)


def test_segments_are_contiguous_without_overlaps_on_random_cases():
    rng = random.Random(7)  # noqa: S311  (semilla fija; no es criptografía)
    for _ in range(600):
        start, end, pauses, today = random_case(rng)
        segments = build_segments(start, end, pauses, today)
        assert segments, (start, end, pauses)
        assert segments[0]["from"] == start
        for current in segments:
            assert current["kind"] in ("work", "pause", "overdue")
            assert current["from"] <= current["to"]
        for before, after in zip(segments, segments[1:], strict=False):
            assert after["from"] == before["to"] + timedelta(days=1), (before, after)


# --- assign_lanes ------------------------------------------------------------------------------


def test_lanes_of_nothing():
    assert assign_lanes([]) == []


def test_tasks_without_overlaps_all_use_lane_zero():
    spans = [
        (d("2026-11-17"), d("2026-11-19")),
        (d("2026-11-23"), d("2026-11-24")),
        (d("2026-12-01"), d("2026-12-01")),
    ]
    assert assign_lanes(spans) == [0, 0, 0]


def test_two_overlapping_tasks_use_lanes_zero_and_one():
    spans = [(d("2026-11-17"), d("2026-11-19")), (d("2026-11-19"), d("2026-11-23"))]
    assert assign_lanes(spans) == [0, 1]  # comparten el 19


def test_a_task_that_ends_the_day_before_shares_the_lane():
    spans = [(d("2026-11-17"), d("2026-11-19")), (d("2026-11-20"), d("2026-11-23"))]
    assert assign_lanes(spans) == [0, 0]


def test_ties_are_broken_by_start_then_end_then_index():
    same = [(d("2026-11-17"), d("2026-11-19")), (d("2026-11-17"), d("2026-11-19"))]
    assert assign_lanes(same) == [0, 1]  # igual inicio y fin: gana el índice menor
    by_start = [(d("2026-11-18"), d("2026-11-20")), (d("2026-11-17"), d("2026-11-19"))]
    assert assign_lanes(by_start) == [1, 0]  # el que empieza antes toma el carril 0
    by_end = [(d("2026-11-17"), d("2026-11-22")), (d("2026-11-17"), d("2026-11-19"))]
    assert assign_lanes(by_end) == [1, 0]  # mismo inicio: termina antes, carril 0


def test_three_and_four_simultaneous_tasks():
    three = [(d("2026-11-17"), d("2026-11-19"))] * 3
    assert assign_lanes(three) == [0, 1, 2]
    four = [(d("2026-11-17"), d("2026-11-19"))] * 4
    assert assign_lanes(four) == [0, 1, 2, 3]


def test_the_lowest_free_lane_is_reused():
    spans = [
        (d("2026-11-17"), d("2026-11-25")),  # carril 0
        (d("2026-11-18"), d("2026-11-19")),  # carril 1
        (d("2026-11-20"), d("2026-11-22")),  # el carril 1 ya terminó; el 0 sigue ocupado
    ]
    assert assign_lanes(spans) == [0, 1, 1]


def test_lanes_follow_the_input_order_not_the_sorted_order():
    spans = [
        (d("2026-11-23"), d("2026-11-24")),
        (d("2026-11-17"), d("2026-11-19")),
        (d("2026-11-18"), d("2026-11-23")),
    ]
    # Ordenadas: (17-19) carril 0, (18-23) carril 1, (23-24) comparte el 23 con la segunda y no
    # con la primera, que terminó el 19: carril 0.
    assert assign_lanes(spans) == [0, 0, 1]


def test_lanes_property_on_random_spans():
    rng = random.Random(11)  # noqa: S311  (semilla fija; no es criptografía)
    base = date(2026, 11, 2)
    for _ in range(400):
        spans = []
        for _ in range(rng.randint(1, 12)):
            start = base + timedelta(days=rng.randint(0, 30))
            spans.append((start, start + timedelta(days=rng.randint(0, 10))))
        lanes = assign_lanes(spans)
        assert len(lanes) == len(spans)
        for i, (a1, b1) in enumerate(spans):
            for j in range(i + 1, len(spans)):
                a2, b2 = spans[j]
                if a1 <= b2 and a2 <= b1:  # comparten al menos un día
                    assert lanes[i] != lanes[j], (spans, lanes)
        busiest = 0
        day = base
        while day <= base + timedelta(days=45):
            busiest = max(busiest, sum(1 for a, b in spans if a <= day <= b))
            day += timedelta(days=1)
        assert max(lanes) + 1 == busiest, (spans, lanes)
        assert set(lanes) == set(range(busiest))


# --- navigation --------------------------------------------------------------------------------


def nav(monday, weeks, today_monday):
    result = navigation(d(monday), weeks, d(today_monday))
    return {key: as_date(value) for key, value in result.items()}


@pytest.mark.parametrize(
    ("weeks", "previous", "next_"),
    [
        (2, "2026-11-02", "2026-11-30"),
        (4, "2026-10-19", "2026-12-14"),
        (8, "2026-09-21", "2027-01-11"),
    ],
)
def test_previous_and_next_move_by_whole_pages(weeks, previous, next_):
    assert nav("2026-11-16", weeks, "2026-11-16") == {
        "previous": d(previous),
        "next": d(next_),
        "today": d("2026-11-16"),
    }


def test_today_is_the_monday_of_this_week_whatever_the_page():
    assert nav("2026-12-14", 4, "2026-11-16")["today"] == d("2026-11-16")


@pytest.mark.parametrize(
    ("weeks", "previous", "next_"),
    [(2, "2026-12-14", "2027-01-11"), (4, "2026-11-30", "2027-01-25")],
)
def test_navigation_crosses_the_year(weeks, previous, next_):
    result = nav("2026-12-28", weeks, "2026-12-28")
    assert (result["previous"], result["next"]) == (d(previous), d(next_))


def test_previous_stops_at_the_first_valid_monday():
    # previous = max(lunes - 7 * semanas, 2000-01-03).
    assert nav("2000-01-03", 4, "2026-11-16")["previous"] == d("2000-01-03")
    assert nav("2000-01-10", 2, "2026-11-16")["previous"] == d("2000-01-03")
    assert nav("2000-02-07", 8, "2026-11-16")["previous"] == d("2000-01-03")
    assert nav("2000-01-03", 4, "2026-11-16")["next"] == d("2000-01-31")
    # Llegar justo al límite sí se permite.
    assert nav("2000-01-17", 2, "2026-11-16")["previous"] == d("2000-01-03")


def test_next_stops_at_the_last_valid_monday():
    assert nav("2100-12-27", 2, "2026-11-16")["next"] == d("2100-12-27")
    # next = min(lunes + 7 * semanas, 2100-12-27).
    assert nav("2100-12-20", 2, "2026-11-16")["next"] == d("2100-12-27")
    assert nav("2100-11-01", 8, "2026-11-16")["next"] == d("2100-12-27")
    assert nav("2100-12-27", 2, "2026-11-16")["previous"] == d("2100-12-13")
    assert nav("2100-12-13", 2, "2026-11-16")["next"] == d("2100-12-27")
