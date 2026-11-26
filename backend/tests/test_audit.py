import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.models import AuditLog, User
from app.services import audit
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL, PASSWORD


def _login(client, email, password):
    return client.post("/auth/login", json={"email": email, "password": password})


def _actions(admin):
    return [row["action"] for row in admin.get("/audit?limit=200").json()]


def test_login_logout_and_failures_are_recorded(admin, anonymous):
    _login(anonymous, ADMIN_EMAIL, "clave-equivocada-123")
    _login(anonymous, "nadie@empresa.co", "clave-equivocada-123")
    admin.post("/auth/logout")
    # `admin` ya cerró sesión; otro cliente administrador lee el registro.
    reader = anonymous
    assert _login(reader, ADMIN_EMAIL, PASSWORD).status_code == 200
    reader.headers["X-CSRF-Token"] = reader.get("/auth/me").json()["csrf_token"]
    actions = _actions(reader)
    assert actions.count("auth.login_failed") == 2
    assert "auth.logout" in actions
    assert actions.count("auth.login") >= 2


def test_failed_login_of_a_known_user_links_the_user(admin, anonymous, users):
    _login(anonymous, DEV_EMAIL, "clave-equivocada-123")
    rows = admin.get("/audit?action=auth.login_failed").json()
    assert rows[0]["user_id"] == users[DEV_EMAIL]
    unknown = _login(anonymous, "nadie@empresa.co", "clave-equivocada-123")
    assert unknown.status_code == 401
    rows = admin.get("/audit?action=auth.login_failed").json()
    assert rows[0]["user_id"] is None


def test_user_and_client_changes_are_recorded(admin, users):
    admin.post("/users", json={"name": "Dev 3", "email": "dev3@empresa.co", "password": PASSWORD})
    admin.patch(f"/users/{users[DEV_EMAIL]}", json={"name": "Dev Uno"})
    client_id = admin.post("/clients", json={"name": "Cliente 1"}).json()["id"]
    admin.patch(f"/clients/{client_id}", json={"is_active": False})
    actions = _actions(admin)
    for expected in ("user.created", "user.updated", "client.created", "client.updated"):
        assert expected in actions

    updated = admin.get("/audit?action=user.updated").json()[0]
    assert updated["user_id"] == users[ADMIN_EMAIL]
    assert updated["entity_type"] == "user"
    assert updated["entity_id"] == users[DEV_EMAIL]
    assert updated["detail"]["changes"] == {"name": ["Desarrollador 1", "Dev Uno"]}


def test_password_change_is_recorded_without_the_password(admin, users):
    new_password = "una-clave-nueva-456"
    admin.post(
        "/auth/change-password", json={"current_password": PASSWORD, "new_password": new_password}
    )
    admin.patch(f"/users/{users[DEV_EMAIL]}", json={"password": "clave-restablecida-789"})
    everything = json.dumps(admin.get("/audit?limit=200").json())
    assert "auth.password_changed" in everything
    assert new_password not in everything
    assert "clave-restablecida-789" not in everything
    assert PASSWORD not in everything
    updated = admin.get("/audit?action=user.updated").json()[0]
    assert updated["detail"]["fields"] == ["password"]


def test_audit_never_contains_tokens_or_hashes(admin, users):
    token = admin.cookies.get("flowner_session")
    csrf = admin.headers["X-CSRF-Token"]
    everything = json.dumps(admin.get("/audit?limit=200").json())
    assert token not in everything
    assert csrf not in everything
    assert "argon2" not in everything


def test_audit_is_listed_newest_first_with_paging_and_filters(admin, users):
    for i in range(3):
        admin.post("/clients", json={"name": f"Cliente {i}"})
    rows = admin.get("/audit?action=client.created").json()
    assert [r["detail"]["name"] for r in rows] == ["Cliente 2", "Cliente 1", "Cliente 0"]
    page = admin.get("/audit?action=client.created&limit=1&offset=1").json()
    assert [r["detail"]["name"] for r in page] == ["Cliente 1"]
    mine = admin.get(f"/audit?user_id={users[ADMIN_EMAIL]}&action=client.created").json()
    assert len(mine) == 3


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=201",
        "offset=-1",
        "user_id=0",
        "offset=99999999999999999999",  # desbordaría el entero de la base: debe ser 422, no 500
        "user_id=99999999999999999999",
    ],
)
def test_audit_query_limits(admin, query):
    assert admin.get(f"/audit?{query}").status_code == 422


@pytest.mark.parametrize("path", ["/users/99999999999999999999", "/clients/99999999999999999999"])
def test_huge_ids_in_the_url_are_422_not_500(admin, path):
    assert admin.patch(path, json={"name": "X"}).status_code == 422


def test_audit_has_no_write_endpoints(admin):
    assert admin.post("/audit", json={}).status_code == 405
    assert admin.patch("/audit/1", json={}).status_code in (404, 405)
    assert admin.delete("/audit/1").status_code in (404, 405)


def test_audit_record_rejects_secret_looking_keys(session: Session):
    for key in (
        "password",
        "new_password",
        "token",
        "csrf_token",
        "password_hash",
        "client_secret",
    ):
        with pytest.raises(ValueError, match="no puede incluir"):
            audit.record(session, "x", detail={key: "valor"})
    with pytest.raises(ValueError, match="no puede incluir"):
        audit.record(session, "x", detail={"nested": {"deep": [{"Token": "x"}]}})
    audit.record(session, "x", detail={"fields": ["password"]})  # la lista de campos sí vale


# --- Comando de terminal -----------------------------------------------------------------------


@pytest.fixture
def cli_db(engine, monkeypatch):
    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    return engine


def _passwords(monkeypatch, *values):
    answers = iter(values)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: next(answers))


def test_cli_creates_the_leader_with_both_roles(cli_db, monkeypatch, capsys):
    _passwords(monkeypatch, PASSWORD, PASSWORD)
    code = cli.main(["create-admin", "--name", "Camilo", "--email", "Camilo@Empresa.co"])
    assert code == 0
    assert "Administrador creado" in capsys.readouterr().out
    with Session(cli_db) as db:
        user = db.scalar(select(User).where(User.email == "camilo@empresa.co"))
        assert user.is_admin and user.is_developer and user.is_active
        assert user.password_hash.startswith("$argon2id$")
        row = db.scalars(select(AuditLog).where(AuditLog.action == "user.created")).one()
        assert row.detail["via"] == "cli"
        assert row.user_id is None


def test_cli_rejects_mismatched_passwords(cli_db, monkeypatch, capsys):
    _passwords(monkeypatch, PASSWORD, "otra-distinta-12345")
    assert cli.main(["create-admin", "--name", "Camilo", "--email", "c@empresa.co"]) == 1
    assert "no coinciden" in capsys.readouterr().err
    with Session(cli_db) as db:
        assert db.scalars(select(User)).all() == []


def test_cli_rejects_a_weak_password(cli_db, monkeypatch, capsys):
    _passwords(monkeypatch, "corta", "corta")
    assert cli.main(["create-admin", "--name", "Camilo", "--email", "c@empresa.co"]) == 1
    assert "al menos 12 caracteres" in capsys.readouterr().err


def test_cli_validates_email_and_name_like_the_api(cli_db, monkeypatch, capsys):
    _passwords(monkeypatch, PASSWORD, PASSWORD)
    assert cli.main(["create-admin", "--name", "Camilo", "--email", "no-es-un-correo"]) == 1
    assert "Correo electrónico no válido" in capsys.readouterr().err
    _passwords(monkeypatch, PASSWORD, PASSWORD)
    assert cli.main(["create-admin", "--name", "N" * 121, "--email", "c@empresa.co"]) == 1
    assert "Nombre" in capsys.readouterr().err
    with Session(cli_db) as db:
        assert db.scalars(select(User)).all() == []


def test_cli_rejects_a_duplicate_email(cli_db, monkeypatch, capsys):
    _passwords(monkeypatch, PASSWORD, PASSWORD, PASSWORD, PASSWORD)
    assert cli.main(["create-admin", "--name", "A", "--email", "c@empresa.co"]) == 0
    assert cli.main(["create-admin", "--name", "B", "--email", "C@empresa.co"]) == 1
    assert "Ya existe un usuario" in capsys.readouterr().err
