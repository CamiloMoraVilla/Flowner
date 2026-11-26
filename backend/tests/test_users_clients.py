from tests.conftest import ADMIN_EMAIL, DEV_EMAIL, PASSWORD

NEW_USER = {
    "name": "Desarrollador 3",
    "email": "dev3@empresa.co",
    "password": "otra-clave-larga-123",
}


def _login(client, email, password):
    return client.post("/auth/login", json={"email": email, "password": password})


# --- Usuarios ----------------------------------------------------------------------------------


def test_list_users_never_exposes_hashes(admin, users):
    response = admin.get("/users")
    assert response.status_code == 200
    body = response.json()
    assert {u["email"] for u in body} == set(users)
    assert "password" not in response.text.lower()
    assert "argon2" not in response.text


def test_create_user_and_log_in_with_it(admin, anonymous):
    response = admin.post("/users", json=NEW_USER)
    assert response.status_code == 201
    created = response.json()
    assert created["is_admin"] is False
    assert created["is_developer"] is True
    assert created["is_active"] is True
    assert _login(anonymous, NEW_USER["email"], NEW_USER["password"]).status_code == 200


def test_create_user_normalizes_the_email(admin):
    response = admin.post("/users", json={**NEW_USER, "email": "  Dev3@Empresa.CO "})
    assert response.status_code == 201
    assert response.json()["email"] == "dev3@empresa.co"


def test_duplicate_email_is_a_conflict_whatever_the_case(admin):
    admin.post("/users", json=NEW_USER)
    response = admin.post("/users", json={**NEW_USER, "email": "DEV3@empresa.co"})
    assert response.status_code == 409
    assert response.json()["detail"] == "Ya existe un usuario con ese correo."


def test_create_user_validations_are_in_spanish(admin):
    weak = admin.post("/users", json={**NEW_USER, "password": "corta"})
    assert weak.status_code == 422
    assert weak.json()["detail"] == "Contraseña: La contraseña debe tener al menos 12 caracteres"
    no_role = admin.post("/users", json={**NEW_USER, "is_admin": False, "is_developer": False})
    assert no_role.status_code == 422
    assert no_role.json()["detail"] == "El usuario debe tener al menos un rol."
    bad_email = admin.post("/users", json={**NEW_USER, "email": "no-es-un-correo"})
    assert bad_email.status_code == 422
    no_name = admin.post("/users", json={**NEW_USER, "name": "   "})
    assert no_name.status_code == 422


def test_create_user_rejects_unknown_fields(admin):
    response = admin.post("/users", json={**NEW_USER, "password_hash": "x", "id": 99})
    assert response.status_code == 422


def test_update_user_name_and_roles(admin, users):
    response = admin.patch(f"/users/{users[DEV_EMAIL]}", json={"name": "Dev Uno", "is_admin": True})
    assert response.status_code == 200
    assert response.json()["name"] == "Dev Uno"
    assert response.json()["is_admin"] is True


def test_update_unknown_user_is_404(admin):
    response = admin.patch("/users/9999", json={"name": "Nadie"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Usuario no encontrado."}


def test_update_email_to_an_existing_one_is_a_conflict(admin, users):
    response = admin.patch(f"/users/{users[DEV_EMAIL]}", json={"email": ADMIN_EMAIL})
    assert response.status_code == 409


def test_password_reset_by_admin_closes_sessions_and_new_password_works(
    admin, dev, anonymous, users
):
    response = admin.patch(
        f"/users/{users[DEV_EMAIL]}", json={"password": "clave-restablecida-789"}
    )
    assert response.status_code == 200
    assert "password" not in response.text.lower()
    assert dev.get("/auth/me").status_code == 401
    assert _login(anonymous, DEV_EMAIL, PASSWORD).status_code == 401
    assert _login(anonymous, DEV_EMAIL, "clave-restablecida-789").status_code == 200


def test_cannot_deactivate_the_last_admin(admin, users):
    response = admin.patch(f"/users/{users[ADMIN_EMAIL]}", json={"is_active": False})
    assert response.status_code == 409
    assert response.json()["detail"] == "Debe quedar al menos un administrador activo."


def test_cannot_remove_the_admin_role_from_the_last_admin(admin, users):
    response = admin.patch(
        f"/users/{users[ADMIN_EMAIL]}", json={"is_admin": False, "is_developer": True}
    )
    assert response.status_code == 409


def test_second_admin_allows_demoting_the_first(admin, users):
    admin.patch(f"/users/{users[DEV_EMAIL]}", json={"is_admin": True})
    response = admin.patch(f"/users/{users[ADMIN_EMAIL]}", json={"is_admin": False})
    assert response.status_code == 200


def test_user_must_keep_at_least_one_role(admin, users):
    response = admin.patch(f"/users/{users[DEV_EMAIL]}", json={"is_developer": False})
    assert response.status_code == 422


def test_users_are_never_deleted_only_deactivated(admin, users):
    assert admin.delete(f"/users/{users[DEV_EMAIL]}").status_code == 405


# --- Clientes ----------------------------------------------------------------------------------


def test_create_and_list_clients(admin):
    created = admin.post("/clients", json={"name": "  Cliente 1  "})
    assert created.status_code == 201
    assert created.json()["name"] == "Cliente 1"
    assert created.json()["is_active"] is True
    admin.post("/clients", json={"name": "Alfa"})
    listed = admin.get("/clients").json()
    assert [c["name"] for c in listed] == ["Alfa", "Cliente 1"]


def test_developer_can_list_clients(admin, dev):
    admin.post("/clients", json={"name": "Alfa"})
    admin.post("/clients", json={"name": "Beta"})
    response = dev.get("/clients")
    assert response.status_code == 200
    assert [c["name"] for c in response.json()] == ["Alfa", "Beta"]


def test_duplicate_client_name_is_a_conflict_whatever_the_case(admin):
    admin.post("/clients", json={"name": "Cliente 1"})
    response = admin.post("/clients", json={"name": "CLIENTE 1"})
    assert response.status_code == 409
    assert response.json()["detail"] == "Ya existe un cliente con ese nombre."


def test_client_name_cannot_be_empty(admin):
    response = admin.post("/clients", json={"name": "  "})
    assert response.status_code == 422
    assert response.json()["detail"] == "Nombre: Es demasiado corto."


def test_update_client(admin):
    client_id = admin.post("/clients", json={"name": "Cliente 1"}).json()["id"]
    response = admin.patch(
        f"/clients/{client_id}", json={"name": "Cliente Uno", "is_active": False}
    )
    assert response.status_code == 200
    assert response.json() == {"id": client_id, "name": "Cliente Uno", "is_active": False}


def test_update_client_to_an_existing_name_is_a_conflict(admin):
    admin.post("/clients", json={"name": "Cliente 1"})
    other = admin.post("/clients", json={"name": "Cliente 2"}).json()["id"]
    assert admin.patch(f"/clients/{other}", json={"name": "cliente 1"}).status_code == 409


def test_update_unknown_client_is_404(admin):
    assert admin.patch("/clients/9999", json={"name": "Nadie"}).status_code == 404
