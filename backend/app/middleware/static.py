"""Servido seguro de la interfaz compilada (`frontend/dist`)."""

import mimetypes
import re
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from app.middleware.asgi import ASGIApp, Receive, Scope, Send, send_json

# `mimetypes` en Windows lee el registro, que a veces declara `.js` como texto plano: los tipos de
# una interfaz compilada se fijan aquí.
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}
IMMUTABLE = b"public, max-age=31536000, immutable"
NO_CACHE = b"no-cache"

# Nombres reservados de Windows: abrirlos accede a dispositivos, con o sin extensión.
_RESERVED = re.compile(
    r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])$", re.IGNORECASE
)
# Caracteres que nunca forman parte de un nombre de archivo de la interfaz. Los `%` sobrantes
# son ya texto decodificado: un `%2e` literal aquí significa que llegó doblemente codificado.
_FORBIDDEN = re.compile(r'[\x00-\x1f\\:*?"<>|%]')
_ENCODED_ESCAPES = (b"%2e", b"%2f", b"%5c", b"%00")
NOT_FOUND = {"detail": "No encontrado."}
NOT_ALLOWED = {"detail": "Método no permitido."}


def resolve_static(root: Path, url_path: str) -> Path | None:
    """Archivo de `root` que corresponde a la ruta, o `None` si no hay o no es seguro servirlo.

    Solo `/` (el `index.html`) y archivos existentes dentro de `root`: ninguna ruta con `..`,
    `\\`, `:` (flujos alternativos de NTFS), nombres reservados de Windows, barras dobles ni
    directorios (sin listado). El resultado ya resuelto debe seguir dentro de `root`.
    """
    if not url_path.startswith("/"):
        return None
    relative = "index.html" if url_path == "/" else url_path[1:]
    if _FORBIDDEN.search(relative):
        return None
    for part in relative.split("/"):
        if part in ("", ".", "..") or part.endswith((".", " ")):
            return None
        if _RESERVED.match(part.split(".", 1)[0]):
            return None
    base = root.resolve()
    try:
        target = (base / relative).resolve()
    except OSError, ValueError:
        return None
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return target


def cache_control_for(root: Path, target: Path) -> bytes:
    """Los archivos con hash de `assets/` no cambian nunca; el resto se revalida siempre."""
    parts = target.relative_to(root.resolve()).parts
    return IMMUTABLE if len(parts) > 1 and parts[0] == "assets" else NO_CACHE


def _read(path: Path) -> bytes:
    return path.read_bytes()


class StaticFilesMiddleware:
    """Responde lo que no es API (`/` y los activos) desde `root`; la API pasa de largo."""

    def __init__(self, app: ASGIApp, root: Path, api_prefix: str = "/api") -> None:
        self.app = app
        self.root = Path(root)
        self.api_prefix = api_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope["path"]
        if (
            scope["type"] != "http"
            or path == self.api_prefix
            or path.startswith(self.api_prefix + "/")
        ):
            await self.app(scope, receive, send)
            return

        method = scope["method"]
        if method not in ("GET", "HEAD"):
            await send_json(send, 405, NOT_ALLOWED, [(b"allow", b"GET, HEAD")])
            return

        raw = (scope.get("raw_path") or b"").lower()
        target = None
        if not any(escape in raw for escape in _ENCODED_ESCAPES):
            target = resolve_static(self.root, path)
        if target is None:
            await send_json(send, 404, NOT_FOUND)
            return

        try:
            body = await run_in_threadpool(_read, target)
        except OSError:
            await send_json(send, 404, NOT_FOUND)
            return
        content_type = CONTENT_TYPES.get(target.suffix.lower()) or (
            mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        )
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", content_type.encode()),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", cache_control_for(self.root, target)),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else body})
