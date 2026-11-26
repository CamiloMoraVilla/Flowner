"""Defensa en profundidad contra CSRF: el `Origin` de las peticiones que modifican datos."""

from app.middleware.asgi import ASGIApp, Receive, Scope, Send, send_json

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
FORBIDDEN_ORIGIN = {"detail": "Origen no permitido."}


def _host_of(scope: Scope) -> str | None:
    """Valor de la cabecera `Host` (en minúsculas y sin el puerto 443, que es el implícito)."""
    for key, value in scope.get("headers", ()):
        if key == b"host":
            host = value.decode("latin-1").strip().lower()
            return host.removesuffix(":443") or None
    return None


def _normalize_origin(origin: str) -> str:
    origin = origin.strip().lower()
    return origin.removesuffix(":443")


class OriginCheckMiddleware:
    """En producción, un POST/PATCH/PUT/DELETE que trae `Origin` solo pasa si ese origen es
    `https://<Host de la petición>`: el de la propia interfaz. `Origin: null` (documentos
    aislados, `sandbox`, redirecciones entre orígenes) y cualquier otro origen reciben 403.

    Sin `Origin` (el navegador no lo manda en algunas peticiones del mismo origen y los clientes
    que no son navegadores tampoco) la petición sigue su camino: el token CSRF de la sesión y la
    cookie `SameSite=Strict` siguen siendo la defensa principal; esto es una capa más.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        origins = [
            value.decode("latin-1") for key, value in scope.get("headers", ()) if key == b"origin"
        ]
        if origins:
            host = _host_of(scope)
            expected = f"https://{host}" if host else None
            if expected is None or any(_normalize_origin(o) != expected for o in origins):
                await send_json(send, 403, FORBIDDEN_ORIGIN)
                return
        await self.app(scope, receive, send)
