from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.api import audit, auth, calendar, clients, dashboard, gantt, ops, tasks, testing, users
from app.config import settings
from app.errors import ServiceError, register_error_handlers
from app.middleware.body_limit import MAX_BODY_BYTES
from app.middleware.rate_limit import RateLimitMiddleware

_NUL = chr(0)
NUL_IN_QUERY = "Los parámetros de la consulta no pueden contener caracteres nulos."


def reject_nul_in_query(request: Request) -> None:
    """422 si algún parámetro de la consulta (nombre o valor) trae un carácter NUL.

    PostgreSQL no admite NUL en un texto: sin este filtro común, un filtro de texto como
    `?action=%00` llegaría a la base y respondería 500. Rige para toda la API, también para los
    parámetros de texto que se agreguen después.
    """
    for name, value in request.query_params.multi_items():
        if _NUL in name or _NUL in value:
            field = name.replace(_NUL, "")[:40]
            raise ServiceError(
                422,
                NUL_IN_QUERY,
                extra={"errors": [{"field": field, "message": NUL_IN_QUERY}]},
            )


def create_app(*, api_prefix: str = "", production: bool = False) -> FastAPI:
    """Construye la API. En desarrollo y pruebas cuelga de la raíz; `app.web` la monta en `/api`.

    Con `production=True` (o `APP_ENV=production`) no publica la documentación interactiva. Con
    `production=True` los topes y las cabeceras los ponen los middlewares ASGI de `app.web`.
    """
    is_production = production or settings.is_production
    # En producción no se publica la documentación interactiva de la API.
    docs: dict[str, Any] = (
        {"docs_url": None, "redoc_url": None, "openapi_url": None} if is_production else {}
    )
    # Las rutas son exactas: sin redirección de barra final (que reflejaría el `Host` recibido en
    # el `Location` del 307). `/tasks/` es un 404 normal.
    application = FastAPI(title="Flowner", version="0.1.0", redirect_slashes=False, **docs)

    register_error_handlers(application)

    for module in (auth, users, clients, tasks, gantt, calendar, testing, dashboard, audit, ops):
        application.include_router(
            module.router, prefix=api_prefix, dependencies=[Depends(reject_nul_in_query)]
        )

    if not production:
        _add_basic_middlewares(application, api_prefix)

    @application.get(f"{api_prefix}/health")
    def health() -> dict[str, str]:
        """Comprobación de que la API está viva. Es pública a propósito y no devuelve datos."""
        return {"status": "ok"}

    return application


def _add_basic_middlewares(application: FastAPI, api_prefix: str) -> None:
    """Topes y cabeceras de desarrollo y pruebas (la producción usa `app.web`)."""

    # Se registra antes que las cabeceras de seguridad para que la respuesta 413 también las lleve.
    # Solo mira `Content-Length`, antes de leer el cuerpo y también para quien no ha iniciado
    # sesión; el tope por bytes leídos (cuerpos `chunked`) es el middleware de producción.
    @application.middleware("http")
    async def limit_body_size(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        declared = request.headers.get("content-length", "")
        if declared.isascii() and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "La petición es demasiado grande."}, status_code=413)
        return await call_next(request)

    @application.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Cabeceras de seguridad básicas; las respuestas de la API nunca se guardan en caché."""
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    # Con `RATE_LIMIT_PER_MINUTE` fijada de forma explícita el límite por usuario también rige en
    # desarrollo. Sin ella no: así las pruebas no acumulan peticiones entre una y otra.
    if settings.rate_limit_is_explicit and settings.rate_limit_per_minute > 0:
        application.add_middleware(
            RateLimitMiddleware,
            limit=settings.rate_limit_per_minute,
            exempt_paths=(f"{api_prefix}/health",),
            uncounted_paths=(f"{api_prefix}/auth/logout",),
            overrides=lambda: application.dependency_overrides,
        )


app = create_app()
