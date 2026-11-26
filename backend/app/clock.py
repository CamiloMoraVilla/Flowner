"""Reloj de la app. Las pruebas lo sustituyen para comprobar vencimientos de sesión."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

# Zona horaria del negocio: «hoy» para las tareas es el día calendario de Bogotá, no el de UTC.
BUSINESS_TZ = ZoneInfo("America/Bogota")


def now() -> datetime:
    """Momento actual, con zona horaria UTC."""
    return datetime.now(UTC)


def default_now() -> datetime:
    """Para `default=` de las columnas: busca `now` en cada llamada, así una prueba que lo
    sustituya también afecta a las fechas que pone la base.
    """
    return now()


def today() -> date:
    """Fecha de hoy en Bogotá. Llama a `now()` del módulo en cada vez: las pruebas lo sustituyen."""
    return now().astimezone(BUSINESS_TZ).date()
