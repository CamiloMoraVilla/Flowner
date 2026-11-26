from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import LoginAttempt, User, UserSession
from tests.conftest import ADMIN_EMAIL, DEV_EMAIL, PASSWORD

BAD_LOGIN = "Correo o contraseña incorrectos."


def _login(client, email=ADMIN_EMAIL, password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


# --- Inicio de sesión --------------------------------------------------------------------------


def test_login_returns_user_and_csrf_token(anonymous, users):
    response = _login(anonymous)
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == ADMIN_EMAIL
    assert body["user"]["is_admin"] is True
    assert "password" not in str(body).lower()
    assert len(body["csrf_token"]) >= 32


def test_login_email_is_case_insensitive(anonymous, users):
    assert _login(anonymous, email="LIDER@Empresa.co").status_code == 200


def test_session_cookie_flags(anonymous, users):
    response = _login(anonymous)
    cookie = response.headers["set-cookie"].lower()
    assert "flowner_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "path=/" in cookie
    assert "max-age=43200" in cookie  # 12 horas


def test_cookie_is_secure_in_production(anonymous, users, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    assert "secure" in _login(anonymous).headers["set-cookie"].lower()


def test_wrong_password_and_unknown_email_give_the_same_answer(anonymous, users):
    wrong_password = _login(anonymous, password="clave-equivocada-123")
    unknown_email = _login(anonymous, email="nadie@empresa.co")
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json() == {"detail": BAD_LOGIN}


def test_inactive_user_cannot_log_in_and_gets_the_same_answer(anonymous, admin, users):
    admin.patch(f"/users/{users[DEV_EMAIL]}", json={"is_active": False})
    response = _login(anonymous, email=DEV_EMAIL)
    assert response.status_code == 401
    assert response.json() == {"detail": BAD_LOGIN}


def test_login_rejects_malformed_bodies_in_spanish(anonymous):
    response = anonymous.post("/auth/login", json={"email": "no-es-correo", "password": "x"})
    assert response.status_code == 422
    assert response.json()["detail"] == "Correo electrónico no válido."
    missing = anonymous.post("/auth/login", json={"email": "a@empresa.co"})
    assert missing.status_code == 422
    assert missing.json()["detail"] == "Contraseña: Este campo es obligatorio."
    extra = anonymous.post(
        "/auth/login", json={"email": "a@empresa.co", "password": "x", "is_admin": True}
    )
    assert extra.status_code == 422


def test_validation_errors_never_echo_the_password(anonymous):
    response = anonymous.post("/auth/login", json={"email": "a@empresa.co", "password": "x" * 500})
    assert response.status_code == 422
    assert "xxxxx" not in response.text


# --- Sesión: me, logout, vencimientos ----------------------------------------------------------


def test_me_returns_the_current_user(admin):
    response = admin.get("/auth/me")
    assert response.status_code == 200
    assert response.json()["user"]["email"] == ADMIN_EMAIL


def test_logout_closes_the_session(admin):
    assert admin.post("/auth/logout").status_code == 204
    assert admin.get("/auth/me").status_code == 401


def test_token_is_stored_only_as_a_hash(admin, engine):
    token = admin.cookies.get("flowner_session")
    with Session(engine) as db:
        rows = db.scalars(select(UserSession)).all()
    assert rows
    assert all(token not in (row.token_hash, row.csrf_token) for row in rows)
    assert all(len(row.token_hash) == 64 for row in rows)


def test_session_expires_after_two_hours_without_activity(admin, fake_clock):
    fake_clock.advance(hours=1, minutes=59)
    assert admin.get("/auth/me").status_code == 200  # la actividad renueva el plazo
    fake_clock.advance(hours=2, minutes=1)
    assert admin.get("/auth/me").status_code == 401


def test_activity_keeps_the_session_alive_until_the_absolute_limit(admin, fake_clock):
    for _ in range(8):  # 8 x 1 h 30 min = 12 h exactas, siempre con actividad
        fake_clock.advance(hours=1, minutes=30)
        assert admin.get("/auth/me").status_code == 200
    fake_clock.advance(hours=1, minutes=30)  # 13 h 30 min: ya venció el tope de 12 h
    assert admin.get("/auth/me").status_code == 401


def test_expired_session_is_deleted(admin, fake_clock, engine):
    fake_clock.advance(hours=3)
    admin.get("/auth/me")
    with Session(engine) as db:
        assert db.scalars(select(UserSession)).all() == []


def test_deactivating_a_user_kills_their_sessions(admin, dev, users):
    assert dev.get("/auth/me").status_code == 200
    admin.patch(f"/users/{users[DEV_EMAIL]}", json={"is_active": False})
    assert dev.get("/auth/me").status_code == 401


def test_forged_cookie_is_rejected(anonymous, users):
    anonymous.cookies.set("flowner_session", "token-inventado")
    assert anonymous.get("/auth/me").status_code == 401


# --- CSRF --------------------------------------------------------------------------------------


def test_post_without_csrf_token_is_rejected(new_client, users):
    client = new_client()
    _login(client)
    response = client.post("/clients", json={"name": "Cliente CSRF"})
    assert response.status_code == 403
    assert "token de seguridad" in response.json()["detail"]


def test_post_with_wrong_csrf_token_is_rejected(admin):
    response = admin.post(
        "/clients", json={"name": "Cliente CSRF"}, headers={"X-CSRF-Token": "falso"}
    )
    assert response.status_code == 403


def test_csrf_token_of_another_session_is_rejected(admin, login):
    other = login(DEV_EMAIL)
    response = admin.post(
        "/clients",
        json={"name": "Cliente CSRF"},
        headers={"X-CSRF-Token": other.headers["X-CSRF-Token"]},
    )
    assert response.status_code == 403


def test_get_does_not_need_the_csrf_token(new_client, users):
    client = new_client()
    _login(client)
    assert client.get("/auth/me").status_code == 200


def test_logout_needs_the_csrf_token(new_client, users):
    client = new_client()
    _login(client)
    assert client.post("/auth/logout").status_code == 403


# --- Límite de intentos ------------------------------------------------------------------------


def test_five_failures_block_the_email(anonymous, users, fake_clock):
    for _ in range(5):
        assert _login(anonymous, password="mala-contraseña-123").status_code == 401
    blocked = _login(anonymous)  # incluso con la contraseña correcta
    assert blocked.status_code == 429
    assert "Demasiados intentos" in blocked.json()["detail"]
    assert blocked.headers["retry-after"] == "900"


def test_block_ends_after_the_window(anonymous, users, fake_clock):
    for _ in range(5):
        _login(anonymous, password="mala-contraseña-123")
    assert _login(anonymous).status_code == 429
    fake_clock.advance(minutes=16)
    assert _login(anonymous).status_code == 200


def test_many_failures_from_one_address_block_every_email_from_it(anonymous, users, fake_clock):
    for i in range(20):
        _login(anonymous, email=f"nadie{i}@empresa.co")
    assert _login(anonymous).status_code == 429


def test_a_few_failures_from_a_shared_address_do_not_lock_out_the_team(
    anonymous, users, fake_clock
):
    """Si la VPN presenta a todos con la misma dirección, 5 errores de uno no bloquean a otros."""
    for i in range(5):
        _login(anonymous, email=f"nadie{i}@empresa.co")
    assert _login(anonymous, email=DEV_EMAIL).status_code == 200


def test_the_attempt_is_recorded_before_the_slow_password_check(
    anonymous, users, engine, monkeypatch
):
    """Así las peticiones simultáneas ya ven los intentos en curso y no pueden probar muchas
    contraseñas a la vez mientras Argon2 tarda en responder.
    """
    from app.services import accounts

    seen = []
    original = accounts.verify_password

    def spy(password_hash, password):
        with Session(engine) as other:
            seen.append(other.scalars(select(LoginAttempt)).all())
        return original(password_hash, password)

    monkeypatch.setattr(accounts, "verify_password", spy)
    assert _login(anonymous).status_code == 200
    assert len(seen[0]) == 1
    assert seen[0][0].succeeded is False  # en ese momento aún cuenta como fallido
    with Session(engine) as db:
        assert db.scalars(select(LoginAttempt)).one().succeeded is True


def test_wrong_current_password_does_not_lock_the_login(admin, anonymous, users):
    for _ in range(5):
        response = admin.post(
            "/auth/change-password",
            json={"current_password": "no-es-la-actual-123", "new_password": "una-clave-nueva-456"},
        )
        assert response.status_code == 400
    blocked = admin.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "una-clave-nueva-456"},
    )
    assert blocked.status_code == 429
    assert _login(anonymous).status_code == 200  # el inicio de sesión sigue libre


def test_expired_sessions_nobody_presents_are_purged_on_login(
    admin, anonymous, users, fake_clock, engine
):
    fake_clock.advance(hours=3)
    assert _login(anonymous, email=DEV_EMAIL).status_code == 200
    with Session(engine) as db:
        owners = {row.user_id for row in db.scalars(select(UserSession))}
    assert owners == {users[DEV_EMAIL]}


def test_four_failures_do_not_block(anonymous, users, fake_clock):
    for _ in range(4):
        _login(anonymous, password="mala-contraseña-123")
    assert _login(anonymous).status_code == 200


def test_old_attempts_are_purged(anonymous, users, fake_clock, engine):
    _login(anonymous, password="mala-contraseña-123")
    fake_clock.advance(days=2)
    _login(anonymous)
    with Session(engine) as db:
        attempts = db.scalars(select(LoginAttempt)).all()
    assert all(a.succeeded for a in attempts)


# --- Cambio de contraseña ----------------------------------------------------------------------


def test_change_password(admin, anonymous, users):
    response = admin.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "una-clave-nueva-456"},
    )
    assert response.status_code == 204
    assert _login(anonymous, password=PASSWORD).status_code == 401
    assert _login(anonymous, password="una-clave-nueva-456").status_code == 200


def test_change_password_keeps_this_session_and_closes_the_others(admin, login):
    other_session = login(ADMIN_EMAIL)
    admin.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "una-clave-nueva-456"},
    )
    assert admin.get("/auth/me").status_code == 200
    assert other_session.get("/auth/me").status_code == 401


def test_change_password_needs_the_current_one(admin):
    response = admin.post(
        "/auth/change-password",
        json={"current_password": "no-es-la-actual-123", "new_password": "una-clave-nueva-456"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "La contraseña actual no es correcta."


def test_new_password_must_meet_the_policy(admin):
    response = admin.post(
        "/auth/change-password", json={"current_password": PASSWORD, "new_password": "corta"}
    )
    assert response.status_code == 422
    assert "al menos 12 caracteres" in response.json()["detail"]


def test_weak_hash_is_upgraded_on_login(anonymous, users, engine):
    from argon2 import PasswordHasher

    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    with Session(engine) as db:
        user = db.scalar(select(User).where(User.email == ADMIN_EMAIL))
        user.password_hash = weak
        db.commit()
    assert _login(anonymous).status_code == 200
    with Session(engine) as db:
        upgraded = db.scalar(select(User).where(User.email == ADMIN_EMAIL)).password_hash
    assert upgraded != weak
    assert upgraded.startswith("$argon2id$")


def test_throttle_window_is_configurable(anonymous, users, fake_clock, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "login_max_attempts", 2)
    _login(anonymous, password="mala-contraseña-123")
    _login(anonymous, password="mala-contraseña-123")
    assert _login(anonymous).status_code == 429
    fake_clock.advance(minutes=settings.login_window_minutes, seconds=1)
    assert _login(anonymous).status_code == 200


def test_session_last_seen_is_refreshed_at_most_once_a_minute(admin, fake_clock, engine):
    with Session(engine) as db:
        first = db.scalars(select(UserSession)).one().last_seen_at
    fake_clock.advance(seconds=30)
    admin.get("/auth/me")
    with Session(engine) as db:
        assert db.scalars(select(UserSession)).one().last_seen_at == first
    fake_clock.advance(minutes=2)
    admin.get("/auth/me")
    with Session(engine) as db:
        assert db.scalars(select(UserSession)).one().last_seen_at == first + timedelta(
            seconds=30, minutes=2
        )
