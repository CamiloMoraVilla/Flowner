"""Contrato H7: `python -m app.ops.preflight` falla de forma legible con SQLite, `0.0.0.0`, sin
certificado, etc. Escritas desde `h7-contract.md`, sin mirar la implementación.

El contrato fija el comportamiento (salida 0 solo si todo está bien, una línea OK/FALLA por
comprobación en español, salida 1 si falla alguna, nunca imprime secretos) pero no el texto de cada
línea. Por eso las pruebas comparan *cuántas* líneas FALLA salen al cambiar una sola cosa respecto
de una configuración base, en vez de buscar frases.

Variables de entorno (nombres de los campos de `config.py` del contrato): `APP_ENV`,
`DATABASE_URL`, `BIND_HOST`, `TLS_CERT_FILE`, `TLS_KEY_FILE`, `WEB_DIR`.
"""

import ipaddress
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import BACKEND_DIR, alembic_config

CLEAN_PREFIXES = ("DATABASE_URL", "BACKUP_", "PG", "STATUS_FILE", "FLOWNER_TEST", "TLS_", "WEB_DIR")
PG_URL = os.environ.get("FLOWNER_TEST_DATABASE_URL")


# --- Certificados de prueba ---------------------------------------------------------------------


def make_pair(folder: Path, name: str, days_valid: float = 365, key=None) -> tuple[Path, Path]:
    key = key or ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "flowner-prueba")])
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=400))
        .not_valid_after(now + timedelta(days=days_valid))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
    )
    certificate = builder.sign(key, hashes.SHA256())
    cert_path, key_path = folder / f"{name}.crt", folder / f"{name}.key"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


# --- Ejecución ----------------------------------------------------------------------------------


class Report:
    def __init__(self, completed: subprocess.CompletedProcess, secrets: tuple[str, ...]) -> None:
        self.returncode = completed.returncode
        self.out = (completed.stdout or "") + (completed.stderr or "")
        self.secrets_leaked = [s for s in secrets if s and s in self.out]
        self.lines = [line for line in self.out.splitlines() if line.strip()]
        self.failures = [line for line in self.lines if "FALLA" in line]
        self.oks = [line for line in self.lines if line.lstrip().startswith("OK") or " OK" in line]


def preflight(env: dict[str, str], secrets: tuple[str, ...] = ()) -> Report:
    completed = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "app.ops.preflight"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    return Report(completed, secrets)


@pytest.fixture
def web_dir(tmp_path: Path) -> Path:
    path = tmp_path / "dist"
    path.mkdir()
    (path / "index.html").write_text("<!doctype html><title>Flowner</title>", encoding="utf-8")
    return path


@pytest.fixture
def base_env(tmp_path: Path, web_dir: Path) -> dict[str, str]:
    """Todo correcto salvo la base de datos (SQLite), que la producción no admite."""
    cert, key = make_pair(tmp_path, "server")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(CLEAN_PREFIXES) and k.upper() != "APP_ENV"
    }
    env.update(
        {
            "APP_ENV": "production",
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'flowner.db').as_posix()}",
            "BIND_HOST": "127.0.0.1",
            "TLS_CERT_FILE": str(cert),
            "TLS_KEY_FILE": str(key),
            "WEB_DIR": str(web_dir),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    return env


@pytest.fixture
def baseline(base_env) -> Report:
    return preflight(base_env)


# --- Fallos legibles ----------------------------------------------------------------------------


def test_sqlite_in_production_fails_with_exit_1_and_readable_lines(baseline):
    assert baseline.returncode == 1, baseline.out
    assert baseline.failures, baseline.out
    assert "Traceback" not in baseline.out
    assert len(baseline.lines) >= 4, "una línea por comprobación"
    assert baseline.oks, "las comprobaciones que pasan se informan como OK"


def test_the_worst_configuration_reports_every_problem_and_never_crashes(base_env, tmp_path):
    env = dict(
        base_env,
        APP_ENV="development",
        BIND_HOST="0.0.0.0",  # noqa: S104
        TLS_CERT_FILE=str(tmp_path / "no-hay.crt"),
        TLS_KEY_FILE=str(tmp_path / "no-hay.key"),
        WEB_DIR=str(tmp_path / "sin-compilar"),
    )
    report = preflight(env)
    assert report.returncode == 1, report.out
    assert "Traceback" not in report.out
    assert len(report.failures) >= 5, report.out


def test_a_missing_environment_does_not_crash(base_env):
    env = {
        k: v for k, v in base_env.items() if k not in ("TLS_CERT_FILE", "TLS_KEY_FILE", "BIND_HOST")
    }
    report = preflight(env)
    assert report.returncode == 1, report.out
    assert "Traceback" not in report.out


# --- Cada comprobación suma un FALLA ------------------------------------------------------------


def more_failures(base_env, baseline, **changes) -> Report:
    report = preflight(dict(base_env, **changes))
    assert report.returncode == 1
    assert "Traceback" not in report.out, report.out
    assert len(report.failures) > len(baseline.failures), (
        changes,
        len(report.failures),
        len(baseline.failures),
        report.out,
    )
    return report


def test_not_production_is_a_failure(base_env, baseline):
    more_failures(base_env, baseline, APP_ENV="development")


@pytest.mark.parametrize("host", ["0.0.0.0", "::"])  # noqa: S104
def test_wildcard_bind_hosts_are_refused(base_env, baseline, host):
    more_failures(base_env, baseline, BIND_HOST=host)


def test_a_missing_certificate_is_a_failure(base_env, baseline, tmp_path):
    more_failures(base_env, baseline, TLS_CERT_FILE=str(tmp_path / "no-hay.crt"))


def test_a_missing_key_is_a_failure(base_env, baseline, tmp_path):
    more_failures(base_env, baseline, TLS_KEY_FILE=str(tmp_path / "no-hay.key"))


def test_a_key_that_does_not_match_the_certificate_is_a_failure(base_env, baseline, tmp_path):
    _, other_key = make_pair(tmp_path, "otra")
    more_failures(base_env, baseline, TLS_KEY_FILE=str(other_key))


def test_a_certificate_expiring_in_under_30_days_is_a_failure(base_env, baseline, tmp_path):
    key = serialization.load_pem_private_key(Path(base_env["TLS_KEY_FILE"]).read_bytes(), None)
    cert, _ = make_pair(tmp_path, "corto", days_valid=10, key=key)
    more_failures(base_env, baseline, TLS_CERT_FILE=str(cert))


def test_an_expired_certificate_is_a_failure(base_env, baseline, tmp_path):
    key = serialization.load_pem_private_key(Path(base_env["TLS_KEY_FILE"]).read_bytes(), None)
    cert, _ = make_pair(tmp_path, "vencido", days_valid=-5, key=key)
    more_failures(base_env, baseline, TLS_CERT_FILE=str(cert))


def test_a_certificate_valid_for_45_days_passes_the_expiry_check(base_env, baseline, tmp_path):
    key = serialization.load_pem_private_key(Path(base_env["TLS_KEY_FILE"]).read_bytes(), None)
    cert, _ = make_pair(tmp_path, "medio", days_valid=45, key=key)
    report = preflight(dict(base_env, TLS_CERT_FILE=str(cert)))
    assert len(report.failures) == len(baseline.failures), report.out


def test_a_garbage_certificate_fails_readably(base_env, baseline, tmp_path):
    junk = tmp_path / "basura.crt"
    junk.write_text("esto no es un certificado", encoding="utf-8")
    report = more_failures(base_env, baseline, TLS_CERT_FILE=str(junk))
    assert "esto no es un certificado" not in report.out


def test_a_missing_frontend_build_is_a_failure(base_env, baseline, tmp_path):
    empty = tmp_path / "vacio"
    empty.mkdir()
    more_failures(base_env, baseline, WEB_DIR=str(empty))


def test_an_unreachable_postgres_fails_without_printing_the_password(base_env):
    secret = "ClaveSecreta-ZX81-NoImprimir"
    url = f"postgresql+psycopg://flowner_app:{secret}@127.0.0.1:1/flowner"
    report = preflight(dict(base_env, DATABASE_URL=url), secrets=(secret,))
    assert report.returncode == 1, report.out
    assert report.failures
    assert "Traceback" not in report.out
    assert not report.secrets_leaked, "la contraseña de la base no puede salir en pantalla"


def test_the_private_key_is_never_printed(base_env, baseline):
    assert "PRIVATE KEY" not in baseline.out
    key_text = Path(base_env["TLS_KEY_FILE"]).read_text()
    body = [line for line in key_text.splitlines() if "-----" not in line][0]
    assert body not in baseline.out


# --- Con PostgreSQL real ------------------------------------------------------------------------


@pytest.mark.skipif(not PG_URL, reason="Sin FLOWNER_TEST_DATABASE_URL")
def test_postgres_superuser_is_the_only_failure_on_an_otherwise_good_setup(base_env):
    """Base migrada a `head`, certificado, IP y compilación correctos: solo falla lo que depende del
    rol conectado. Un superusuario falla la comprobación del rol y, como tiene todos los
    privilegios, también la de los permisos sobre `audit_log`; nada más."""
    admin_url = make_url(PG_URL)
    password = admin_url.password or ""
    name = f"flowner_h7_pre_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(admin_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = admin_url.set(database=name).render_as_string(hide_password=False)
        command.upgrade(alembic_config(url), "head")

        env = dict(base_env, DATABASE_URL=url)
        report = preflight(env, secrets=(password,))
        assert not report.secrets_leaked
        assert "Traceback" not in report.out
        assert report.returncode == 1, report.out
        assert 1 <= len(report.failures) <= 2, report.out
        assert any("rol" in line.lower() for line in report.failures), report.out

        # Una migración pendiente suma otro fallo.
        command.downgrade(alembic_config(url), "0001")
        behind = preflight(env, secrets=(password,))
        assert behind.returncode == 1
        assert len(behind.failures) > len(report.failures), behind.out
        assert not behind.secrets_leaked
    finally:
        with admin_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin_engine.dispose()
