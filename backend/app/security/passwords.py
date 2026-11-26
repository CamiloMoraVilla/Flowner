"""Contraseñas: hash Argon2id y política de longitud. Nunca se guarda ni se registra el texto."""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 12
MAX_LENGTH = 128

# Argon2id con los parámetros por defecto de la librería (recomendados por la RFC 9106).
_hasher = PasswordHasher()

# Hash de relleno: cuando el correo no existe se verifica contra este, para que la respuesta
# tarde igual y no delate qué correos están registrados.
_DUMMY_HASH = _hasher.hash("relleno-para-igualar-tiempos-de-respuesta")


def validate_password_policy(password: str) -> None:
    """Lanza `ValueError` con un mensaje en español si la contraseña no cumple la política."""
    if len(password) < MIN_LENGTH:
        raise ValueError(f"La contraseña debe tener al menos {MIN_LENGTH} caracteres")
    if len(password) > MAX_LENGTH:
        raise ValueError(f"La contraseña no puede superar los {MAX_LENGTH} caracteres")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Compara en tiempo constante; devuelve False en vez de lanzar si no coincide."""
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError, InvalidHashError:
        return False


def needs_rehash(password_hash: str) -> bool:
    """True si el hash se hizo con parámetros más débiles que los actuales."""
    return _hasher.check_needs_rehash(password_hash)


def verify_dummy(password: str) -> None:
    """Gasta el mismo tiempo que una verificación real."""
    verify_password(_DUMMY_HASH, password)
