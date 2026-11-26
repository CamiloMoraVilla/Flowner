"""Middlewares ASGI de producción (`app.middleware`), probados con aplicaciones mínimas."""

import asyncio
import itertools
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.middleware.access_log import AccessLogMiddleware, _clean, make_access_logger
from app.middleware.body_limit import MAX_BODY_BYTES, BodyLimitMiddleware
from app.middleware.headers import (
    CSP,
    SecurityHeadersMiddleware,
    UnhandledErrorMiddleware,
)
from app.middleware.rate_limit import RateLimiter
from app.middleware.static import StaticFilesMiddleware, resolve_static

CHUNK = 65_536


def call(
    application: Any,
    method: str = "GET",
    path: str = "/",
    *,
    headers: dict[str, str] | None = None,
    chunks: Iterator[bytes] | None = None,
    raw_path: bytes | None = None,
) -> dict[str, Any]:
    """Llama a una aplicación ASGI y devuelve estado, cabeceras (en minúsculas), cuerpo y los
    bytes de cuerpo que la aplicación llegó a leer.
    """
    result: dict[str, Any] = {"status": None, "headers": {}, "body": b"", "delivered": 0}
    source = iter(chunks) if chunks is not None else iter(())
    finished = False

    async def receive() -> dict[str, Any]:
        nonlocal finished
        if finished:
            await asyncio.sleep(0.01)
            return {"type": "http.disconnect"}
        try:
            chunk = next(source)
        except StopIteration:
            finished = True
            return {"type": "http.request", "body": b"", "more_body": False}
        result["delivered"] += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": True}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            result["status"] = message["status"]
            result["headers"] = {k.decode().lower(): v.decode() for k, v in message["headers"]}
        elif message["type"] == "http.response.body":
            result["body"] += message.get("body", b"")

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": raw_path if raw_path is not None else path.encode(),
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": ("127.0.0.1", 50000),
    }
    asyncio.run(application(scope, receive, send))
    return result


async def reader_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    """Lee todo el cuerpo y responde 200 con el total leído."""
    total = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return
        total += len(message.get("body", b""))
        if not message.get("more_body", False):
            break
    payload = str(total).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-length", str(len(payload)).encode()), (b"server", b"uvicorn")],
        }
    )
    await send({"type": "http.response.body", "body": payload})


# --- RateLimiter ----------------------------------------------------------------------------------


class Ticker:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_rate_limiter_lets_the_limit_through_and_blocks_the_next():
    ticker = Ticker()
    limiter = RateLimiter(3, clock=ticker)
    assert [limiter.hit(1) for _ in range(3)] == [0, 0, 0]
    assert limiter.hit(1) >= 1


def test_rate_limiter_is_per_key():
    limiter = RateLimiter(1, clock=Ticker())
    assert limiter.hit(1) == 0
    assert limiter.hit(1) > 0
    assert limiter.hit(2) == 0


def test_rate_limiter_retry_after_counts_down_and_window_slides():
    ticker = Ticker()
    limiter = RateLimiter(2, window=60, clock=ticker)
    limiter.hit(1)
    ticker.now += 10
    limiter.hit(1)
    assert limiter.hit(1) == 50  # la primera petición sale de la ventana en 50 s
    ticker.now += 50
    assert limiter.hit(1) == 0  # ya cupo una; la ventana se desliza, no se reinicia
    assert limiter.hit(1) == 10


def test_rate_limiter_does_not_count_rejected_requests():
    ticker = Ticker()
    limiter = RateLimiter(1, window=60, clock=ticker)
    limiter.hit(1)
    for _ in range(100):
        limiter.hit(1)
    ticker.now += 60
    assert limiter.hit(1) == 0


def test_rate_limiter_retry_after_is_at_least_one_second():
    ticker = Ticker()
    limiter = RateLimiter(1, window=60, clock=ticker)
    limiter.hit(1)
    ticker.now += 59.9
    assert limiter.hit(1) == 1


def test_rate_limiter_prunes_idle_users():
    ticker = Ticker()
    limiter = RateLimiter(5, window=60, clock=ticker)
    for key in range(1100):
        limiter.hit(key)
    ticker.now += 120
    limiter.hit(5000)
    assert len(limiter._hits) < 1100


# --- Tope de cuerpo -------------------------------------------------------------------------------


def test_body_limit_passes_small_bodies():
    app = BodyLimitMiddleware(reader_app)
    result = call(app, "POST", chunks=iter([b"a" * 100]))
    assert result["status"] == 200
    assert result["body"] == b"100"


def test_body_limit_exactly_at_the_cap_passes():
    app = BodyLimitMiddleware(reader_app)
    chunks = iter([b"a" * CHUNK] * (MAX_BODY_BYTES // CHUNK))
    assert call(app, "POST", chunks=chunks)["status"] == 200


def test_body_limit_rejects_declared_size_without_reading():
    app = BodyLimitMiddleware(reader_app)
    result = call(
        app,
        "POST",
        headers={"content-length": str(MAX_BODY_BYTES + 1)},
        chunks=itertools.repeat(b"a" * CHUNK),
    )
    assert result["status"] == 413
    assert result["delivered"] == 0
    assert result["headers"]["connection"] == "close"


def test_body_limit_counts_real_bytes_when_there_is_no_content_length():
    app = BodyLimitMiddleware(reader_app)
    result = call(app, "POST", chunks=itertools.islice(itertools.repeat(b"a" * CHUNK), 400))
    assert result["status"] == 413
    assert MAX_BODY_BYTES < result["delivered"] <= MAX_BODY_BYTES + CHUNK


def test_body_limit_ignores_a_lying_content_length():
    app = BodyLimitMiddleware(reader_app)
    result = call(
        app,
        "POST",
        headers={"content-length": "10"},
        chunks=itertools.islice(itertools.repeat(b"a" * CHUNK), 400),
    )
    assert result["status"] == 413
    assert result["delivered"] <= MAX_BODY_BYTES + CHUNK


def test_body_limit_survives_an_app_that_crashes_after_the_cut():
    async def crashing(scope: Any, receive: Any, send: Any) -> None:
        while (await receive())["type"] == "http.request":
            pass
        raise RuntimeError("desconectado")

    app = BodyLimitMiddleware(crashing)
    result = call(app, "POST", chunks=itertools.islice(itertools.repeat(b"a" * CHUNK), 400))
    assert result["status"] == 413


def test_body_limit_does_not_hide_other_errors():
    async def crashing(scope: Any, receive: Any, send: Any) -> None:
        raise RuntimeError("fallo propio")

    with pytest.raises(RuntimeError, match="fallo propio"):
        call(BodyLimitMiddleware(crashing), "POST")


# --- Cabeceras y 500 ------------------------------------------------------------------------------


def test_security_headers_replace_server_and_add_everything():
    app = SecurityHeadersMiddleware(reader_app, api_prefix="/api")
    result = call(app, "GET", "/api/x")
    headers = result["headers"]
    assert "server" not in headers
    assert headers["content-security-policy"] == CSP
    assert headers["cache-control"] == "no-store"
    assert headers["x-frame-options"] == "DENY"
    assert headers["permissions-policy"].startswith("camera=()")


def test_security_headers_keep_the_cache_control_of_static_files_but_force_no_store_on_api():
    async def cached(scope: Any, receive: Any, send: Any) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"cache-control", b"public, max-age=60")],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    app = SecurityHeadersMiddleware(cached, api_prefix="/api")
    assert call(app, "GET", "/assets/a.js")["headers"]["cache-control"] == "public, max-age=60"
    assert call(app, "GET", "/api/a")["headers"]["cache-control"] == "no-store"


def test_unhandled_exception_becomes_a_generic_500_with_headers(caplog):
    async def boom(scope: Any, receive: Any, send: Any) -> None:
        raise RuntimeError("detalle-interno-secreto")

    app = SecurityHeadersMiddleware(UnhandledErrorMiddleware(boom))
    with caplog.at_level(logging.ERROR, logger="flowner.error"):
        result = call(app, "GET", "/api/x")
    assert result["status"] == 500
    assert b"detalle-interno-secreto" not in result["body"]
    assert result["headers"]["content-security-policy"] == CSP
    assert "detalle-interno-secreto" in caplog.text  # va a la consola, no al cliente


# --- Estáticos seguros ----------------------------------------------------------------------------


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<html>Flowner</html>", encoding="utf-8")
    (root / "assets" / "app.abc.js").write_text("1", encoding="utf-8")
    (root / "assets" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    (root / "favicon.ico").write_bytes(b"\x00")
    (tmp_path / "secret.txt").write_text("fuera", encoding="utf-8")
    return root


def test_resolve_static_serves_known_files(dist):
    assert resolve_static(dist, "/") == (dist / "index.html").resolve()
    assert resolve_static(dist, "/index.html") == (dist / "index.html").resolve()
    assert resolve_static(dist, "/assets/app.abc.js") == (dist / "assets" / "app.abc.js").resolve()


@pytest.mark.parametrize(
    "path",
    [
        "",
        "index.html",
        "//index.html",
        "/assets//app.abc.js",
        "/assets/",
        "/assets",
        "/missing.js",
        "/../secret.txt",
        "/assets/../../secret.txt",
        "/assets/./app.abc.js",
        "/assets\\app.abc.js",
        "/..\\secret.txt",
        "/index.html:stream",
        "/index.html::$DATA",
        "/assets/%2e%2e/index.html",
        "/index.html.",
        "/index.html ",
        "/CON",
        "/con.txt",
        "/assets/NUL.js",
        "/assets/Com1",
        "/assets/lpt9.css",
        "/AUX",
        "/prn",
        "/index.html\x00.png",
        "/assets/app?.js",
    ],
)
def test_resolve_static_rejects_everything_else(dist, path):
    assert resolve_static(dist, path) is None


def test_resolve_static_rejects_symlinks_that_leave_dist(dist, tmp_path):
    link = dist / "assets" / "enlace.txt"
    try:
        link.symlink_to(tmp_path / "secret.txt")
    except OSError, NotImplementedError:
        pytest.skip("este sistema no permite crear enlaces simbólicos")
    assert resolve_static(dist, "/assets/enlace.txt") is None


def test_static_middleware_content_types_and_cache(dist):
    app = StaticFilesMiddleware(reader_app, dist)
    js = call(app, "GET", "/assets/app.abc.js")
    assert js["headers"]["content-type"] == "text/javascript; charset=utf-8"
    assert js["headers"]["cache-control"] == "public, max-age=31536000, immutable"
    svg = call(app, "GET", "/assets/logo.svg")
    assert svg["headers"]["content-type"] == "image/svg+xml"
    index = call(app, "GET", "/")
    assert index["headers"]["cache-control"] == "no-cache"
    assert call(app, "GET", "/favicon.ico")["headers"]["cache-control"] == "no-cache"


def test_static_middleware_head_has_length_but_no_body(dist):
    app = StaticFilesMiddleware(reader_app, dist)
    result = call(app, "HEAD", "/")
    assert result["status"] == 200
    assert result["body"] == b""
    assert int(result["headers"]["content-length"]) == len("<html>Flowner</html>")


def test_static_middleware_405_and_404_are_json(dist):
    app = StaticFilesMiddleware(reader_app, dist)
    not_allowed = call(app, "DELETE", "/")
    assert not_allowed["status"] == 405
    assert not_allowed["headers"]["allow"] == "GET, HEAD"
    assert call(app, "GET", "/nada.js")["status"] == 404


def test_static_middleware_rejects_encoded_dots_and_separators_in_the_raw_path(dist):
    app = StaticFilesMiddleware(reader_app, dist)
    for raw in (b"/assets/%2e%2e/index.html", b"/assets%2Fapp.abc.js", b"/assets/%5Capp.abc.js"):
        result = call(app, "GET", "/assets/app.abc.js", raw_path=raw)
        assert result["status"] == 404, raw


def test_static_middleware_leaves_the_api_alone(dist):
    app = StaticFilesMiddleware(reader_app, dist, api_prefix="/api")
    assert call(app, "POST", "/api/auth/login", chunks=iter([b"x"]))["status"] == 200
    assert call(app, "POST", "/api")["status"] == 200
    assert call(app, "POST", "/apis")["status"] == 405  # no es la API: solo se sirve GET/HEAD


# --- Registro de accesos --------------------------------------------------------------------------


@pytest.fixture
def make_logger(tmp_path: Path) -> Iterator[Any]:
    """Fábrica de registradores de accesos que cierra sus archivos al terminar la prueba."""
    created: list[logging.Logger] = []

    def factory(folder: Path) -> logging.Logger:
        logger = make_access_logger(folder)
        created.append(logger)
        return logger

    yield factory
    for logger in created:
        for handler in logger.handlers:
            handler.close()


def test_clean_removes_line_breaks_and_non_ascii():
    assert "\n" not in _clean("/a\nb\r\x1b[31m")
    assert _clean("/ñ") == "/\\xf1"
    assert len(_clean("x" * 1000)) == 200


def test_access_log_writes_one_clean_line_per_request(tmp_path, make_logger):
    logger = make_logger(tmp_path / "logs")
    app = AccessLogMiddleware(reader_app, logger)
    ids = []
    for path in ("/api/health", "/api/forja\ndo"):
        result = call(app, "GET", path)
        ids.append(result["headers"]["x-request-id"])
    for handler in logger.handlers:
        handler.flush()
    lines = (tmp_path / "logs" / "access.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0].endswith(f"rid={ids[0]} user=- ip=127.0.0.1")
    assert " GET /api/health 200 " in lines[0]
    assert "\\x0a" in lines[1]
    assert len(set(ids)) == 2 and all(len(i) == 8 for i in ids)


def test_access_log_ignores_a_client_supplied_request_id(tmp_path, make_logger):
    logger = make_logger(tmp_path / "logs")
    app = AccessLogMiddleware(reader_app, logger)
    result = call(app, "GET", "/x", headers={"x-request-id": "falso"})
    assert result["headers"]["x-request-id"] != "falso"


def test_access_log_logs_even_when_the_app_raises(tmp_path, make_logger):
    async def boom(scope: Any, receive: Any, send: Any) -> None:
        raise RuntimeError("fallo")

    logger = make_logger(tmp_path / "logs")
    with pytest.raises(RuntimeError):
        call(AccessLogMiddleware(boom, logger), "GET", "/x")
    for handler in logger.handlers:
        handler.flush()
    assert " GET /x 0 " in (tmp_path / "logs" / "access.log").read_text(encoding="utf-8")


def test_access_logger_is_lazy_and_rotates(tmp_path, make_logger):
    logger = make_logger(tmp_path / "carpeta" / "nueva")
    assert not (tmp_path / "carpeta").exists(), "no se crea nada hasta la primera línea"
    handler = next(h for h in logger.handlers if hasattr(h, "maxBytes"))
    assert (handler.maxBytes, handler.backupCount) == (5 * 1024 * 1024, 5)
