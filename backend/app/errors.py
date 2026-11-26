"""Errores de la API. Todos los mensajes salen en español y se muestran tal cual en la interfaz."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response


class ServiceError(Exception):
    """Error de negocio con código HTTP y mensaje en español.

    `extra` agrega campos al cuerpo de la respuesta junto a `detail` (por ejemplo
    `conflict_day` en el 409 del límite de 3 tareas).
    """

    def __init__(
        self,
        status_code: int,
        message: str,
        headers: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.headers = headers
        self.extra = extra or {}


# Nombres que se muestran en los mensajes. Se arma desde pares (y no con un diccionario literal)
# porque bandit confunde las claves «password» con una contraseña escrita en el código (B105).
_FIELD_LABELS = dict(
    [
        ("email", "Correo"),
        ("password", "Contraseña"),
        ("current_password", "Contraseña actual"),
        ("new_password", "Contraseña nueva"),
        ("name", "Nombre"),
        ("limit", "Límite"),
        ("offset", "Desplazamiento"),
        ("title", "Título"),
        ("description", "Descripción"),
        ("client_id", "Cliente"),
        ("assignee_id", "Responsable"),
        ("developer_id", "Desarrollador"),
        ("priority", "Prioridad"),
        ("type", "Tipo"),
        ("category", "Categoría"),
        ("fix_days", "Días del Fix"),
        ("start_date", "Fecha de inicio"),
        ("status", "Estado"),
        ("weeks", "Semanas"),
        ("result", "Resultado"),
        ("correction_days", "Días de corrección"),
        ("reason", "Motivo"),
        ("days", "Días"),
        ("to", "Estado nuevo"),
        ("year", "Año"),
        ("q", "Búsqueda"),
        ("outcome", "Resultado"),
        ("closed_from", "Cerrada desde"),
        ("closed_to", "Cerrada hasta"),
        ("range", "Periodo"),
    ]
)


class FullMessageError(ValueError):
    """Error de un validador cuyo mensaje ya es una frase completa en español: se muestra tal
    cual, sin anteponerle el nombre del campo.
    """


_DATE_MESSAGE = "Fecha no válida; usa el formato AAAA-MM-DD."

_MESSAGES = {
    "missing": "Este campo es obligatorio.",
    "string_too_short": "Es demasiado corto.",
    "string_too_long": "Es demasiado largo.",
    "extra_forbidden": "Este campo no está permitido.",
    "int_parsing": "Debe ser un número entero.",
    "bool_parsing": "Debe ser verdadero o falso.",
    "greater_than_equal": "El valor está por debajo del mínimo permitido.",
    "less_than_equal": "El valor supera el máximo permitido.",
    "string_type": "Debe ser un texto.",
    "json_invalid": "El cuerpo de la petición no es un JSON válido.",
    "date_parsing": _DATE_MESSAGE,
    "date_type": _DATE_MESSAGE,
    "date_from_datetime_parsing": _DATE_MESSAGE,
    "date_from_datetime_inexact": _DATE_MESSAGE,
    "literal_error": "Valor no permitido.",
    "enum": "Valor no permitido.",
    "int_type": "Debe ser un número entero.",
    "int_from_float": "Debe ser un número entero.",
    "dict_type": "El cuerpo debe ser un objeto JSON.",
    "model_attributes_type": "El cuerpo debe ser un objeto JSON.",
}


def _message(error: dict[str, Any], field: str) -> str:
    if field == "email":
        return "Correo electrónico no válido."
    if error["type"] == "value_error":
        # Mensajes que escribimos en los validadores (ya están en español).
        return str(error.get("ctx", {}).get("error", "Valor no válido."))
    return _MESSAGES.get(error["type"], "Valor no válido.")


def validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Convierte errores de Pydantic a mensajes en español, sin devolver nunca lo que escribió
    la persona (podría ser una contraseña).
    """
    result = []
    for error in errors:
        field = str(error["loc"][-1]) if error["loc"] else ""
        message = _message(error, field)
        # El mensaje del correo ya nombra el campo, igual que los de `FullMessageError`; en los
        # demás se antepone su nombre.
        complete = isinstance(error.get("ctx", {}).get("error"), FullMessageError)
        label = None if field == "email" or complete else _FIELD_LABELS.get(field)
        result.append({"field": field, "message": f"{label}: {message}" if label else message})
    return result


async def _handle_service_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ServiceError):
        raise exc
    body = {"detail": exc.message, **exc.extra}
    return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    # Se descarta `input` (lo que escribió la persona) antes de tocar nada más.
    errors = validation_errors([{k: v for k, v in e.items() if k != "input"} for e in exc.errors()])
    detail = errors[0]["message"] if errors else "Datos no válidos."
    return JSONResponse({"detail": detail, "errors": errors}, status_code=422)


# Textos en inglés que ponen Starlette y FastAPI por su cuenta (ruta inexistente, método no
# permitido, cuerpo ilegible). Los demás errores HTTP ya traen su mensaje en español.
_FRAMEWORK_DETAILS = {
    "Not Found": "No encontrado.",
    "Method Not Allowed": "Método no permitido.",
    "There was an error parsing the body": "No se pudo leer el cuerpo de la petición.",
}


async def _handle_http_exception(_: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    if exc.status_code in {204, 304}:  # sin cuerpo, como hace Starlette
        return Response(status_code=exc.status_code, headers=exc.headers)
    detail = _FRAMEWORK_DETAILS.get(str(exc.detail), exc.detail)
    return JSONResponse({"detail": detail}, status_code=exc.status_code, headers=exc.headers)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ServiceError, _handle_service_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
