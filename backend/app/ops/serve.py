"""Servidor de producción: preflight y luego uvicorn con HTTPS directo.

    python -m app.ops.serve

Sin proxy: uvicorn termina el TLS (1.2 con suites AEAD, o 1.3), escucha solo en `BIND_HOST` y no
confía en `X-Forwarded-*` (`proxy_headers=False`), así que la dirección del cliente es la real.
Una sola instancia: el límite de uso por usuario vive en memoria. El registro de accesos es el
propio de la app (`logs\\access.log`), por eso `access_log=False`.
"""

import argparse
import http.client
import json
import ssl
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import uvicorn

from app.config import Settings, settings
from app.ops.preflight import report, run_preflight

# TLS 1.2: solo suites AEAD con intercambio efímero (ECDHE + AES-GCM o ChaCha20). Sin CBC, sin RSA
# estático ni 3DES. Las suites de TLS 1.3 (todas AEAD) no dependen de esta cadena.
TLS12_CIPHERS = "ECDHE+AESGCM:ECDHE+CHACHA20"
# Topes contra conexiones lentas o abusivas (el equipo es pequeño: 100 conexiones sobran).
KEEP_ALIVE_SECONDS = 5
MAX_CONCURRENCY = 100
MAX_INCOMPLETE_EVENT_BYTES = 16 * 1024
GRACEFUL_SHUTDOWN_SECONDS = 10


def build_config(cfg: Settings, application: Any = "app.web:production_app") -> uvicorn.Config:
    return uvicorn.Config(
        application,
        host=cfg.bind_host,
        port=cfg.port,
        ssl_certfile=str(cfg.tls_cert_file),
        ssl_keyfile=str(cfg.tls_key_file),
        server_header=False,
        proxy_headers=False,
        access_log=False,
        workers=1,
        log_level="info",
        # La interfaz no usa WebSockets: no se aceptan (ni se carga `websockets`).
        ws="none",
        ssl_ciphers=TLS12_CIPHERS,
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
        limit_concurrency=MAX_CONCURRENCY,
        h11_max_incomplete_event_size=MAX_INCOMPLETE_EVENT_BYTES,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
    )


def load_with_tls_floor(config: uvicorn.Config) -> uvicorn.Config:
    """Carga la configuración y exige TLS 1.2 o superior (uvicorn no fija el mínimo)."""
    config.load()
    if config.ssl is not None:
        config.ssl.minimum_version = ssl.TLSVersion.TLSv1_2
    return config


def check_health(cfg: Settings, timeout: float = 5.0) -> bool:
    """Pregunta `/api/health` por HTTPS, verificando el certificado contra `flowner-ca.crt` (la
    autoridad propia, junto al certificado del servidor) o, si no está, contra el almacén del
    sistema. Lo usa `scripts/update.ps1` para saber si el servidor quedó en pie.
    """
    authority = Path(cfg.tls_cert_file).parent / "flowner-ca.crt"
    context = ssl.create_default_context(cafile=str(authority) if authority.is_file() else None)
    try:
        connection = http.client.HTTPSConnection(
            cfg.bind_host, cfg.port, timeout=timeout, context=context
        )
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        body = response.read(1024)
        connection.close()
        return response.status == 200 and json.loads(body) == {"status": "ok"}
    except OSError, ValueError, http.client.HTTPException:
        return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ops.serve")
    parser.add_argument(
        "--health",
        action="store_true",
        help="no arranca: comprueba que el servidor responde y sale con 0 si está sano",
    )
    args = parser.parse_args(argv)
    if args.health:
        healthy = check_health(settings)
        print("El servidor responde." if healthy else "El servidor no responde.")
        return 0 if healthy else 1

    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    checks = run_preflight(settings)
    report(checks)
    if not all(check.ok for check in checks):
        print("\nNo se arranca: corrige las comprobaciones que fallaron.", file=sys.stderr)
        return 1

    config = load_with_tls_floor(build_config(settings))
    print(f"\nFlowner escucha en https://{settings.bind_host}:{settings.port}")
    uvicorn.Server(config).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
