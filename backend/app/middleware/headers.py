"""Cabeceras de seguridad de producción y respuesta 500 genérica."""

import logging
import sqlite3
import traceback

from sqlalchemy.exc import DBAPIError

from app.middleware.asgi import (
    ASGIApp,
    Message,
    Receive,
    Scope,
    Send,
    drop_header,
    send_json,
    set_header,
)

# Todo lo que carga la interfaz sale de este mismo origen: sin scripts ni estilos en línea.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)

SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (
        b"permissions-policy",
        b"camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    ),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
)

_error_log = logging.getLogger("flowner.error")


def _is_database_error(error: BaseException) -> bool:
    """Errores de la base de datos: su texto puede traer los valores de la fila (un correo en
    «Key (email)=(...) already exists», por ejemplo) y no debe llegar a un archivo de registro.
    """
    if isinstance(error, DBAPIError | sqlite3.Error):
        return True
    module = type(error).__module__
    return module.startswith(("psycopg", "psycopg2", "sqlalchemy"))


def safe_traceback(error: BaseException) -> str:
    """Traza de la excepción sin el texto de los errores de la base de datos (solo su clase y, si
    la hay, la clave SQLSTATE) ni los parámetros SQL. El resto del mensaje se conserva.
    """
    lines: list[str] = []
    seen: set[int] = set()
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    for item in reversed(chain):
        lines.append("Traceback (most recent call last):\n")
        lines.extend(traceback.format_tb(item.__traceback__))
        if _is_database_error(item):
            sqlstate = getattr(getattr(item, "orig", item), "sqlstate", None)
            suffix = f" (SQLSTATE {sqlstate})" if sqlstate else ""
            name = f"{type(item).__module__}.{type(item).__qualname__}"
            lines.append(f"{name}{suffix}: [detalle omitido]\n")
        else:
            lines.extend(traceback.format_exception_only(type(item), item))
    return "".join(lines)


class SecurityHeadersMiddleware:
    """Pone las cabeceras de seguridad en todas las respuestas (también las de error), quita
    `Server` y deja `Cache-Control: no-store` en la API (los estáticos traen el suyo).
    """

    def __init__(self, app: ASGIApp, api_prefix: str = "/api") -> None:
        self.app = app
        self.api_prefix = api_prefix

    def _is_api(self, path: str) -> bool:
        return path == self.api_prefix or path.startswith(self.api_prefix + "/")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = self._is_api(scope["path"])

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", ()))
                for name, value in SECURITY_HEADERS:
                    set_header(headers, name, value)
                drop_header(headers, b"server")
                if is_api:
                    set_header(headers, b"cache-control", b"no-store")
                elif not any(k.lower() == b"cache-control" for k, _ in headers):
                    set_header(headers, b"cache-control", b"no-store")
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class UnhandledErrorMiddleware:
    """Convierte una excepción no controlada en un 500 genérico (con las cabeceras de seguridad y
    en el registro de accesos). El detalle va solo a la consola, nunca a un archivo ni al cliente.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as error:
            _error_log.error(
                "Error no controlado en %r %r\n%s",
                scope["method"],
                scope["path"],
                safe_traceback(error),
            )
            if not started:
                await send_json(send, 500, {"detail": "Error interno del servidor."})
