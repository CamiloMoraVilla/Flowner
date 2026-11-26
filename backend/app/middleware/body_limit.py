"""Tope del cuerpo de las peticiones, contando los bytes que de verdad se leen."""

from app.middleware.asgi import ASGIApp, Message, Receive, Scope, Send, header_value, send_json

# Ninguna ruta de la API necesita más de 1 MiB.
MAX_BODY_BYTES = 1_048_576
TOO_LARGE = {"detail": "La petición es demasiado grande."}


class BodyLimitMiddleware:
    """Responde 413 si el cuerpo pasa de `max_bytes`.

    Con `Content-Length` mayor que el tope rechaza antes de leer nada. Sin él (o si miente, o con
    `Transfer-Encoding: chunked`) cuenta los bytes que la aplicación va leyendo y, al pasarse,
    responde 413 y le da a la aplicación una desconexión: no se lee ni un trozo más.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = header_value(scope, b"content-length") or ""
        if declared.isascii() and declared.isdigit() and int(declared) > self.max_bytes:
            await self._reject(send)
            return

        read = 0
        rejected = False
        started = False

        async def limited_receive() -> Message:
            nonlocal read, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                read += len(message.get("body", b""))
                if read > self.max_bytes:
                    rejected = True
                    if not started:  # si ya respondió no cabe un 413: solo se deja de leer
                        await self._reject(send)
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if rejected and not started:
                return  # lo que la aplicación intente responder tras nuestro 413 se descarta
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            # Tras cortar la lectura la aplicación puede fallar al ver la desconexión.
            if not rejected:
                raise

    @staticmethod
    async def _reject(send: Send) -> None:
        await send_json(send, 413, TOO_LARGE, [(b"connection", b"close")])
