"""Fix-A (decisión 1): bloqueo de inicio de sesión por pareja (correo, IP), IP y techo."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings, settings
from app.errors import ServiceError
from app.main import app
from app.models import AuditLog
from app.services import accounts
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL, PASSWORD

BAD = "mala-contraseña-123"


def attempt(db, email, ip, password=BAD):
    """Un intento de entrada; devuelve el código HTTP que daría la API."""
    try:
        accounts.login(db, email, password, ip)
    except ServiceError as error:
        return error.status_code
    return 200


def blocked_rows(db):
    return list(db.scalars(select(AuditLog).where(AuditLog.action == "auth.login_blocked")))


def test_the_ceiling_is_configurable_and_defaults_to_thirty():
    assert Settings(_env_file=None).login_max_attempts_per_email == 30
    assert (
        Settings(_env_file=None, login_max_attempts_per_email=7).login_max_attempts_per_email == 7
    )


def test_the_attacker_is_blocked_but_the_victim_from_another_address_still_gets_in(session, users):
    for _ in range(5):
        assert attempt(session, ADMIN_EMAIL, "10.8.0.50") == 401
    # El atacante ya no puede probar más (ni siquiera con la contraseña correcta)...
    assert attempt(session, ADMIN_EMAIL, "10.8.0.50", PASSWORD) == 429
    # ...pero el dueño del correo entra desde su propia dirección.
    assert attempt(session, ADMIN_EMAIL, "10.8.0.7", PASSWORD) == 200


def test_the_blocked_address_can_still_use_other_emails_below_the_ip_limit(session, users):
    for _ in range(5):
        attempt(session, ADMIN_EMAIL, "10.8.0.50")
    assert attempt(session, DEV_EMAIL, "10.8.0.50", PASSWORD) == 200


def test_the_ip_limit_still_blocks_every_email_from_that_address(session, users):
    for i in range(20):
        attempt(session, f"nadie{i}@empresa.co", "10.8.0.50")
    assert attempt(session, ADMIN_EMAIL, "10.8.0.50", PASSWORD) == 429
    assert attempt(session, ADMIN_EMAIL, "10.8.0.51", PASSWORD) == 200


def test_the_per_email_ceiling_blocks_everyone_once_exceeded(session, users):
    # 29 fallos repartidos entre 6 direcciones (ninguna llega a 5 por pareja): aún se entra.
    for n in range(29):
        assert attempt(session, ADMIN_EMAIL, f"10.9.0.{n // 5 + 1}") == 401
    assert attempt(session, ADMIN_EMAIL, "10.8.0.7", PASSWORD) == 200
    # Con el fallo 30 se supera el techo y ya nadie entra con ese correo, ni con la clave buena.
    for _ in range(2):
        attempt(session, ADMIN_EMAIL, "10.9.0.99")
    assert attempt(session, ADMIN_EMAIL, "10.8.0.8", PASSWORD) == 429
    assert attempt(session, DEV_EMAIL, "10.8.0.8", PASSWORD) == 200  # otros correos no se ven


def test_a_successful_login_is_not_a_failure_for_the_ceiling(session, users):
    for n in range(40):
        assert attempt(session, ADMIN_EMAIL, f"10.7.0.{n}", PASSWORD) == 200


def test_the_ceiling_ends_after_the_window(session, users, fake_clock):
    for n in range(30):
        attempt(session, ADMIN_EMAIL, f"10.9.1.{n}")
    assert attempt(session, ADMIN_EMAIL, "10.8.0.8", PASSWORD) == 429
    fake_clock.advance(minutes=settings.login_window_minutes, seconds=1)
    assert attempt(session, ADMIN_EMAIL, "10.8.0.8", PASSWORD) == 200


def test_the_first_block_of_each_pair_is_audited_once_without_secrets(session, users):
    for _ in range(5):
        attempt(session, ADMIN_EMAIL, "10.8.0.50")
    assert blocked_rows(session) == []
    for _ in range(4):
        assert attempt(session, ADMIN_EMAIL, "10.8.0.50", PASSWORD) == 429
    [row] = blocked_rows(session)
    assert row.ip == "10.8.0.50"
    assert row.detail == {"email": ADMIN_EMAIL, "scope": "pair"}
    assert PASSWORD not in str(row.detail) and BAD not in str(row.detail)
    # Otra pareja (mismo correo, otra dirección) que se bloquea tiene su propia fila.
    for _ in range(5):
        attempt(session, ADMIN_EMAIL, "10.8.0.51")
    attempt(session, ADMIN_EMAIL, "10.8.0.51")
    assert sorted(r.ip for r in blocked_rows(session)) == ["10.8.0.50", "10.8.0.51"]


def test_a_new_window_audits_the_block_again(session, users, fake_clock):
    for _ in range(6):
        attempt(session, ADMIN_EMAIL, "10.8.0.50")
    fake_clock.advance(minutes=settings.login_window_minutes, seconds=1)
    for _ in range(6):
        attempt(session, ADMIN_EMAIL, "10.8.0.50")
    assert len(blocked_rows(session)) == 2


def test_the_audit_log_endpoint_shows_the_block(admin, new_client, users):
    attacker = TestClient(app, client=("10.8.0.50", 5000))
    for _ in range(6):
        attacker.post("/auth/login", json={"email": DEV_EMAIL, "password": BAD})
    rows = admin.get("/audit?action=auth.login_blocked").json()
    assert [r["detail"]["scope"] for r in rows] == ["pair"]
    attacker.close()


def test_the_api_lets_the_victim_in_while_the_attacker_is_blocked(new_client, users):
    attacker = TestClient(app, client=("10.8.0.50", 5000))
    for _ in range(5):
        assert (
            attacker.post("/auth/login", json={"email": DEV_EMAIL, "password": BAD}).status_code
            == 401
        )
    blocked = attacker.post("/auth/login", json={"email": DEV_EMAIL, "password": PASSWORD})
    assert blocked.status_code == 429 and blocked.headers["retry-after"] == "900"
    victim = TestClient(app, client=("10.8.0.7", 5000))
    assert (
        victim.post("/auth/login", json={"email": DEV_EMAIL, "password": PASSWORD}).status_code
        == 200
    )
    attacker.close()
    victim.close()


def test_missing_client_address_still_throttles_by_email(session, users):
    for _ in range(5):
        assert attempt(session, ADMIN_EMAIL, None) == 401
    assert attempt(session, ADMIN_EMAIL, None, PASSWORD) == 429


@pytest.mark.parametrize("which", ["pair", "email"])
def test_scope_names_are_stable(session, users, which):
    from app.services import login_throttle

    if which == "pair":
        for _ in range(5):
            attempt(session, ADMIN_EMAIL, "10.8.0.50")
        assert login_throttle.block_reason(session, ADMIN_EMAIL, "10.8.0.50") == "pair"
    else:
        for n in range(30):
            attempt(session, ADMIN_EMAIL, f"10.6.0.{n}")
        assert login_throttle.block_reason(session, ADMIN_EMAIL, "10.8.0.1") == "email"
