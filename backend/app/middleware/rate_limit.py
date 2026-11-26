"""Límite de uso por usuario autenticado, en memoria."""

import hashlib
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from app.db import get_db
from app.middleware.asgi import USER_ID_KEY, ASGIApp, Receive, Scope, Send, send_json
from app.models import UserSession
from app.security.sessions import cookie_name

TOO_MANY = {"detail": "Demasiadas peticiones. Espera un momento."}
_PRUNE_ABOVE = 1024  # tamaño del diccionario a partir del cual se podan los usuarios inactivos


class RateLimiter:
    """Ventana deslizante: como máximo `limit` peticiones por `window` segundos y clave."""

    def __init__(
        self,
        limit: int,
        window: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[int, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: int) -> int:
        """Registra una petición. Devuelve 0 si pasa o los segundos (≥1) que faltan para poder
        volver a pedir. Una petición rechazada no cuenta.
        """
        with self._lock:
            now = self._clock()
            cutoff = now - self.window
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1, math.ceil(hits[0] + self.window - now))
            hits.append(now)
            if len(self._hits) > _PRUNE_ABOVE:
                self._prune(cutoff)
            return 0

    def _prune(self, cutoff: float) -> None:
        for key in [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]:
            del self._hits[key]


def session_user_id(overrides: dict[Any, Any] | None, token: str) -> int | None:
    """Usuario dueño de la sesión con ese token (o `None`), sin validarla: eso lo hace la ruta.

    Usa la misma dependencia `get_db` que las rutas (con sus sustituciones, si las hay).
    """
    factory = (overrides or {}).get(get_db, get_db)
    hashed = hashlib.sha256(token.encode()).hexdigest()
    try:
        with contextmanager(factory)() as db:
            return db.scalar(select(UserSession.user_id).where(UserSession.token_hash == hashed))
    except Exception:  # noqa: BLE001 - una base caída no debe tumbar el límite: la ruta responde
        return None


class RateLimitMiddleware:
    """Cuenta las peticiones de cada usuario con sesión y responde 429 al pasar el tope.

    Identifica al usuario por la cookie de sesión (una consulta indexada). No aplica a las
    rutas sin sesión ni a `exempt_paths` (`/health`). Las `uncounted_paths` (`/auth/logout`) se
    identifican pero no cuentan: con la cuota agotada todavía se puede cerrar la sesión. Deja el id
    del usuario en `scope["flowner.user_id"]` para el registro de accesos. Con `limit` en 0 solo
    identifica.
    """

    def __init__(
        self,
        app: ASGIApp,
        limit: int,
        exempt_paths: tuple[str, ...] = (),
        uncounted_paths: tuple[str, ...] = (),
        overrides: Callable[[], dict[Any, Any] | None] | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.app = app
        self.limiter = limiter or RateLimiter(limit)
        self.enabled = limit > 0
        self.exempt_paths = exempt_paths
        self.uncounted_paths = uncounted_paths
        self._overrides = overrides or (lambda: None)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in self.exempt_paths:
            await self.app(scope, receive, send)
            return

        token = Request(scope).cookies.get(cookie_name())
        user_id = None
        if token:
            user_id = await run_in_threadpool(session_user_id, self._overrides(), token)
        if user_id is not None:
            scope[USER_ID_KEY] = user_id
            if self.enabled and scope["path"] not in self.uncounted_paths:
                retry_after = self.limiter.hit(user_id)
                if retry_after:
                    await send_json(
                        send, 429, TOO_MANY, [(b"retry-after", str(retry_after).encode())]
                    )
                    return
        await self.app(scope, receive, send)
