"""Aplicación de producción: la API en `/api` y la interfaz compilada en `/`.

El servidor (`python -m app.ops.serve`) usa `app.web:production_app`. Capas, de fuera hacia
adentro: registro de accesos (`X-Request-ID`), cabeceras de seguridad, 500 genérico, `Origin`
(CSRF), tope de cuerpo, archivos estáticos y límite de uso por usuario; dentro queda la API
(`create_app`).
"""

from typing import Any

from fastapi import FastAPI

from app.config import settings
from app.main import create_app
from app.middleware.access_log import AccessLogMiddleware, make_access_logger
from app.middleware.body_limit import BodyLimitMiddleware
from app.middleware.headers import SecurityHeadersMiddleware, UnhandledErrorMiddleware
from app.middleware.origin import OriginCheckMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.static import StaticFilesMiddleware

API_PREFIX = "/api"


def create_production_app() -> FastAPI:
    """Construye la aplicación de producción con la configuración vigente."""
    application = create_app(api_prefix=API_PREFIX, production=True)

    # `add_middleware` apila hacia afuera: el último que se agrega queda más cerca del cliente.
    application.add_middleware(
        RateLimitMiddleware,
        limit=settings.rate_limit_per_minute,
        exempt_paths=(f"{API_PREFIX}/health",),
        uncounted_paths=(f"{API_PREFIX}/auth/logout",),
        overrides=lambda: application.dependency_overrides,
    )
    application.add_middleware(StaticFilesMiddleware, root=settings.web_dir, api_prefix=API_PREFIX)
    application.add_middleware(BodyLimitMiddleware)
    application.add_middleware(OriginCheckMiddleware)
    application.add_middleware(UnhandledErrorMiddleware)
    application.add_middleware(SecurityHeadersMiddleware, api_prefix=API_PREFIX)
    application.add_middleware(AccessLogMiddleware, logger=make_access_logger(settings.log_dir))
    return application


_production_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """`production_app` se construye al pedirlo la primera vez, no al importar el módulo."""
    global _production_app
    if name == "production_app":
        if _production_app is None:
            _production_app = create_production_app()
        return _production_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
