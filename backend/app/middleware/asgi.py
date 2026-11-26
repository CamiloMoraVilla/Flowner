"""Utilidades comunes de los middlewares ASGI."""

import json
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# Clave de `scope` donde el límite de uso deja el id del usuario para el registro de accesos.
USER_ID_KEY = "flowner.user_id"


def header_value(scope: Scope, name: bytes) -> str | None:
    """Primer valor de una cabecera de la petición (el nombre en minúsculas y en bytes)."""
    for key, value in scope.get("headers", ()):
        if key == name:
            return str(value.decode("latin-1"))
    return None


def set_header(headers: list[tuple[bytes, bytes]], name: bytes, value: bytes) -> None:
    """Reemplaza (o agrega) una cabecera de la respuesta."""
    headers[:] = [(k, v) for k, v in headers if k.lower() != name]
    headers.append((name, value))


def drop_header(headers: list[tuple[bytes, bytes]], name: bytes) -> None:
    headers[:] = [(k, v) for k, v in headers if k.lower() != name]


async def send_json(
    send: Send,
    status: int,
    body: dict[str, Any],
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    """Envía una respuesta JSON completa."""
    payload = json.dumps(body, ensure_ascii=False).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        *(extra_headers or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})
