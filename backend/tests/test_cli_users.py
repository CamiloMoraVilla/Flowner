"""Comandos de administración de usuarios (`create-user`, `reset-password`, `set-active`)."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.models import AuditLog, User

CLAVE = "una-clave-larga-segura-9"
CLAVE_NUEVA = "otra-clave-larga-segura-7"


@pytest.fixture
def empty_db(engine, monkeypatch):
    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    return engine


@pytest.fixture
def typed_password(monkeypatch):
    """Simula la contraseña escrita (dos veces) en la terminal."""
    box = {"value": CLAVE}
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": box["value"])
    return box


def _user(engine, email):
    with Session(engine) as db:
        return db.scalar(select(User).where(User.email == email))


def test_create_user_makes_a_developer_by_default(empty_db, typed_password, capsys):
    assert cli.main(["create-user", "--name", "Ana Pérez", "--email", "Ana@Empresa.co"]) == 0
    assert "Usuario creado" in capsys.readouterr().out
    user = _user(empty_db, "ana@empresa.co")
    assert user.is_developer and not user.is_admin and user.is_active


def test_create_user_can_be_an_admin_without_being_developer(empty_db, typed_password):
    code = cli.main(
        ["create-user", "--name", "Jefe", "--email", "jefe@empresa.co", "--admin", "--no-developer"]
    )
    assert code == 0
    user = _user(empty_db, "jefe@empresa.co")
    assert user.is_admin and not user.is_developer


def test_create_user_rejects_a_duplicate_and_a_weak_password(empty_db, typed_password, capsys):
    assert cli.main(["create-user", "--name", "Ana", "--email", "ana@empresa.co"]) == 0
    capsys.readouterr()
    assert cli.main(["create-user", "--name", "Ana 2", "--email", "ana@empresa.co"]) == 1
    assert "Ya existe" in capsys.readouterr().err
    typed_password["value"] = "corta"
    assert cli.main(["create-user", "--name", "Luis", "--email", "luis@empresa.co"]) == 1
    assert capsys.readouterr().err
    assert _user(empty_db, "luis@empresa.co") is None


def test_reset_password_changes_the_hash_and_is_audited_without_the_password(
    empty_db, typed_password, capsys
):
    assert cli.main(["create-user", "--name", "Ana", "--email", "ana@empresa.co"]) == 0
    before = _user(empty_db, "ana@empresa.co").password_hash
    typed_password["value"] = CLAVE_NUEVA
    assert cli.main(["reset-password", "--email", "ana@empresa.co"]) == 0
    assert _user(empty_db, "ana@empresa.co").password_hash != before
    with Session(empty_db) as db:
        rows = list(db.scalars(select(AuditLog).where(AuditLog.action == "user.updated")))
    assert rows and CLAVE_NUEVA not in str(rows[-1].detail)
    assert cli.main(["reset-password", "--email", "nadie@empresa.co"]) == 1
    assert "No existe" in capsys.readouterr().err


def test_set_active_deactivates_and_reactivates(empty_db, typed_password, capsys):
    assert cli.main(["create-user", "--name", "Ana", "--email", "ana@empresa.co"]) == 0
    assert cli.main(["create-user", "--name", "Jefe", "--email", "jefe@empresa.co", "--admin"]) == 0
    assert cli.main(["set-active", "--email", "ana@empresa.co", "--inactive"]) == 0
    assert not _user(empty_db, "ana@empresa.co").is_active
    assert cli.main(["set-active", "--email", "ana@empresa.co", "--active"]) == 0
    assert _user(empty_db, "ana@empresa.co").is_active
    capsys.readouterr()
    # No se puede dejar el sistema sin un administrador activo.
    assert cli.main(["set-active", "--email", "jefe@empresa.co", "--inactive"]) == 1
    assert "al menos un administrador" in capsys.readouterr().err


def test_passwords_that_do_not_match_create_nothing(empty_db, monkeypatch, capsys):
    answers = iter([CLAVE, "distinta-clave-larga-1"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": next(answers))
    assert cli.main(["create-user", "--name", "Ana", "--email", "ana@empresa.co"]) == 1
    assert "no coinciden" in capsys.readouterr().err
    assert _user(empty_db, "ana@empresa.co") is None
