from datetime import datetime
from typing import Self

from pydantic import field_validator, model_validator

from app.schemas.common import Email, Name, OutModel, Password, StrictModel
from app.schemas.password_policy import validate_password_strength
from app.security.passwords import validate_password_policy


def check_password(value: str | None) -> str | None:
    """Longitud (12 a 128) y, además, ni común ni trivial. Lo del correo lo ve el modelo."""
    if value is not None:
        validate_password_policy(value)
        validate_password_strength(value)
    return value


class UserOut(OutModel):
    id: int
    name: str
    email: str
    is_admin: bool
    is_developer: bool
    is_active: bool
    created_at: datetime


class UserCreate(StrictModel):
    name: Name
    email: Email
    password: Password
    is_admin: bool = False
    is_developer: bool = True

    _password_policy = field_validator("password")(check_password)

    @model_validator(mode="after")
    def _password_without_email(self) -> Self:
        validate_password_strength(self.password, self.email)
        return self


class UserUpdate(StrictModel):
    name: Name | None = None
    email: Email | None = None
    password: Password | None = None
    is_admin: bool | None = None
    is_developer: bool | None = None
    is_active: bool | None = None

    _password_policy = field_validator("password")(check_password)

    @model_validator(mode="after")
    def _password_without_email(self) -> Self:
        if self.password is not None and self.email is not None:
            validate_password_strength(self.password, self.email)
        return self
