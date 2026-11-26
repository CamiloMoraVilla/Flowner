"""Registro de accesos: una línea por petición, sin cuerpos, cookies, tokens ni consulta."""

import logging
import secrets
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.middleware.asgi import USER_ID_KEY, ASGIApp, Message, Receive, Scope, Send, set_header

LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 5
# Espacios, controles y la barra invertida (la de la propia codificación) se escriben como `\xNN`:
# una ruta no puede meter campos falsos («... 200 5ms rid=x user=1») en la línea.
_UNSAFE = {c: f"\\x{c:02x}" for c in [*range(33), 92, 127]}


class _LazyRotatingFileHandler(RotatingFileHandler):
    """Crea la carpeta y el archivo al escribir la primera línea, no al construir la app."""

    def _open(self):  # type: ignore[no-untyped-def]
        Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
        return super()._open()


def make_access_logger(log_dir: Path) -> logging.Logger:
    """Registrador propio de una app: `<log_dir>\\access.log` rotativo (5 archivos de 5 MiB) y la
    consola. No se registra en `logging`, así que dos apps (o dos pruebas) no se mezclan.
    """
    logger = logging.Logger("flowner.access", level=logging.INFO)
    formatter = logging.Formatter("%(asctime)sZ %(message)s", "%Y-%m-%dT%H:%M:%S")
    formatter.converter = time.gmtime
    file_handler = _LazyRotatingFileHandler(
        Path(log_dir) / "access.log",
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUPS,
        encoding="utf-8",
        delay=True,
    )
    handlers: list[logging.Handler] = [file_handler]
    # A la consola solo si hay una (en un servicio no la hay y el archivo ya rota por su cuenta).
    if sys.stderr is not None and sys.stderr.isatty():
        handlers.append(logging.StreamHandler(sys.stderr))
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


def _clean(text: str, limit: int = 200) -> str:
    """Texto seguro para una línea de registro: sin espacios, saltos de línea ni caracteres de
    control, y solo ASCII.
    """
    return text.translate(_UNSAFE).encode("ascii", "backslashreplace").decode()[:limit]


class AccessLogMiddleware:
    """Lleva la cuenta de cada petición y le pone `X-Request-ID` a la respuesta.

    Línea: `MÉTODO /ruta estado NNms rid=<8 hex> user=<id|-> ip=<dirección>`. La ruta va con los
    espacios y caracteres de control codificados (`\x20`), así que no puede falsificar campos. La
    cadena de consulta no se registra jamás: puede traer datos que no deben quedar en un archivo.
    """

    def __init__(self, app: ASGIApp, logger: logging.Logger) -> None:
        self.app = app
        self.logger = logger

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = secrets.token_hex(4)
        started = time.perf_counter()
        status = 0

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", ()))
                set_header(headers, b"x-request-id", request_id.encode())
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            user = scope.get(USER_ID_KEY)
            client = scope.get("client")
            self.logger.info(
                "%s %s %d %dms rid=%s user=%s ip=%s",
                _clean(scope["method"], 16),
                _clean(scope["path"]),
                status,
                elapsed_ms,
                request_id,
                user if user is not None else "-",
                _clean(str(client[0]), 45) if client else "-",
            )
