"""Fix-A 13: contraseñas débiles y textos con caracteres invisibles."""

# ruff: noqa: F811  (el fixture `cid` importado se pide como argumento)

import pytest

from app.schemas.common import has_invisible_chars, has_visible_char
from app.schemas.password_policy import COMMON_PASSWORDS, validate_password_strength
from tests.conftest import DEV_EMAIL, PASSWORD
from tests.test_h5_hardening import cid, send  # noqa: F401

# --- Contraseñas ---


def rejected(password: str, email: str | None = None) -> str:
    with pytest.raises(ValueError) as error:  # noqa: PT011
        validate_password_strength(password, email)
    return str(error.value)


def test_the_common_password_list_has_at_least_a_hundred_lowercase_entries():
    assert len(COMMON_PASSWORDS) >= 100
    assert all(p == p.lower() for p in COMMON_PASSWORDS)
    assert sum(len(p) >= 12 for p in COMMON_PASSWORDS) >= 100  # las que la longitud no frena ya


@pytest.mark.parametrize(
    "password", ["password1234", "PASSWORD1234", "Password1234", "CONTRASEÑA123", "Contraseña1234"]
)
def test_common_passwords_are_rejected_ignoring_case(password):
    assert "demasiado común" in rejected(password)


@pytest.mark.parametrize(
    "password",
    [
        "aaaaaaaaaaaa",
        "AAAAAAAAAAAAAAAA",
        "111111111111",
        "123456789012",
        "987654321098",
        "abcdefghijklmn",
        "qwertyuiop",
        "poiuytrewq",
        "zxcvbnm",
        "abababababab",
        "123123123123",
        "abcdabcdabcdabcd",
    ],
)
def test_trivial_patterns_are_rejected(password):
    assert "predecible" in rejected(password) or "común" in rejected(password)


def test_a_password_that_contains_the_email_is_rejected():
    assert "correo" in rejected("lider@empresa.co", "lider@empresa.co")
    assert "correo" in rejected("Mi-clave-lider-2026", "lider@empresa.co")
    assert "correo" in rejected("xx.PEDRO.perez.xx", "pedro.perez@empresa.co")
    # Un correo corto (menos de 4 letras antes de la @) no se busca dentro de la contraseña.
    validate_password_strength("una-clave-con-ana-dentro", "ana@empresa.co")


@pytest.mark.parametrize(
    "password", ["clave-de-prueba-123", "demo-flowner-2026", "Tr3s-Tigres-Triste$", "x" * 11 + "y1"]
)
def test_reasonable_passwords_pass(password):
    validate_password_strength(password, "lider@empresa.co")


def test_the_api_rejects_weak_passwords_in_spanish(admin, users):
    base = {"name": "Nuevo", "email": "nuevo@empresa.co", "is_developer": True}
    for weak in ("password1234", "Password1234", "aaaaaaaaaaaa", "123456789012"):
        response = admin.post("/users", json={**base, "password": weak})
        assert response.status_code == 422, weak
        assert "contraseña" in response.json()["detail"].lower()
        assert weak not in response.text  # nunca se devuelve lo tecleado
    response = admin.post("/users", json={**base, "password": "nuevo@empresa.co"})
    assert response.status_code == 422
    assert "correo" in response.json()["detail"]
    good = admin.post("/users", json={**base, "password": "una-clave-larga-456"})
    assert good.status_code == 201, good.text


def test_user_update_checks_the_password_against_the_new_email(admin, users):
    user_id = users[DEV_EMAIL]
    bad = admin.patch(
        f"/users/{user_id}",
        json={"email": "otra.persona@empresa.co", "password": "otrapersona-2026"},
    )
    assert bad.status_code == 422 and "correo" in bad.json()["detail"]
    assert admin.patch(f"/users/{user_id}", json={"password": "password1234"}).status_code == 422
    assert (
        admin.patch(f"/users/{user_id}", json={"password": "una-clave-nueva-789"}).status_code
        == 200
    )


def test_change_password_rejects_weak_and_email_containing_passwords(admin):
    for weak in ("password1234", "aaaaaaaaaaaa", "mi-clave-lider-2026"):
        response = admin.post(
            "/auth/change-password", json={"current_password": PASSWORD, "new_password": weak}
        )
        assert response.status_code == 422, weak
        assert weak not in response.text
    ok = admin.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "una-clave-nueva-456"},
    )
    assert ok.status_code == 204


# --- Textos ---

BAD_SPECIAL = {
    "zero-width-joiner-emoji": "A‍B",
    "line-separator": "A B",
    "paragraph-separator": "A B",
    "hangul-filler": "AᅟB",
    "hangul-jungseong-filler": "AᅠB",
    "hangul-filler-3164": "AㅤB",
    "halfwidth-hangul-filler": "AﾠB",
    "braille-blank": "A⠀B",
    "soft-hyphen": "A­B",
    "noncharacter": "A￿B",
    "tag-letter": "A\U000e0041B",
    "tag-cancel": "A\U000e007fB",
    "format-word-joiner": "A⁠B",
    "arabic-letter-mark": "A؜B",
    "interlinear": "A￹B",
}
INVISIBLE_ONLY = {
    "only-hangul-fillers": "ㅤㅤᅟ",
    "only-braille-blank": "⠀⠀",
    "only-halfwidth-filler": "ﾠ",
    "only-tags": "\U000e0041\U000e0042",
    "only-noncharacter": "￿",
    "fillers-and-spaces": " ㅤ ⠀ ",
}
ENDPOINTS = ["post-client", "patch-client", "post-user", "patch-user", "post-task", "patch-task"]


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("bad", [*BAD_SPECIAL.values(), *INVISIBLE_ONLY.values()])
def test_names_and_titles_with_formatting_or_filler_characters_are_422(
    admin, cid, users, endpoint, bad
):
    response = send(admin, endpoint, bad, cid, users)
    assert response.status_code == 422, (endpoint, ascii(bad), response.text)
    assert isinstance(response.json()["detail"], str) and response.json()["detail"]


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_visible_text_with_accents_and_emoji_still_passes(admin, cid, users, endpoint):
    response = send(admin, endpoint, "Cañón ✅ 🚀 Ñandú", cid, users)
    assert response.status_code in (200, 201), response.text


@pytest.mark.parametrize("bad", [*BAD_SPECIAL.values()])
def test_descriptions_reject_formatting_and_filler_characters(admin, cid, bad):
    body = {
        "title": "Tarea",
        "client_id": cid,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    response = admin.post("/tasks", json={**body, "description": f"Nota {bad}"})
    assert response.status_code == 422, ascii(bad)
    assert "descripción" in response.json()["detail"].lower()
    created = admin.post("/tasks", json={**body, "description": "Nota\ncon salto\ty tab"})
    assert created.status_code == 201, created.text
    patched = admin.patch(f"/tasks/{created.json()['id']}", json={"description": f"X{bad}"})
    assert patched.status_code == 422


def test_an_invisible_only_description_is_allowed_but_a_title_is_not(admin, cid):
    """La descripción puede ir vacía; título y nombre exigen un carácter visible."""
    body = {
        "title": "Tarea",
        "client_id": cid,
        "type": "bot",
        "category": 1,
        "start_date": "2026-11-17",
    }
    assert admin.post("/tasks", json={**body, "description": ""}).status_code == 201
    assert admin.post("/tasks", json={**body, "title": "ㅤ"}).status_code == 422


def test_the_helpers_agree_with_the_rules():
    assert has_invisible_chars("aㅤb") and has_invisible_chars("a ")
    assert not has_invisible_chars("Cañón\ty\nsalto ✅")
    assert not has_visible_char("ㅤ ⠀￿")
    assert has_visible_char(" ㅤx")
