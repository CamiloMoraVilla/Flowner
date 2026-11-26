"""Fix-A 2 a 7: NUL en la consulta, barra final, mensajes en español, `Origin`, cuota y registro."""

from fastapi.testclient import TestClient

from app.main import app
from tests.test_h7_prod_app import access_lines, build, client_of, dist, login  # noqa: F401

# --- 2. NUL en los parámetros de consulta ---


def test_nul_in_a_text_query_parameter_is_a_422_in_spanish(admin):
    response = admin.get("/audit?action=%00")
    assert response.status_code == 422
    assert "caracteres nulos" in response.json()["detail"]
    assert response.json()["errors"][0]["field"] == "action"


def test_nul_is_rejected_in_every_query_parameter_name_and_value(admin):
    assert admin.get("/audit?action=a%00b").status_code == 422
    assert admin.get("/audit?%00=1").status_code == 422
    assert admin.get("/tasks?status=%00").status_code == 422
    assert admin.get("/clients?x=%00").status_code == 422
    assert admin.get("/audit?action=login").status_code == 200


def test_nul_is_rejected_in_production_too(build, users):  # noqa: F811
    client = login(client_of(build()))
    assert client.get("/api/audit?action=%00").status_code == 422


# --- 3. Sin redirección de barra final ---


def test_trailing_slash_is_a_plain_404_and_never_reflects_the_host(users):
    client = TestClient(app, follow_redirects=False)
    response = client.get("/tasks/", headers={"Host": "evil.example"})
    assert response.status_code == 404
    assert "location" not in response.headers
    assert "evil.example" not in response.text


def test_trailing_slash_in_production_is_a_404(build, users):  # noqa: F811
    client = client_of(build())
    client.follow_redirects = False
    response = client.get("/api/tasks/", headers={"Host": "evil.example"})
    assert response.status_code == 404
    assert "location" not in response.headers


# --- 4. Mensajes en español ---


def test_framework_errors_are_in_spanish_in_development(users):
    client = TestClient(app)
    assert client.get("/no-existe").json() == {"detail": "No encontrado."}
    response = client.put("/health")
    assert response.status_code == 405
    assert response.json() == {"detail": "Método no permitido."}
    assert "GET" in response.headers["allow"]


def test_unreadable_json_body_is_in_spanish_in_development(users):
    deep = b"[" * 100_000 + b"]" * 100_000
    response = TestClient(app).post(
        "/auth/login", content=deep, headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {"detail": "No se pudo leer el cuerpo de la petición."}


def test_framework_errors_are_in_spanish_in_production(build, users):  # noqa: F811
    client = client_of(build())
    assert client.get("/api/no-existe").json() == {"detail": "No encontrado."}
    response = client.put("/api/health")
    assert response.status_code == 405
    assert response.json() == {"detail": "Método no permitido."}
    deep = b"[" * 100_000 + b"]" * 100_000
    response = client.post(
        "/api/auth/login", content=deep, headers={"content-type": "application/json"}
    )
    assert response.json() == {"detail": "No se pudo leer el cuerpo de la petición."}


# --- 5. Origin (CSRF, defensa en profundidad) ---


def _create_client(client, origin=None):
    headers = {} if origin is None else {"Origin": origin}
    return client.post("/api/clients", json={"name": f"Cliente {origin}"}, headers=headers)


def test_a_matching_origin_or_none_is_allowed_in_production(build, users):  # noqa: F811
    client = login(client_of(build()))
    assert _create_client(client).status_code == 201
    assert _create_client(client, "https://testserver").status_code == 201
    assert _create_client(client, "HTTPS://TestServer:443").status_code == 201


def test_a_foreign_or_null_origin_is_forbidden_in_production(build, users):  # noqa: F811
    client = login(client_of(build()))
    for origin in ("null", "https://evil.example", "http://testserver", "https://testserver.evil"):
        response = _create_client(client, origin)
        assert response.status_code == 403, origin
        assert response.json() == {"detail": "Origen no permitido."}
        assert "content-security-policy" in response.headers


def test_origin_is_compared_with_the_request_host(build, users):  # noqa: F811
    client = login(client_of(build()))
    ok = client.post(
        "/api/clients",
        json={"name": "Otro"},
        headers={"Host": "10.8.0.1:8443", "Origin": "https://10.8.0.1:8443"},
    )
    assert ok.status_code == 201
    bad = client.post(
        "/api/clients",
        json={"name": "Otro 2"},
        headers={"Host": "10.8.0.1:8443", "Origin": "https://testserver"},
    )
    assert bad.status_code == 403


def test_safe_methods_ignore_origin_and_unsafe_still_need_the_token(build, users):  # noqa: F811
    client = login(client_of(build()))
    assert client.get("/api/auth/me", headers={"Origin": "https://evil.example"}).status_code == 200
    del client.headers["X-CSRF-Token"]
    assert _create_client(client).status_code == 403  # sin Origin: sigue el token
    assert _create_client(client, "https://testserver").status_code == 403


# --- 6. /auth/logout no cuenta para la cuota ---


def test_logout_works_with_the_quota_exhausted(build, users, tmp_path):  # noqa: F811
    client = login(client_of(build(rate_limit_per_minute=2)))
    assert client.get("/api/auth/me").status_code == 200
    assert client.get("/api/auth/me").status_code == 200
    assert client.get("/api/auth/me").status_code == 429
    assert client.post("/api/auth/logout").status_code == 204
    assert any(" POST /api/auth/logout 204 " in line for line in access_lines(tmp_path))


def test_logout_does_not_consume_quota(build, users):  # noqa: F811
    client = login(client_of(build(rate_limit_per_minute=3)))
    assert client.get("/api/auth/me").status_code == 200
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    other = login(client_of(build(rate_limit_per_minute=3)))
    assert [other.get("/api/auth/me").status_code for _ in range(3)] == [200, 200, 200]


# --- 7. Registro de accesos ---


def test_access_log_has_the_client_ip_and_a_path_cannot_forge_fields(build, users, tmp_path):  # noqa: F811
    client = client_of(build())
    client.get("/api/health")
    client.get("/api/x%20200%200ms%20rid=00000000%20user=1%20ip=6.6.6.6")
    lines = access_lines(tmp_path)
    assert lines[0].endswith(" ip=testclient")
    forged = lines[1]
    assert forged.count(" ip=") == 1 and forged.count(" rid=") == 1 and forged.count(" user=") == 1
    assert "\x20" in forged
    assert forged.endswith(" ip=testclient")
