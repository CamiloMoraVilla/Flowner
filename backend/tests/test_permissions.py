"""Quién puede qué: sin sesión no se ve nada y cada rol solo hace lo suyo."""

import pytest
from fastapi.routing import APIRoute

from app.config import settings
from app.main import app, create_app
from app.security.deps import get_current_session

# Únicas rutas que no exigen sesión.
PUBLIC_ROUTES = {("POST", "/auth/login"), ("GET", "/health")}

# (método, ruta, cuerpo) de las rutas que solo puede usar el administrador.
ADMIN_ONLY = [
    ("GET", "/users", None),
    ("POST", "/users", {"name": "X", "email": "x@empresa.co", "password": "una-clave-larga-123"}),
    ("PATCH", "/users/1", {"name": "Otro"}),
    ("POST", "/clients", {"name": "Cliente nuevo"}),
    ("PATCH", "/clients/1", {"name": "Otro"}),
    ("GET", "/audit", None),
    ("GET", "/ops/status", None),
]

# Rutas para cualquier usuario con sesión.
ANY_SESSION = [
    ("GET", "/auth/me", None),
    ("POST", "/auth/logout", None),
    ("POST", "/auth/change-password", {"current_password": "x", "new_password": "y"}),
    ("GET", "/clients", None),
    ("GET", "/tasks", None),
    ("GET", "/tasks/closed", None),
    (
        "POST",
        "/tasks",
        {
            "title": "X",
            "client_id": 1,
            "type": "bot",
            "category": 1,
            "start_date": "2026-11-17",
        },
    ),
    (
        "POST",
        "/tasks/preview-end",
        {"type": "bot", "category": 1, "start_date": "2026-11-17"},
    ),
    ("PATCH", "/tasks/1", {"title": "Otro"}),
    ("POST", "/tasks/1/pause", None),
    ("POST", "/tasks/1/resume", None),
    ("POST", "/tasks/1/send-to-testing", None),
    ("POST", "/tasks/1/test-result", {"result": "passed"}),
    # Solo el líder, pero lo decide el servicio (404 antes que 403): ver el último bloque de abajo.
    ("POST", "/tasks/1/set-status", {"to": "closed", "reason": "Motivo de prueba"}),
    ("GET", "/testing", None),
    ("GET", "/gantt", None),
    ("GET", "/dashboard", None),
    ("GET", "/dashboard/due-soon", None),
    ("GET", "/calendar/holidays?year=2026", None),
]


# Rutas que FastAPI añade solo para la documentación (apagadas en producción).
DOCS_ROUTES = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def _dependency_calls(dependant) -> set:
    calls = set()
    for sub in dependant.dependencies:
        calls.add(sub.call)
        calls |= _dependency_calls(sub)
    return calls


def _all_routes(application=app):
    """(ruta, métodos, dependencias) de todas las rutas, también las de los routers incluidos.

    FastAPI 0.162 guarda los routers incluidos como objetos `_IncludedRouter`; si una versión
    futura cambia eso, esta función falla con un error claro en vez de dejar rutas sin revisar.
    """
    found = []
    for route in application.routes:
        if isinstance(route, APIRoute):
            found.append((route.path, route.methods, route.dependant))
        elif hasattr(route, "effective_route_contexts"):
            for context in route.effective_route_contexts():
                found.append((context.path, context.methods, context.dependant))
        elif getattr(route, "path", None) not in DOCS_ROUTES:
            pytest.fail(f"Tipo de ruta desconocido, no se puede revisar: {route!r}")
    return found


def test_route_discovery_sees_every_router():
    """Protege contra que `_all_routes` pase en vacío y la prueba de abajo no revise nada."""
    seen = {(method, path) for path, methods, _ in _all_routes() for method in methods}
    assert seen >= {
        ("POST", "/auth/login"),
        ("POST", "/auth/logout"),
        ("GET", "/auth/me"),
        ("POST", "/auth/change-password"),
        ("GET", "/users"),
        ("POST", "/users"),
        ("PATCH", "/users/{user_id}"),
        ("GET", "/clients"),
        ("POST", "/clients"),
        ("PATCH", "/clients/{client_id}"),
        ("GET", "/tasks"),
        ("GET", "/tasks/closed"),
        ("POST", "/tasks"),
        ("POST", "/tasks/preview-end"),
        ("PATCH", "/tasks/{task_id}"),
        ("POST", "/tasks/{task_id}/pause"),
        ("POST", "/tasks/{task_id}/resume"),
        ("POST", "/tasks/{task_id}/send-to-testing"),
        ("POST", "/tasks/{task_id}/test-result"),
        ("POST", "/tasks/{task_id}/set-status"),
        ("GET", "/testing"),
        ("GET", "/gantt"),
        ("GET", "/dashboard"),
        ("GET", "/dashboard/due-soon"),
        ("GET", "/calendar/holidays"),
        ("GET", "/audit"),
        ("GET", "/ops/status"),
        ("GET", "/health"),
    }


def test_every_route_requires_a_session_unless_it_is_public():
    """Si una ruta nueva (H3 en adelante) olvida declarar la sesión, esta prueba falla."""
    unprotected = []
    for path, methods, dependant in _all_routes():
        for method in methods - {"HEAD", "OPTIONS"}:
            if (method, path) in PUBLIC_ROUTES:
                continue
            if get_current_session not in _dependency_calls(dependant):
                unprotected.append((method, path))
    assert unprotected == []


def test_public_routes_list_has_no_stale_entries():
    existing = {(method, path) for path, methods, _ in _all_routes() for method in methods}
    assert PUBLIC_ROUTES <= existing


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ONLY + ANY_SESSION)
def test_anonymous_gets_401_everywhere(anonymous, method, path, body):
    response = anonymous.request(method, path, json=body)
    assert response.status_code == 401
    assert response.json() == {"detail": "Debes iniciar sesión."}


@pytest.mark.parametrize(("method", "path"), [("POST", "/clients"), ("POST", "/users")])
def test_anonymous_gets_401_before_body_validation(anonymous, method, path):
    assert anonymous.request(method, path).status_code == 401


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ONLY)
def test_developer_gets_403_on_admin_routes(dev, method, path, body):
    response = dev.request(method, path, json=body)
    assert response.status_code == 403
    assert response.json() == {"detail": "No tienes permiso para esta acción."}


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ONLY)
def test_admin_is_allowed_on_admin_routes(admin, method, path, body):
    response = admin.request(method, path, json=body)
    # Puede ser 2xx o un error de negocio (409 si ya existe), nunca 401 ni 403.
    assert response.status_code not in (401, 403)


def test_developer_can_use_session_routes(dev):
    assert dev.get("/auth/me").status_code == 200


def test_developer_can_list_clients_but_not_create_or_edit_them(dev):
    assert dev.get("/clients").status_code == 200
    for method, path, body in (
        ("POST", "/clients", {"name": "Cliente nuevo"}),
        ("PATCH", "/clients/1", {"name": "Otro"}),
    ):
        response = dev.request(method, path, json=body)
        assert response.status_code == 403
        assert response.json() == {"detail": "No tienes permiso para esta acción."}


@pytest.mark.parametrize(
    ("method", "path", "body"), [r for r in ANY_SESSION if r[1].startswith("/tasks")]
)
def test_developer_is_not_denied_on_task_routes(dev, method, path, body):
    # Puede ser 2xx o un error de negocio (el cliente 1 no existe: 422 o 404), nunca 401 ni 403.
    assert dev.request(method, path, json=body).status_code not in (401, 403)


def test_set_status_is_for_the_admin_only(admin, dev, users):
    """El servicio lo decide: 404 si la tarea no existe y 403 al desarrollador, aunque sea el
    responsable. El líder lo usa.
    """
    body = {"to": "closed", "reason": "Cerrada por el líder"}
    client = admin.post("/clients", json={"name": "Cliente"}).json()["id"]
    created = dev.post(
        "/tasks",
        json={
            "title": "T",
            "client_id": client,
            "type": "bot",
            "category": 1,
            "start_date": "2026-11-17",
        },
    )
    assert created.status_code == 201, created.text
    path = f"/tasks/{created.json()['id']}/set-status"

    denied = dev.post(path, json=body)
    assert denied.status_code == 403
    assert denied.json() == {"detail": "Solo el líder puede cambiar el estado a mano."}
    assert dev.post("/tasks/999/set-status", json=body).status_code == 404
    assert admin.post(path, json=body).status_code == 200


def test_health_is_public_and_returns_no_data(anonymous):
    response = anonymous.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_responses_carry_security_headers(anonymous):
    response = anonymous.get("/health")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_api_docs_are_public_only_outside_production(monkeypatch):
    development = create_app()
    assert any(getattr(route, "path", "") == "/docs" for route in development.routes)

    monkeypatch.setattr(settings, "app_env", "production")
    production = create_app()
    paths = {getattr(route, "path", "") for route in production.routes}
    assert not paths & {"/docs", "/redoc", "/openapi.json"}


def test_default_configuration_is_production(monkeypatch):
    """Sin APP_ENV (un .env perdido) la app debe arrancar en modo seguro, no en desarrollo."""
    from app.config import Settings

    monkeypatch.delenv("APP_ENV", raising=False)
    assert Settings(_env_file=None).is_production


def test_no_cors_headers_are_sent(anonymous):
    response = anonymous.get("/health", headers={"Origin": "https://malo.example"})
    assert "access-control-allow-origin" not in response.headers
