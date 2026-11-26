import unicodedata
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)

from app.errors import FullMessageError
from app.security.passwords import MAX_LENGTH

# Marcas bidireccionales y caracteres de ancho cero: no se ven, pero cambian cómo se muestra un
# texto o hacen pasar por distinto un nombre igual (y se pueden usar para suplantar).
BIDI_MARKS = frozenset(
    {"\u200e", "\u200f", *map(chr, range(0x202A, 0x202F)), *map(chr, range(0x2066, 0x206A))}
)
ZERO_WIDTH = frozenset({"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff"})
# Rellenos que se ven en blanco aunque sean «letras» o símbolos: Hangul (U+115F, U+1160, U+3164,
# U+FFA0), el braille en blanco (U+2800), el guion blando (U+00AD), el no-carácter U+FFFF y las
# etiquetas U+E0000 a U+E007F.
FILLERS = frozenset(
    {"\u115f", "\u1160", "\u3164", "\uffa0", "\u2800", "\u00ad", "\uffff"}
    | set(map(chr, range(0xE0000, 0xE0080)))
)
INVISIBLE = BIDI_MARKS | ZERO_WIDTH | FILLERS
# Categorías Unicode que no se admiten en nombres, títulos ni descripciones: formato (Cf: marcas
# bidireccionales, ancho cero, joiners), separador de línea (Zl) y de párrafo (Zp).
FORBIDDEN_CATEGORIES = frozenset({"Cf", "Zl", "Zp"})


def has_control_chars(value: str, *, allowed: tuple[str, ...] = ()) -> bool:
    """Controles Unicode (categoría Cc, con NUL), salvo los `allowed`."""
    return any(unicodedata.category(c) == "Cc" and c not in allowed for c in value)


def has_invisible_chars(value: str) -> bool:
    """Caracteres invisibles o de formato: categorías Cf, Zl y Zp y los rellenos conocidos."""
    return any(c in INVISIBLE or unicodedata.category(c) in FORBIDDEN_CATEGORIES for c in value)


def has_visible_char(value: str) -> bool:
    """Al menos un carácter que se vea: ni espacios, ni controles, ni formato (Z* y C*), ni los
    rellenos que se dibujan en blanco.
    """
    return any(unicodedata.category(c)[0] not in "ZC" and c not in FILLERS for c in value)


def checked_text(label: str, article: str = "El") -> AfterValidator:
    """Validador de textos cortos (nombre, título): sin controles ni invisibles y no vacío."""

    def check(value: str) -> str:
        if has_control_chars(value) or has_invisible_chars(value):
            raise FullMessageError(
                f"{article} {label} no puede tener caracteres de control ni invisibles."
            )
        if not has_visible_char(value):
            raise FullMessageError(f"{article} {label} no puede quedar vacío.")
        return value

    return AfterValidator(check)


class StrictModel(BaseModel):
    """Entrada de la API: rechaza los campos desconocidos."""

    model_config = ConfigDict(extra="forbid")


class OutModel(BaseModel):
    """Salida de la API, construida desde objetos de la base de datos."""

    model_config = ConfigDict(from_attributes=True)


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


# Textos con espacios sobrantes recortados. Las contraseñas NO se recortan nunca.
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    checked_text("nombre"),
]
Email = Annotated[EmailStr, BeforeValidator(_strip), Field(max_length=254)]

# Se deja pasar un carácter más que el máximo para que la política dé su mensaje en español.
Password = Annotated[str, Field(max_length=MAX_LENGTH + 1)]
LoginPassword = Annotated[str, Field(min_length=1, max_length=MAX_LENGTH + 1)]
