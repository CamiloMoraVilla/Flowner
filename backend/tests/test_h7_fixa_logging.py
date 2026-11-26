"""Fix-A 1: el registro de errores no vuelca parámetros SQL ni el detalle de la base."""

import logging
from typing import Any

from sqlalchemy import text

from app.db import make_engine
from app.middleware.headers import UnhandledErrorMiddleware, safe_traceback
from tests.test_h7_prod_middleware import call

MARKER = "valor-secreto-9f3a@correo.co"


def _insert_twice(engine: Any) -> None:
    statement = text(
        "INSERT INTO users (name, email, password_hash, is_admin, is_developer, is_active, "
        "created_at) VALUES ('X', :email, 'h', false, true, true, :now)"
    )
    from datetime import UTC, datetime

    params = {"email": MARKER, "now": datetime(2026, 1, 1, tzinfo=UTC)}
    with engine.begin() as connection:
        connection.execute(statement, params)
    with engine.begin() as connection:
        connection.execute(statement, params)


def test_engine_hides_sql_parameters(db_url):
    assert make_engine(db_url).hide_parameters is True


def test_a_real_database_error_is_logged_without_parameter_values(engine, caplog):
    async def failing(scope: Any, receive: Any, send: Any) -> None:
        _insert_twice(engine)  # el segundo INSERT viola el índice único del correo

    with caplog.at_level(logging.ERROR, logger="flowner.error"):
        result = call(UnhandledErrorMiddleware(failing), "POST", "/api/x")
    assert result["status"] == 500
    assert "Error no controlado" in caplog.text
    assert "IntegrityError" in caplog.text  # se sabe qué pasó...
    assert MARKER not in caplog.text  # ...pero no con qué valor
    assert "[parameters:" not in caplog.text
    assert MARKER not in result["body"].decode()


def test_the_original_message_of_other_errors_is_kept():
    try:
        raise RuntimeError("detalle-interno")
    except RuntimeError as error:
        trace = safe_traceback(error)
    assert "RuntimeError: detalle-interno" in trace
