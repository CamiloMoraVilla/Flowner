"""Orden de nombres para las listas que se muestran a las personas."""

import unicodedata


def name_key(name: str) -> tuple[str, str]:
    """Clave de orden por nombre sin acentos ni mayúsculas («Álvaro», «Ana», «Ñandú», «Zoe»); el
    nombre exacto desempata.
    """
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return (plain.casefold(), name)
