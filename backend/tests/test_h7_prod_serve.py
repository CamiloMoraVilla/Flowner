"""`python -m app.ops.serve`: configuración de uvicorn, negativa a arrancar y servidor real."""

import http.client
import json
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from app.config import Settings
from app.ops import serve
from app.ops.certs import create_certificates
from app.ops.preflight import Check


def make_cfg(tmp_path: Path, **overrides: Any) -> Settings:
    folder = tmp_path / "certs"
    if not folder.exists():
        create_certificates("127.0.0.1", ["localhost"], folder)
    base: dict[str, Any] = {
        "app_env": "production",
        "bind_host": "127.0.0.1",
        "port": 8443,
        "tls_cert_file": folder / "server.crt",
        "tls_key_file": folder / "server.key",
        "log_dir": tmp_path / "logs",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# --- Configuración de uvicorn ---


def test_config_is_hardened(tmp_path):
    cfg = make_cfg(tmp_path, bind_host="10.8.0.1", port=9443)
    config = serve.build_config(cfg)
    assert (config.host, config.port) == ("10.8.0.1", 9443)
    assert config.server_header is False
    assert config.proxy_headers is False
    assert config.access_log is False
    assert config.workers == 1
    assert config.ssl_certfile == str(cfg.tls_cert_file)
    assert config.ssl_keyfile == str(cfg.tls_key_file)
    assert config.app == "app.web:production_app"


def test_load_sets_tls_floor_to_1_2(tmp_path):
    config = serve.load_with_tls_floor(serve.build_config(make_cfg(tmp_path), lambda *_: None))
    assert config.ssl is not None
    assert config.ssl.minimum_version == ssl.TLSVersion.TLSv1_2
    assert config.ssl.maximum_version in (ssl.TLSVersion.MAXIMUM_SUPPORTED, ssl.TLSVersion.TLSv1_3)


def test_the_production_app_is_importable_by_the_server_string():
    config = uvicorn.Config("app.web:production_app")
    config.load()
    assert config.loaded_app is not None


# --- main() ---


class FakeServer:
    instances: list[FakeServer] = []  # noqa: RUF012

    def __init__(self, config: uvicorn.Config) -> None:
        self.config = config
        self.ran = False
        FakeServer.instances.append(self)

    def run(self) -> None:
        self.ran = True


@pytest.fixture
def fake_server(monkeypatch):
    FakeServer.instances = []
    monkeypatch.setattr(serve.uvicorn, "Server", FakeServer)
    return FakeServer


def test_main_refuses_to_start_when_a_check_fails(monkeypatch, fake_server, capsys):
    monkeypatch.setattr(
        serve,
        "run_preflight",
        lambda cfg: [Check("Uno", True, "bien"), Check("Certificado TLS", False, "no existe")],
    )
    assert serve.main([]) == 1
    captured = capsys.readouterr()
    assert "FALLA Certificado TLS" in captured.out
    assert "No se arranca" in captured.err
    assert fake_server.instances == [], "no debe construirse el servidor"


def test_main_starts_uvicorn_with_tls_floor_after_a_clean_preflight(
    tmp_path, monkeypatch, fake_server, capsys
):
    cfg = make_cfg(tmp_path, port=9443)
    monkeypatch.setattr(serve, "settings", cfg)
    monkeypatch.setattr(serve, "run_preflight", lambda c: [Check("Todo", True, "bien")])
    assert serve.main([]) == 0
    [server] = fake_server.instances
    assert server.ran
    assert server.config.port == 9443 and server.config.ssl is not None
    assert server.config.ssl.minimum_version == ssl.TLSVersion.TLSv1_2
    assert "https://127.0.0.1:9443" in capsys.readouterr().out


def test_main_runs_the_preflight_with_the_active_settings(tmp_path, monkeypatch, fake_server):
    cfg = make_cfg(tmp_path)
    seen: list[Settings] = []
    monkeypatch.setattr(serve, "settings", cfg)
    monkeypatch.setattr(serve, "run_preflight", lambda c: seen.append(c) or [])
    serve.main([])
    assert seen == [cfg]


# --- Servidor real con certificado propio ---


@pytest.fixture
def live_server(tmp_path, monkeypatch) -> Iterator[tuple[Settings, int]]:
    """uvicorn de verdad en un hilo, con la app de producción, TLS y una autoridad temporal."""
    from app.config import settings as global_settings
    from app.web import create_production_app

    port = free_port()
    cfg = make_cfg(tmp_path, port=port)
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("<!doctype html><title>Flowner</title>")
    monkeypatch.setattr(global_settings, "web_dir", tmp_path / "dist")
    monkeypatch.setattr(global_settings, "log_dir", tmp_path / "logs")
    application = create_production_app()
    config = serve.load_with_tls_floor(serve.build_config(cfg, application))
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "uvicorn no arrancó"
    try:
        yield cfg, port
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def get(cfg: Settings, port: int, path: str, context: ssl.SSLContext | None = None):
    authority = Path(cfg.tls_cert_file).parent / "flowner-ca.crt"
    context = context or ssl.create_default_context(cafile=str(authority))
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=10)
    connection.request("GET", path)
    response = connection.getresponse()
    body = response.read()
    headers = {k.lower(): v for k, v in response.getheaders()}
    connection.close()
    return response.status, headers, body


def test_live_server_answers_health_over_tls_with_the_security_headers(live_server):
    cfg, port = live_server
    status, headers, body = get(cfg, port, "/api/health")
    assert status == 200 and json.loads(body) == {"status": "ok"}
    assert headers["strict-transport-security"].startswith("max-age=31536000")
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "server" not in headers
    assert headers["x-request-id"]


def test_live_server_serves_the_interface_and_refuses_traversal(live_server):
    cfg, port = live_server
    status, headers, body = get(cfg, port, "/")
    assert status == 200 and b"Flowner" in body
    assert headers["cache-control"] == "no-cache"
    for path in ("/../secret", "/assets/..%5cindex.html", "/%2e%2e/index.html"):
        assert get(cfg, port, path)[0] == 404, path


@pytest.mark.parametrize("version", [ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3])
def test_live_server_accepts_tls_1_2_and_1_3(live_server, version):
    cfg, port = live_server
    authority = Path(cfg.tls_cert_file).parent / "flowner-ca.crt"
    context = ssl.create_default_context(cafile=str(authority))
    context.minimum_version = context.maximum_version = version
    with (
        socket.create_connection(("127.0.0.1", port)) as sock,
        context.wrap_socket(sock, server_hostname="127.0.0.1") as tls,
    ):
        assert (
            tls.version()
            == {ssl.TLSVersion.TLSv1_2: "TLSv1.2", ssl.TLSVersion.TLSv1_3: "TLSv1.3"}[version]
        )


def test_live_server_is_not_trusted_without_the_authority(live_server):
    cfg, port = live_server
    with pytest.raises(ssl.SSLCertVerificationError):
        get(cfg, port, "/api/health", ssl.create_default_context())


def test_check_health_against_the_live_server(live_server):
    cfg, _port = live_server
    assert serve.check_health(cfg) is True


def test_check_health_is_false_when_nothing_listens(tmp_path):
    assert serve.check_health(make_cfg(tmp_path, port=free_port()), timeout=1) is False


def test_check_health_is_false_for_a_non_flowner_answer(tmp_path, monkeypatch):
    class FakeResponse:
        status = 200

        def read(self, _n: int) -> bytes:
            return b'{"status": "caido"}'

    class FakeConnection:
        def __init__(self, *args: Any, **kwargs: Any) -> None: ...

        def request(self, *args: Any) -> None: ...

        def getresponse(self) -> FakeResponse:
            return FakeResponse()

        def close(self) -> None: ...

    monkeypatch.setattr(serve.http.client, "HTTPSConnection", FakeConnection)
    assert serve.check_health(make_cfg(tmp_path)) is False


def test_health_flag_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(serve, "check_health", lambda cfg: True)
    assert serve.main(["--health"]) == 0
    monkeypatch.setattr(serve, "check_health", lambda cfg: False)
    assert serve.main(["--health"]) == 1
    assert "no responde" in capsys.readouterr().out


# --- Fix-A 8: endurecimiento de uvicorn ---


def test_config_limits_connections_and_disables_websockets(tmp_path):
    config = serve.build_config(make_cfg(tmp_path))
    assert config.ws == "none"
    assert config.timeout_keep_alive <= 5
    assert config.limit_concurrency == 100
    assert config.h11_max_incomplete_event_size <= 16 * 1024
    assert config.timeout_graceful_shutdown is not None
    assert config.ssl_ciphers == serve.TLS12_CIPHERS


def _handshake(port: int, authority: Path, ciphers: str) -> str:
    context = ssl.create_default_context(cafile=str(authority))
    context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers(ciphers)
    with (
        socket.create_connection(("127.0.0.1", port)) as sock,
        context.wrap_socket(sock, server_hostname="127.0.0.1") as tls,
    ):
        return tls.cipher()[0]


def test_live_server_tls_1_2_refuses_cbc_suites_and_accepts_aead(live_server):
    cfg, port = live_server
    authority = Path(cfg.tls_cert_file).parent / "flowner-ca.crt"
    with pytest.raises(ssl.SSLError):
        _handshake(port, authority, "ECDHE-ECDSA-AES256-SHA384")
    with pytest.raises(ssl.SSLError):
        _handshake(port, authority, "ECDHE-ECDSA-AES128-SHA")
    assert _handshake(port, authority, "ECDHE-ECDSA-AES256-GCM-SHA384") == (
        "ECDHE-ECDSA-AES256-GCM-SHA384"
    )
    assert _handshake(port, authority, "ECDHE-ECDSA-CHACHA20-POLY1305") == (
        "ECDHE-ECDSA-CHACHA20-POLY1305"
    )


def test_live_server_still_does_tls_1_3(live_server):
    cfg, port = live_server
    authority = Path(cfg.tls_cert_file).parent / "flowner-ca.crt"
    context = ssl.create_default_context(cafile=str(authority))
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    with (
        socket.create_connection(("127.0.0.1", port)) as sock,
        context.wrap_socket(sock, server_hostname="127.0.0.1") as tls,
    ):
        assert tls.version() == "TLSv1.3"
