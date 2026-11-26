"""Contrato H7 de `create_production_app()` (`app.web`): cabeceras, servido estático, tope de
cuerpo, límite de uso, sesiones por usuario y cookie `__Host-`.

Escritas desde `h7-contract.md`, sin mirar la implementación. Lo que el contrato no fija no se
prueba (ver los comentarios «No se prueba»).

Cómo se arma la aplicación de producción en las pruebas (todo por la configuración pública):
`settings.app_env = "production"`, `settings.web_dir` apuntando a un `dist` falso en `tmp_path`,
`settings.log_dir` a una carpeta temporal y `settings.rate_limit_per_minute` según la prueba. La
base de pruebas se inyecta cambiando `app.db.SessionLocal` (y quien lo haya importado), porque la
API montada en `/api` puede ser otra instancia de FastAPI y sus `dependency_overrides` no se ven
desde fuera.
"""

import asyncio
import itertools
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app import db as db_module
from app.config import settings
from app.models import UserSession
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL, PASSWORD

MAX_BODY = 1_048_576
CHUNK = 65_536
SECRET_MARKER = "SECRETO-FUERA-DE-DIST-9f2c"
ASSET_JS = "/assets/app.abc123.js"
ASSET_CSS = "/assets/app.abc123.css"

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
EXPECTED_HEADERS = {
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}
PERMISSIONS = ("camera=()", "microphone=()", "geolocation=()", "payment=()", "usb=()")
TOO_BIG = {"detail": "La petición es demasiado grande."}
TOO_MANY = {"detail": "Demasiadas peticiones. Espera un momento."}


# --- Montaje ------------------------------------------------------------------------------------


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """Un `frontend\\dist` falso; fuera de él queda un archivo que nunca debe salir."""
    (tmp_path / "secret.txt").write_text(SECRET_MARKER, encoding="utf-8")
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(
        "<!doctype html><html><head><title>Flowner</title>"
        '<link rel="stylesheet" href="/assets/app.abc123.css"></head>'
        '<body><div id="root"></div><script type="module" src="/assets/app.abc123.js"></script>'
        "</body></html>",
        encoding="utf-8",
    )
    (root / "assets" / "app.abc123.js").write_text("console.log('flowner');", encoding="utf-8")
    (root / "assets" / "app.abc123.css").write_text("body{margin:0}", encoding="utf-8")
    return root


@pytest.fixture
def build_prod(
    engine: Engine,
    users: dict[str, int],
    dist: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., Any]:
    """Fábrica de la aplicación de producción sobre la base de pruebas."""

    def build(rate_limit: int = 100_000) -> Any:
        monkeypatch.setattr(settings, "app_env", "production")
        monkeypatch.setattr(settings, "web_dir", dist)
        monkeypatch.setattr(settings, "log_dir", tmp_path / "logs")
        monkeypatch.setattr(settings, "rate_limit_per_minute", rate_limit)
        from app.web import create_production_app

        application = create_production_app()

        original = db_module.SessionLocal
        replacement = sessionmaker(bind=engine, expire_on_commit=False)
        for name, module in list(sys.modules.items()):
            if name.startswith("app") and getattr(module, "SessionLocal", None) is original:
                monkeypatch.setattr(module, "SessionLocal", replacement)
        monkeypatch.setattr(db_module, "engine", engine)
        return application

    return build


@pytest.fixture
def new_prod_client(
    build_prod: Callable[..., Any],
) -> Iterator[Callable[..., TestClient]]:
    """Clientes HTTPS (la cookie `Secure` solo viaja por HTTPS) contra una misma aplicación."""
    state: dict[str, Any] = {}
    created: list[TestClient] = []

    def factory(rate_limit: int | None = None) -> TestClient:
        if "app" not in state:
            state["app"] = build_prod() if rate_limit is None else build_prod(rate_limit)
        client = TestClient(
            state["app"], base_url="https://testserver", raise_server_exceptions=False
        )
        created.append(client)
        return client

    yield factory
    for client in created:
        client.close()


@pytest.fixture
def prod(new_prod_client: Callable[..., TestClient]) -> TestClient:
    return new_prod_client()


def prod_login(client: TestClient, email: str = ADMIN_EMAIL) -> TestClient:
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


# --- Llamada ASGI cruda (ruta exacta y cuerpo por trozos contados) -----------------------------


def asgi_call(
    application: Any,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    chunks: Iterator[bytes] | None = None,
    raw_path: bytes | None = None,
) -> dict[str, Any]:
    """Llama a la aplicación como lo haría un servidor ASGI: `path` ya decodificado y `raw_path`
    tal como llegó. Devuelve estado, cabeceras, cuerpo y los bytes del cuerpo que la app leyó.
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
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": raw_path if raw_path is not None else path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 443),
    }

    async def run() -> None:
        await asyncio.wait_for(application(scope, receive, send), timeout=30)

    asyncio.run(run())
    return result


# --- Cabeceras ----------------------------------------------------------------------------------


def assert_security_headers(headers: Any) -> None:
    lowered = {k.lower(): v for k, v in headers.items()}
    for name, value in EXPECTED_HEADERS.items():
        assert lowered.get(name) == value, (name, lowered.get(name))
    policy = lowered.get("permissions-policy", "")
    for item in PERMISSIONS:
        assert item in policy.replace(" ", ""), (item, policy)
    assert "server" not in lowered, "no debe haber cabecera Server"


@pytest.mark.parametrize("path", ["/api/health", "/api/auth/me", "/", ASSET_JS, ASSET_CSS])
def test_every_response_carries_the_security_headers(prod, path):
    response = prod.get(path)
    assert response.status_code in (200, 401), (path, response.status_code)
    assert_security_headers(response.headers)


def test_error_and_method_responses_also_carry_the_security_headers(prod):
    for response in (
        prod.get("/api/docs"),
        prod.post("/"),
        prod.get("/api/auth/me"),
        prod.post("/api/auth/login", json={"email": "no-es-correo", "password": "x"}),
    ):
        assert_security_headers(response.headers)


def test_the_413_response_carries_the_security_headers(prod):
    response = prod.post("/api/auth/login", content=b"x" * (MAX_BODY + 1))
    assert response.status_code == 413
    assert_security_headers(response.headers)


def test_api_responses_are_never_cached(prod):
    for path in ("/api/health", "/api/auth/me"):
        assert "no-store" in prod.get(path).headers["cache-control"]
    login = prod.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
    assert "no-store" in login.headers["cache-control"]


def test_hashed_assets_are_cached_for_a_year_and_immutable(prod):
    for path in (ASSET_JS, ASSET_CSS):
        response = prod.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_index_html_is_served_at_root_and_never_cached_blindly(prod):
    response = prod.get("/")
    assert response.status_code == 200
    assert "Flowner" in response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"


def test_static_assets_are_served_with_their_content(prod):
    js = prod.get(ASSET_JS)
    assert js.status_code == 200
    assert "flowner" in js.text
    assert "javascript" in js.headers["content-type"]
    css = prod.get(ASSET_CSS)
    assert css.headers["content-type"].startswith("text/css")


def test_every_response_has_a_request_id(prod):
    for path in ("/api/health", "/", ASSET_JS):
        assert prod.get(path).headers.get("x-request-id"), path
    first = prod.get("/api/health").headers["x-request-id"]
    second = prod.get("/api/health").headers["x-request-id"]
    assert first != second


# --- API bajo /api ------------------------------------------------------------------------------


def test_api_lives_under_api_and_health_is_minimal(prod):
    response = prod.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_requires_a_session_under_api(prod, users):
    assert prod.get("/api/auth/me").status_code == 401
    assert prod.get("/api/tasks").status_code == 401
    assert prod.get("/api/ops/status").status_code == 401


@pytest.mark.parametrize("path", ["/api/docs", "/api/openapi.json", "/api/redoc"])
def test_interactive_docs_are_not_published(prod, path):
    assert prod.get(path).status_code == 404


def test_a_full_session_works_through_the_production_app(prod, users):
    prod_login(prod, DEV_EMAIL)
    me = prod.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == DEV_EMAIL
    assert prod.post("/api/auth/logout").status_code == 204
    assert prod.get("/api/auth/me").status_code == 401


# --- Cookie de sesión ---------------------------------------------------------------------------


def test_production_session_cookie_is_a_host_prefixed_cookie(prod, users):
    response = prod.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
    assert response.status_code == 200
    raw = response.headers["set-cookie"]
    assert raw.startswith("__Host-flowner_session="), raw.split("=")[0]
    attributes = [part.strip().lower() for part in raw.split(";")[1:]]
    assert "secure" in attributes
    assert "httponly" in attributes
    assert "samesite=strict" in attributes
    assert "path=/" in attributes
    assert not any(part.startswith("domain") for part in attributes), "__Host- prohíbe Domain"
    assert "flowner_session" in [c.name.removeprefix("__Host-") for c in prod.cookies.jar]


def test_the_plain_cookie_name_is_not_used_in_production(prod, users):
    response = prod.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
    cookies = response.headers.get_list("set-cookie")
    assert cookies and all(not c.startswith("flowner_session=") for c in cookies)


def test_logout_expires_the_host_prefixed_cookie(prod, users):
    prod_login(prod)
    response = prod.post("/api/auth/logout")
    assert response.status_code == 204
    raw = response.headers["set-cookie"]
    assert raw.startswith("__Host-flowner_session=")
    assert "max-age=0" in raw.lower() or "expires=" in raw.lower()


# --- Archivos estáticos seguros -----------------------------------------------------------------

TRAVERSAL_PATHS = [
    "/../secret.txt",
    "/assets/../../secret.txt",
    "/assets/../../../secret.txt",
    "/..\\secret.txt",
    "/assets/..\\..\\secret.txt",
    "/assets/%2e%2e/%2e%2e/secret.txt",
    "/%2e%2e/secret.txt",
    "/assets/..%2f..%2fsecret.txt",
    "/assets/%2e%2e%2f%2e%2e%2fsecret.txt",
    "/assets/%5c..%5csecret.txt",
    "/assets/./../../secret.txt",
]


@pytest.mark.parametrize("path", TRAVERSAL_PATHS)
def test_paths_that_climb_out_of_dist_are_404(prod, path):
    result = asgi_call(prod_app_of(prod), "GET", path)
    assert result["status"] == 404, (path, result["status"])
    assert SECRET_MARKER.encode() not in result["body"]


def test_the_same_traversal_paths_through_the_test_client_are_404_or_not_found(prod):
    for path in (
        "/%2e%2e/secret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "/assets/..%2fsecret.txt",
    ):
        response = prod.get(path)
        assert response.status_code == 404, path
        assert SECRET_MARKER not in response.text


WINDOWS_TRICKS = [
    "/index.html::$DATA",
    "/index.html:stream",
    "/assets/app.abc123.js::$DATA",
    "/assets/app.abc123.js:Zone.Identifier",
    "/CON",
    "/con.txt",
    "/assets/NUL",
    "/assets/nul.js",
    "/assets/AUX.css",
    "/PRN",
    "/assets/COM1",
    "/assets/LPT1.js",
]


@pytest.mark.parametrize("path", WINDOWS_TRICKS)
def test_alternate_streams_and_reserved_windows_names_are_404(prod, path):
    result = asgi_call(prod_app_of(prod), "GET", path)
    assert result["status"] == 404, (path, result["status"])


def test_there_is_no_directory_listing(prod):
    for path in ("/assets", "/assets/"):
        response = prod.get(path, follow_redirects=True)
        assert response.status_code < 500
        assert "app.abc123.js" not in response.text, path
    result = asgi_call(prod_app_of(prod), "GET", "/assets/")
    assert b"app.abc123.js" not in result["body"]


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
@pytest.mark.parametrize("path", ["/", ASSET_JS])
def test_static_files_only_accept_get_and_head(prod, method, path):
    assert prod.request(method, path).status_code == 405


def test_head_is_allowed_on_static_files(prod):
    for path in ("/", ASSET_JS):
        response = prod.head(path)
        assert response.status_code == 200
        assert response.content == b""
        assert_security_headers(response.headers)


# --- Tope de cuerpo -----------------------------------------------------------------------------


def test_a_declared_body_over_one_mib_is_413(prod, users):
    response = prod.post("/api/auth/login", content=b"x" * (MAX_BODY + 1))
    assert response.status_code == 413
    assert response.json() == TOO_BIG


def test_a_body_of_exactly_one_mib_is_not_413(prod, users):
    padding = "a" * (MAX_BODY - len('{"email":"a@empresa.co","password":"x","pad":""}'))
    body = f'{{"email":"a@empresa.co","password":"x","pad":"{padding}"}}'.encode()
    assert len(body) == MAX_BODY
    response = prod.post(
        "/api/auth/login", content=body, headers={"content-type": "application/json"}
    )
    assert response.status_code != 413


def test_the_body_cap_applies_before_authentication_and_to_authenticated_users_too(prod, users):
    prod_login(prod)
    response = prod.post("/api/tasks", content=b"x" * (MAX_BODY + 1))
    assert response.status_code == 413
    assert response.json() == TOO_BIG
    anonymous = prod.__class__(
        prod.app, base_url="https://testserver", raise_server_exceptions=False
    )
    assert anonymous.post("/api/tasks", content=b"x" * (MAX_BODY + 1)).status_code == 413


def test_a_chunked_body_over_one_mib_is_413(prod, users):
    def body() -> Iterator[bytes]:
        for _ in range(20):  # 1,25 MiB sin Content-Length: Transfer-Encoding: chunked
            yield b"a" * CHUNK

    response = prod.post(
        "/api/auth/login", content=body(), headers={"content-type": "application/json"}
    )
    assert response.status_code == 413
    assert response.json() == TOO_BIG


def test_a_chunked_body_under_the_cap_is_not_413(prod, users):
    def body() -> Iterator[bytes]:
        yield b'{"email":"no-es-correo",'
        yield b'"password":"x"}'

    response = prod.post(
        "/api/auth/login", content=body(), headers={"content-type": "application/json"}
    )
    assert response.status_code == 422


def test_the_cap_counts_bytes_actually_read_and_stops_reading(prod, users):
    """Un cuerpo por trozos que no declara tamaño: la app corta sin leer más de un trozo de más."""
    chunks = itertools.islice(itertools.repeat(b"a" * CHUNK), 400)  # 25 MiB disponibles
    result = asgi_call(
        prod_app_of(prod),
        "POST",
        "/api/auth/login",
        headers={"content-type": "application/json"},
        chunks=chunks,
    )
    assert result["status"] == 413
    assert result["delivered"] <= MAX_BODY + CHUNK, result["delivered"]
    assert result["delivered"] > 0


def test_a_lying_content_length_cannot_sneak_a_big_body_through(prod, users):
    """Declara 10 bytes pero envía más de 1 MiB: manda lo realmente leído."""
    chunks = itertools.islice(itertools.repeat(b"a" * CHUNK), 400)
    result = asgi_call(
        prod_app_of(prod),
        "POST",
        "/api/auth/login",
        headers={"content-type": "application/json", "content-length": "10"},
        chunks=chunks,
    )
    assert result["status"] in (400, 413)
    assert result["delivered"] <= MAX_BODY + CHUNK


# --- Límite de uso por usuario ------------------------------------------------------------------


def test_rate_limit_answers_429_with_retry_after(new_prod_client, users):
    client = new_prod_client(rate_limit=5)
    prod_login(client)
    statuses = [client.get("/api/auth/me").status_code for _ in range(5)]
    assert statuses == [200] * 5
    blocked = client.get("/api/auth/me")
    assert blocked.status_code == 429
    assert blocked.json() == TOO_MANY
    retry_after = blocked.headers["retry-after"]
    assert retry_after.isdigit()
    assert 1 <= int(retry_after) <= 60
    assert_security_headers(blocked.headers)
    assert client.get("/api/auth/me").status_code == 429


def test_the_limit_is_per_user(new_prod_client, users):
    first = prod_login(new_prod_client(rate_limit=5), ADMIN_EMAIL)
    second = prod_login(new_prod_client(), DEV_EMAIL)
    for _ in range(5):
        assert first.get("/api/auth/me").status_code == 200
    assert first.get("/api/auth/me").status_code == 429
    assert second.get("/api/auth/me").status_code == 200


def test_health_is_not_counted_and_never_limited(new_prod_client, users):
    client = new_prod_client(rate_limit=5)
    prod_login(client)
    for _ in range(30):
        assert client.get("/api/health").status_code == 200
    assert [client.get("/api/auth/me").status_code for _ in range(5)] == [200] * 5
    assert client.get("/api/auth/me").status_code == 429
    assert client.get("/api/health").status_code == 200


def test_requests_without_a_session_are_not_rate_limited(new_prod_client, users):
    client = new_prod_client(rate_limit=3)
    for _ in range(12):
        assert client.get("/api/auth/me").status_code == 401
    wrong = [
        client.post("/api/auth/login", json={"email": "otro@empresa.co", "password": "x"})
        for _ in range(4)
    ]
    assert all(r.status_code != 429 for r in wrong)


def test_static_files_are_not_blocked_by_the_api_limit(new_prod_client, users):
    client = new_prod_client(rate_limit=3)
    for _ in range(10):
        assert client.get(ASSET_JS).status_code == 200


# --- Sesiones por usuario -----------------------------------------------------------------------


def _session_count(engine: Engine, user_id: int) -> int:
    with Session(engine) as db:
        return len(db.scalars(select(UserSession).where(UserSession.user_id == user_id)).all())


def test_the_eleventh_session_deletes_the_oldest(new_prod_client, engine, users, fake_clock):
    admin_id = users[ADMIN_EMAIL]
    clients = []
    for _ in range(10):
        clients.append(prod_login(new_prod_client()))
        fake_clock.advance(seconds=1)
    assert _session_count(engine, admin_id) == 10
    assert all(c.get("/api/auth/me").status_code == 200 for c in clients)

    newest = prod_login(new_prod_client())
    assert _session_count(engine, admin_id) == 10
    assert clients[0].get("/api/auth/me").status_code == 401, "la más antigua debe haberse borrado"
    assert all(c.get("/api/auth/me").status_code == 200 for c in clients[1:])
    assert newest.get("/api/auth/me").status_code == 200


def test_the_oldest_session_is_chosen_by_last_activity(new_prod_client, engine, users, fake_clock):
    clients = []
    for _ in range(10):
        clients.append(prod_login(new_prod_client()))
        fake_clock.advance(seconds=1)
    fake_clock.advance(seconds=100)
    assert clients[0].get("/api/auth/me").status_code == 200  # la más antigua vuelve a estar activa

    prod_login(new_prod_client())
    assert _session_count(engine, users[ADMIN_EMAIL]) == 10
    assert clients[0].get("/api/auth/me").status_code == 200
    assert clients[1].get("/api/auth/me").status_code == 401, "ahora la menos reciente es la 2.ª"


def test_ties_in_activity_are_broken_by_id(new_prod_client, engine, users):
    clients = [prod_login(new_prod_client()) for _ in range(10)]  # el reloj no avanza
    prod_login(new_prod_client())
    assert clients[0].get("/api/auth/me").status_code == 401
    assert clients[1].get("/api/auth/me").status_code == 200
    assert _session_count(engine, users[ADMIN_EMAIL]) == 10


def test_the_session_cap_is_per_user(new_prod_client, engine, users):
    for _ in range(10):
        prod_login(new_prod_client(), ADMIN_EMAIL)
    other = prod_login(new_prod_client(), DEV_EMAIL)
    assert _session_count(engine, users[ADMIN_EMAIL]) == 10
    assert _session_count(engine, users[DEV_EMAIL]) == 1
    assert other.get("/api/auth/me").status_code == 200


# --- Registro de accesos ------------------------------------------------------------------------


def test_access_log_has_one_line_per_request_without_secrets(prod, tmp_path, users):
    login = prod.post(
        "/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": PASSWORD},
        params={"token": "CONSULTA-SECRETA"},
    )
    assert login.status_code == 200
    prod.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    prod.get("/api/health", params={"q": "CONSULTA-SECRETA"})

    log_file = tmp_path / "logs" / "access.log"
    assert log_file.exists(), "el registro va a <log_dir>\\access.log"
    text = log_file.read_text(encoding="utf-8")
    health_lines = [line for line in text.splitlines() if "/api/health" in line]
    assert len(health_lines) == 1
    assert "GET" in health_lines[0] and "200" in health_lines[0]
    login_lines = [line for line in text.splitlines() if "/api/auth/login" in line]
    assert len(login_lines) == 1
    assert "POST" in login_lines[0]
    for forbidden in ("CONSULTA-SECRETA", PASSWORD, login.json()["csrf_token"], "__Host-"):
        assert forbidden not in text, forbidden
    cookie_value = prod.cookies.get("__Host-flowner_session")
    assert cookie_value and cookie_value not in text


# --- Utilidades ---------------------------------------------------------------------------------


def prod_app_of(client: TestClient) -> Any:
    return client.app
