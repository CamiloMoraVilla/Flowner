from typing import Annotated

from fastapi import Path, Request

# Mayor entero que caben las columnas `Integer` de SQLite y PostgreSQL. Sin este tope, un número
# enorme en la URL desbordaría el motor y respondería 500 en vez de 422.
MAX_ID = 2_147_483_647

IdPath = Annotated[int, Path(ge=1, le=MAX_ID)]


def client_ip(request: Request) -> str | None:
    """Dirección de quien llama.

    No se confía en cabeceras `X-Forwarded-For`: se asume que uvicorn recibe las conexiones
    directamente. Si en H7 se pone un proxy TLS delante, hay que revisar esto: todas las
    peticiones llegarían como 127.0.0.1 y el límite de intentos y la auditoría perderían la
    dirección real.
    """
    return request.client.host if request.client else None
