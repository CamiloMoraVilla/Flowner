"""Flujo completo de la API conectada con `flowner_app` (sin ser dueño de nada).

Comprueba que el menor privilegio que fija `roles.sql` alcanza para que la app funcione: iniciar
sesión, crear cliente y tarea, pausar, retomar, pasar a pruebas, registrar el resultado y ver la
auditoría; y que, aun con el motor de la app, la auditoría sigue siendo de solo inserción.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db import get_db, make_engine
from app.main import app
from app.models import User
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL, PASSWORD


@pytest.fixture
def api_as_app_role(fresh_role_db, password_hash) -> Iterator[tuple]:
    owner_engine = make_engine(fresh_role_db.owner_url)
    with Session(owner_engine, expire_on_commit=False) as db:  # datos iniciales: los pone el dueño
        for name, email, is_admin in (("Líder", ADMIN_EMAIL, True), ("Dev", DEV_EMAIL, False)):
            db.add(
                User(
                    name=name,
                    email=email,
                    password_hash=password_hash,
                    is_admin=is_admin,
                    is_developer=True,
                )
            )
        db.commit()
    app_engine = make_engine(fresh_role_db.app_url)

    def override() -> Iterator[Session]:
        with Session(app_engine, expire_on_commit=False) as db:
            yield db

    app.dependency_overrides[get_db] = override
    clients: list[TestClient] = []

    def login(email: str) -> TestClient:
        client = TestClient(app)
        clients.append(client)
        response = client.post("/auth/login", json={"email": email, "password": PASSWORD})
        assert response.status_code == 200, response.text
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        return client

    try:
        yield login, app_engine
    finally:
        for client in clients:
            client.close()
        app.dependency_overrides.clear()
        app_engine.dispose()
        owner_engine.dispose()


def test_the_whole_task_lifecycle_works_with_the_app_role(api_as_app_role, fake_clock):
    login, app_engine = api_as_app_role
    admin = login(ADMIN_EMAIL)
    client_id = admin.post("/clients", json={"name": "Cliente"}).json()["id"]
    task = admin.post(
        "/tasks",
        json={
            "title": "Bot",
            "client_id": client_id,
            "assignee_id": 2,
            "type": "bot",
            "category": 2,
            "start_date": "2026-11-17",
        },
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["id"]

    fake_clock.advance(days=1)  # martes 17: la tarea ya está en desarrollo
    dev = login(DEV_EMAIL)
    assert dev.post(f"/tasks/{task_id}/pause", json={}).status_code == 200
    fake_clock.advance(days=1)
    dev = login(DEV_EMAIL)
    assert dev.post(f"/tasks/{task_id}/resume", json={}).status_code == 200
    sent = dev.post(f"/tasks/{task_id}/send-to-testing", json={})
    assert sent.status_code == 200, sent.text
    assert [i["task"]["id"] for i in dev.get("/testing").json()] == [task_id]
    fake_clock.advance(days=1)
    dev = login(DEV_EMAIL)
    result = dev.post(f"/tasks/{task_id}/test-result", json={"result": "passed"})
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "closed"

    audit = login(ADMIN_EMAIL).get("/audit")  # la sesión anterior ya venció (3 días)
    assert audit.status_code == 200
    assert len(audit.json()) >= 5

    # La sesión se borra al cerrar sesión (DELETE en user_sessions) con el rol de la app.
    assert dev.post("/auth/logout").status_code == 204
    # Con ese mismo motor, la auditoría no se puede tocar.
    with pytest.raises(DBAPIError, match="permission denied|permiso denegado"):
        with app_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_log"))


def test_the_fourth_active_task_is_rejected_with_the_app_role(api_as_app_role):
    login, _ = api_as_app_role
    admin = login(ADMIN_EMAIL)
    client_id = admin.post("/clients", json={"name": "Cliente"}).json()["id"]
    body = {
        "title": "Bot",
        "client_id": client_id,
        "assignee_id": 2,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    assert [admin.post("/tasks", json=body).status_code for _ in range(4)] == [201, 201, 201, 409]
