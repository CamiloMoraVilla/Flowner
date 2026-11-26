"""Middlewares ASGI puros de la app de producción (`app.web`).

Son ASGI "a mano" y no `BaseHTTPMiddleware`: este último lee el cuerpo por su cuenta, no deja
cortar una lectura a medias y complica el orden de las respuestas de error.
"""
