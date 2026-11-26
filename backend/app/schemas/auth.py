from pydantic import field_validator

from app.schemas.common import Email, LoginPassword, OutModel, Password, StrictModel
from app.schemas.user import UserOut, check_password


class LoginIn(StrictModel):
    email: Email
    # En el login no se aplica la política de longitud: eso delataría las reglas y no aporta nada.
    password: LoginPassword


class SessionOut(OutModel):
    """Usuario de la sesión y su token CSRF, que la interfaz envía en `X-CSRF-Token`."""

    user: UserOut
    csrf_token: str


class ChangePasswordIn(StrictModel):
    current_password: LoginPassword
    new_password: Password

    _password_policy = field_validator("new_password")(check_password)
