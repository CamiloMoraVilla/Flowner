"""Contraseñas demasiado débiles: lista de comunes y patrones triviales.

Se suma a la política de longitud (12 a 128 caracteres, `app/security/passwords.py`). Los mensajes
están en español y se muestran tal cual (`FullMessageError`). Nunca se escribe en un registro ni en
un mensaje lo que la persona tecleó.
"""

import re

from app.errors import FullMessageError

# Contraseñas muy usadas de 12 o más caracteres (las más cortas ya no pasan la política de
# longitud), más variantes típicas en español y del propio producto. Se comparan en minúsculas.
COMMON_PASSWORDS = frozenset(
    """
    password1234 password12345 password123456 password2024 password2025 password2026
    passw0rd1234 p@ssw0rd1234 p@ssword1234 pa$$word1234 contraseña123 contraseña1234
    contraseña12345 contrasena123 contrasena1234 contrasena12345 micontraseña1 micontrasena1
    micontraseña123 micontrasena123 123456789012 1234567890123 12345678901234 123456789123
    111111111111 000000000000 123123123123 123412341234 12345678910 1234567891011 abcdefghijkl
    abcd12345678 abc123456789 abcabcabcabc qwertyuiop12 qwertyuiopas qwertyuiopasdf
    qwertyuiop123 qwerty123456 qwerty1234567 qwertyui1234 asdfghjkl123 asdfghjklñ12 asdfghjkl1234
    zxcvbnm12345 zxcvbnm123456 1q2w3e4r5t6y 1q2w3e4r5t6y7u 1qaz2wsx3edc 1qaz2wsx3edc4rfv
    q1w2e3r4t5y6 q1w2e3r4t5y6u7 iloveyou1234 iloveyou12345 iloveyou2024 teamo1234567 teamo123456
    tequiero1234 tequieromucho bienvenido123 bienvenido1234 bienvenida123 welcome12345
    welcome123456 letmein123456 letmeinletmein administrator admin123456 admin1234567
    administrador administrador1 administrador123 flowner12345 flowner123456 flowner2026
    flowner-2026 flowner2026! flowner-12345 flowner12345! excellentiam excellentiam1
    excellentiam123 excellentiam2026 planner12345 planner123456 desarrollo123 desarrollo1234
    desarrollador1 desarrollador123 lider12345678 lider123456789 colombia12345 colombia123456
    colombia2026 bogota123456 bogota2026 medellin12345 medellin1234 cambiame1234
    cambiame12345 cambiame12345! cambiala1234 cambiaesto123 changeme1234 changeme12345
    changeme123456 changethis123 temporal12345 temporal123456 temporal1234! secretsecret
    secret123456 secreto123456 supersecret1 supersecreto monkey123456 dragon123456 football1234
    futbol123456 baseball1234 master123456 shadow123456 sunshine1234 princess1234 trustno1trustno1
    google123456 microsoft123 windows12345 windows123456 usuario12345 usuario123456
    usuario1234567 default12345 default123456 testtest1234 test12345678 test123456789
    prueba123456 prueba1234567 clavesegura1 clavesegura123 clave1234567 clave12345678
    clavedeacceso1 mipassword123 mipassword1234 passwordpassword contrasenacontrasena
    unodostres123 unodostrescuatro 123456abcdef abcdef123456 aaaaaa111111 a1b2c3d4e5f6
    1a2b3c4d5e6f qazwsxedc123 qazwsxedcrfv zaq12wsxcde3 mnbvcxz12345 poiuytrewq12
    lkjhgfdsa123 9876543210123 987654321012 098765432109 0987654321098 enero2026enero
    noviembre2026 diciembre2026 verano2026ok invierno2026 navidad12345 navidad2026
    """.split()
)

_KEYBOARD_ROWS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm", "qwertzuiop", "azertyuiop")


def _is_single_character(value: str) -> bool:
    return len(set(value)) == 1


def _is_sequence(value: str) -> bool:
    """Toda la contraseña es una carrera de caracteres consecutivos: 123456789012, abcdefghijkl,
    ascendente o descendente.
    """
    if len(value) < 6:
        return False
    codes = [ord(c) for c in value]
    steps = {b - a for a, b in zip(codes, codes[1:], strict=False)}
    if value.isdigit():  # los dígitos dan la vuelta: 8901234567890, 987654321098
        steps = {step % 10 for step in steps}
        return steps in ({1}, {9})
    return steps in ({1}, {-1})


def _is_keyboard_run(value: str) -> bool:
    """Un tramo de una fila del teclado (qwertyuiop, asdfghjkl) de principio a fin."""
    return any(value in row or value in row[::-1] for row in _KEYBOARD_ROWS) and len(value) >= 6


def _is_repeated_block(value: str) -> bool:
    """Un bloque corto repetido: abababababab, 123123123123, abcdabcdabcd."""
    for size in range(1, 5):
        if len(value) % size == 0 and value[:size] * (len(value) // size) == value:
            return True
    return False


def _contains_email(value: str, email: str | None) -> bool:
    if not email:
        return False
    address = email.strip().lower()
    local = address.split("@", 1)[0]
    letters = re.sub(r"[^a-z0-9]", "", local)
    if address in value:
        return True
    return len(letters) >= 4 and letters in re.sub(r"[^a-z0-9]", "", value)


def validate_password_strength(password: str, email: str | None = None) -> None:
    """Lanza `FullMessageError` si la contraseña es común, trivial o contiene el correo.

    Se corre además de `validate_password_policy` (que fija 12 a 128 caracteres). Las mayúsculas
    no cuentan: `Password1234` y `password1234` son la misma contraseña.
    """
    lowered = password.lower()
    if lowered in COMMON_PASSWORDS:
        raise FullMessageError("La contraseña es demasiado común: elige otra.")
    if (
        _is_single_character(lowered)
        or _is_sequence(lowered)
        or _is_keyboard_run(lowered)
        or _is_repeated_block(lowered)
    ):
        raise FullMessageError(
            "La contraseña es demasiado predecible (caracteres repetidos o en secuencia): "
            "elige otra."
        )
    if _contains_email(lowered, email):
        raise FullMessageError("La contraseña no puede contener tu correo electrónico.")
