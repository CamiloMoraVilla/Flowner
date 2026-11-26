"""Fechas en español para los mensajes al usuario.

Se escriben a mano, sin `locale`: el resultado no depende de la configuración del servidor.
"""

from datetime import date

_WEEKDAYS = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)

_MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def format_date_es(d: date) -> str:
    """«miércoles 18 de noviembre de 2026»: día de la semana y mes en minúscula, día sin cero."""
    # `datetime` es subclase de `date`, pero se rechaza igual que en `workdays`.
    if type(d) is not date:
        raise TypeError(f"d debe ser una fecha (datetime.date), no {type(d).__name__}")
    return f"{_WEEKDAYS[d.weekday()]} {d.day} de {_MONTHS[d.month - 1]} de {d.year}"


_SHORT_MONTHS = (
    "ene",
    "feb",
    "mar",
    "abr",
    "may",
    "jun",
    "jul",
    "ago",
    "sep",
    "oct",
    "nov",
    "dic",
)


def _check_plain_date(d: date) -> None:
    if type(d) is not date:
        raise TypeError(f"d debe ser una fecha (datetime.date), no {type(d).__name__}")


def format_short_date_es(d: date) -> str:
    """«17 nov»: día sin cero y mes abreviado en minúscula (rótulo de una semana)."""
    _check_plain_date(d)
    return f"{d.day} {_SHORT_MONTHS[d.month - 1]}"


def format_month_year_es(d: date) -> str:
    """«nov 2026»: mes abreviado en minúscula y año (rótulo de un mes)."""
    _check_plain_date(d)
    return f"{_SHORT_MONTHS[d.month - 1]} {d.year}"
