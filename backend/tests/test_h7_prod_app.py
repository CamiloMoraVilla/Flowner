"""`create_production_app()` por dentro: lo que no cubren las pruebas de contrato (límite con las
sustituciones de `get_db`, dirección real, registro de accesos con usuario, 500 genérico, cookie y
tope de sesiones configurables, aplicación de desarrollo intacta).
"""

import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import app.web as web
from app.config import Settings, settings
from app.db import get_db
from app.main import create_app
from app.models import AuditLog, LoginAttempt, UserSession
from app.security import sessions
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL, PASSWORD


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>Flowner</title>", encoding="utf-8")
    return root


@pytest.fixture
def build(
    engine: Engine, dist: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., Any]]:
    """Fábrica de la app de producción sobre la base de pruebas, inyectada con
    `dependency_overrides` (el mismo mecanismo de las demás pruebas).
    """
    created: list[Any] = []

    def factory(**overrides: Any) -> Any:
        values = {
            "app_env": "production",
            "web_dir": dist,
            "log_dir": tmp_path / "logs",
            "rate_limit_per_minute": 100_000,
        } | overrides
        for name, value in values.items():
            monkeypatch.setattr(settings, name, value)

        def override_get_db() -> Iterator[Session]:
            with Session(engine, expire_on_commit=False) as db:
                yield db

        application = web.create_production_app()
        application.dependency_overrides[get_db] = override_get_db
        created.append(application)
        return application

    yield factory


def client_of(application: Any) -> TestClient:
    return TestClient(application, base_url="https://testserver", raise_server_exceptions=False)


def login(client: TestClient, email: str = ADMIN_EMAIL) -> TestClient:
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def access_lines(tmp_path: Path) -> list[str]:
    path = tmp_path / "logs" / "access.log"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


# --- Rutas y documentación ------------------------------------------------------------------------


def test_production_app_hides_the_docs_even_when_app_env_is_development(build, users):
    application = build(app_env="development")
    client = client_of(application)
    for path in ("/api/docs", "/api/redoc", "/api/openapi.json", "/docs", "/openapi.json"):
        assert client.get(path).status_code == 404, path


def test_the_api_is_only_under_the_prefix_in_production(build, users):
    client = client_of(build())
    assert client.get("/api/health").status_code == 200
    assert client.get("/health").status_code == 404  # no es API ni archivo: JSON 404
    assert client.get("/auth/me").status_code == 404


def test_unknown_api_routes_are_json_404_with_headers(build, users):
    response = client_of(build()).get("/api/no-existe")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert "content-security-policy" in response.headers


def test_development_app_is_untouched(users, engine):
    application = create_app()
    client = TestClient(application)
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/api/health").status_code == 404
    assert client.get("/docs").status_code == 200  # solo si APP_ENV no es production
    assert "x-request-id" not in client.get("/health").headers
    assert "content-security-policy" not in client.get("/health").headers


# --- Dirección real del cliente -------------------------------------------------------------------


def test_forwarded_headers_are_ignored_for_the_client_address(build, users, engine):
    client = client_of(build())
    response = client.post(
        "/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": "incorrecta"},
        headers={"X-Forwarded-For": "203.0.113.9", "X-Real-IP": "203.0.113.10"},
    )
    assert response.status_code == 401
    with Session(engine) as db:
        attempt_ips = set(db.scalars(select(LoginAttempt.ip)))
        audit_ips = set(db.scalars(select(AuditLog.ip)))
    assert attempt_ips == {"testclient"}
    assert audit_ips == {"testclient"}


def test_session_ip_is_the_peer_address(build, users, engine):
    login(client_of(build()))
    with Session(engine) as db:
        assert set(db.scalars(select(UserSession.ip))) == {"testclient"}


# --- Límite de uso --------------------------------------------------------------------------------


def test_rate_limit_works_with_dependency_overrides(build, users):
    client = login(client_of(build(rate_limit_per_minute=3)))
    assert [client.get("/api/auth/me").status_code for _ in range(3)] == [200, 200, 200]
    blocked = client.get("/api/auth/me")
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


def test_rate_limit_zero_disables_it(build, users):
    client = login(client_of(build(rate_limit_per_minute=0)))
    assert all(client.get("/api/auth/me").status_code == 200 for _ in range(30))


def test_an_unknown_or_forged_cookie_does_not_consume_anyones_quota(build, users):
    application = build(rate_limit_per_minute=2)
    victim = login(client_of(application))
    forger = client_of(application)
    forger.cookies.set("__Host-flowner_session", "inventada", domain="testserver")
    assert all(forger.get("/api/auth/me").status_code == 401 for _ in range(10))
    assert victim.get("/api/auth/me").status_code == 200


def test_the_development_app_only_limits_when_the_variable_is_explicit(
    users, engine, monkeypatch, fake_clock
):
    def make_client() -> TestClient:
        application = create_app()

        def override_get_db() -> Iterator[Session]:
            with Session(engine, expire_on_commit=False) as db:
                yield db

        application.dependency_overrides[get_db] = override_get_db
        return TestClient(application)

    # Fijar el valor en el objeto `settings` (como en otras pruebas) lo marca como explícito para
    # siempre; aquí se simula primero que viene sin fijar y luego que sí.
    monkeypatch.setattr(Settings, "rate_limit_is_explicit", property(lambda self: False))
    unlimited = make_client()
    response = unlimited.post("/auth/login", json={"email": DEV_EMAIL, "password": PASSWORD})
    assert response.status_code == 200
    assert all(unlimited.get("/auth/me").status_code == 200 for _ in range(10))

    monkeypatch.setattr(settings, "rate_limit_per_minute", 2)
    monkeypatch.setattr(Settings, "rate_limit_is_explicit", property(lambda self: True))
    limited = make_client()
    limited.post("/auth/login", json={"email": DEV_EMAIL, "password": PASSWORD})
    assert [limited.get("/auth/me").status_code for _ in range(3)] == [200, 200, 429]
    assert limited.get("/health").status_code == 200  # /health nunca se limita


def test_explicit_variable_is_detected_from_the_environment(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "50")
    assert Settings(_env_file=None).rate_limit_is_explicit
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE")
    assert not Settings(_env_file=None).rate_limit_is_explicit
    assert Settings(_env_file=None).rate_limit_per_minute == 300


# --- Registro de accesos --------------------------------------------------------------------------


def test_access_log_records_the_user_id_of_authenticated_requests(build, users, tmp_path):
    client = login(client_of(build()))
    client.get("/api/auth/me")
    client.get("/api/health")
    lines = access_lines(tmp_path)
    me = next(line for line in lines if "/api/auth/me" in line)
    health = next(line for line in lines if "/api/health" in line)
    assert f" user={users[ADMIN_EMAIL]} ip=" in me
    assert " user=- ip=" in health
    login_line = next(line for line in lines if "/api/auth/login" in line)
    assert " user=- ip=" in login_line  # al entrar todavía no había sesión


def test_access_log_has_a_line_for_blocked_and_oversized_requests(build, users, tmp_path):
    application = build(rate_limit_per_minute=1)
    client = login(client_of(application))
    client.get("/api/auth/me")
    assert client.get("/api/auth/me").status_code == 429
    assert client.post("/api/tasks", content=b"x" * 2_000_000).status_code == 413
    text = "\n".join(access_lines(tmp_path))
    assert " 429 " in text and " 413 " in text


def test_unhandled_exception_is_a_generic_500_logged_and_with_headers(
    build, users, tmp_path, caplog
):
    application = build()

    @application.get("/api/boom")
    def boom() -> None:
        raise RuntimeError("clave-interna-123")

    client = client_of(application)
    with caplog.at_level(logging.ERROR, logger="flowner.error"):
        response = client.get("/api/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "Error interno del servidor."}
    assert "clave-interna-123" not in response.text
    assert "content-security-policy" in response.headers
    assert response.headers["x-request-id"]
    assert any(" GET /api/boom 500 " in line for line in access_lines(tmp_path))
    assert "clave-interna-123" not in "\n".join(access_lines(tmp_path))


# --- Cookie y sesiones ----------------------------------------------------------------------------


def test_cookie_name_depends_on_the_environment(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "development")
    assert sessions.cookie_name() == "flowner_session"
    monkeypatch.setattr(settings, "app_env", "production")
    assert sessions.cookie_name() == "__Host-flowner_session"


def test_session_cap_is_configurable(build, users, engine):
    application = build(max_sessions_per_user=2)
    first = login(client_of(application))
    second = login(client_of(application))
    third = login(client_of(application))
    assert first.get("/api/auth/me").status_code == 401  # la más antigua
    assert second.get("/api/auth/me").status_code == 200
    assert third.get("/api/auth/me").status_code == 200
    with Session(engine) as db:
        assert len(db.scalars(select(UserSession)).all()) == 2


def test_session_cap_never_drops_below_one(build, users, engine):
    application = build(max_sessions_per_user=1)
    login(client_of(application))
    survivor = login(client_of(application))
    assert survivor.get("/api/auth/me").status_code == 200


def test_the_logout_cookie_is_the_host_prefixed_one(build, users):
    client = login(client_of(build()))
    response = client.post("/api/auth/logout")
    assert response.status_code == 204
    assert response.headers["set-cookie"].startswith("__Host-flowner_session=")


# --- Construcción ---------------------------------------------------------------------------------


def test_production_app_is_built_lazily_and_only_once(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "_production_app", None)
    monkeypatch.setattr(settings, "log_dir", tmp_path / "logs")
    first = web.production_app
    assert web.production_app is first
    assert not (tmp_path / "logs").exists(), "importar la app no crea carpetas ni archivos"


def test_missing_attributes_still_raise():
    with pytest.raises(AttributeError):
        web.no_existe  # noqa: B018
