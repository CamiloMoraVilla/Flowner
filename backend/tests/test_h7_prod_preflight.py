"""`python -m app.ops.preflight`: cada comprobación por separado y el programa completo."""

import os
import secrets
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.config import Settings
from app.ops import preflight
from app.ops.certs import create_certificates
from app.ops.preflight import (
    Check,
    alembic_head,
    check_bind_host,
    check_certificate,
    check_database,
    check_environment,
    check_web_dir,
    run_preflight,
)

BACKEND = Path(__file__).resolve().parent.parent


def make_cfg(**overrides: object) -> Settings:
    """Configuración aislada del entorno y de `.env`."""
    base: dict[str, object] = {"app_env": "production", "bind_host": "127.0.0.1"}
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


@pytest.fixture
def certs_dir(tmp_path: Path) -> Path:
    create_certificates("127.0.0.1", [], tmp_path / "certs", ca_key_out=tmp_path / "autoridad")
    return tmp_path / "certs"


def cert_cfg(folder: Path, **overrides: object) -> Settings:
    return make_cfg(
        tls_cert_file=folder / "server.crt", tls_key_file=folder / "server.key", **overrides
    )


# --- Entorno y dirección --------------------------------------------------------------------------


def test_environment_must_be_production():
    assert check_environment(make_cfg()).ok
    failed = check_environment(make_cfg(app_env="development"))
    assert not failed.ok and "production" in failed.message


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "0:0:0:0:0:0:0:0"])  # noqa: S104
def test_bind_host_rejects_the_unspecified_address(host):
    result = check_bind_host(make_cfg(bind_host=host))
    assert not result.ok and "0.0.0.0" in result.message  # noqa: S104


@pytest.mark.parametrize("host", ["localhost", "flowner.interno", "", "10.8.0", "999.1.1.1"])
def test_bind_host_rejects_names_and_garbage(host):
    assert not check_bind_host(make_cfg(bind_host=host)).ok


@pytest.mark.parametrize("host", ["10.8.0.1", "127.0.0.1", "::1", "fd00::1"])
def test_bind_host_accepts_a_concrete_ip(host):
    result = check_bind_host(make_cfg(bind_host=host, port=8443))
    assert result.ok and host in result.message and "8443" in result.message


# --- Certificado ----------------------------------------------------------------------------------


def test_certificate_ok(certs_dir):
    [result] = check_certificate(cert_cfg(certs_dir))
    assert result.ok and "días" in result.message


def test_certificate_missing_files_say_which(tmp_path):
    [no_cert] = check_certificate(
        make_cfg(tls_cert_file=tmp_path / "no.crt", tls_key_file=tmp_path / "no.key")
    )
    assert not no_cert.ok and "El certificado no existe" in no_cert.message
    assert "app.ops.certs" in no_cert.message


def test_certificate_missing_key(certs_dir):
    (certs_dir / "server.key").unlink()
    [result] = check_certificate(cert_cfg(certs_dir))
    assert not result.ok and "La clave no existe" in result.message


def test_certificate_garbage_is_reported_without_contents(certs_dir):
    (certs_dir / "server.crt").write_text("basura-secreta")
    [result] = check_certificate(cert_cfg(certs_dir))
    assert not result.ok and "certificado" in result.message
    assert "basura-secreta" not in result.message


def test_certificate_garbage_key(certs_dir):
    (certs_dir / "server.key").write_text("no es una clave")
    [result] = check_certificate(cert_cfg(certs_dir))
    assert not result.ok and "clave privada" in result.message


def test_certificate_key_must_match(tmp_path, certs_dir):
    other = create_certificates("127.0.0.1", [], tmp_path / "otros")
    (certs_dir / "server.key").write_bytes(other.server_key.read_bytes())
    [result] = check_certificate(cert_cfg(certs_dir))
    assert not result.ok and "no corresponde" in result.message


def test_certificate_expiring_soon_fails(certs_dir, fake_clock):
    fake_clock.advance(days=340)  # quedan ~25 días
    [result] = check_certificate(cert_cfg(certs_dir))
    assert not result.ok and "vence en" in result.message


def test_certificate_with_more_than_thirty_days_passes(certs_dir, fake_clock):
    fake_clock.advance(days=330)  # quedan ~35 días
    assert check_certificate(cert_cfg(certs_dir))[0].ok


def test_expired_certificate_fails(certs_dir, fake_clock):
    fake_clock.advance(days=400)
    [result] = check_certificate(cert_cfg(certs_dir))
    assert not result.ok and "vencido" in result.message


# --- Interfaz compilada ---------------------------------------------------------------------------


def test_web_dir_needs_index_html(tmp_path):
    assert not check_web_dir(make_cfg(web_dir=tmp_path)).ok
    (tmp_path / "index.html").write_text("<html/>")
    assert check_web_dir(make_cfg(web_dir=tmp_path)).ok


# --- Base de datos --------------------------------------------------------------------------------


def test_sqlite_is_rejected_with_a_readable_message():
    [result] = check_database(make_cfg(database_url="sqlite:///./x.db"))
    assert not result.ok and "PostgreSQL" in result.message and "sqlite" in result.message


def test_invalid_database_url():
    [result] = check_database(make_cfg(database_url="esto no es una url"))
    assert not result.ok and "DATABASE_URL" in result.message


def test_unreachable_postgres_fails_without_leaking_the_password():
    secret = "ClaveSecretaDePrueba123"  # noqa: S105
    url = f"postgresql+psycopg://flowner_app:{secret}@127.0.0.1:1/flowner"
    [result] = check_database(make_cfg(database_url=url))
    assert not result.ok and "No se pudo conectar" in result.message
    assert secret not in result.message and secret not in repr(result)


def test_alembic_head_is_the_latest_revision():
    assert alembic_head() is not None


# --- Con PostgreSQL real --------------------------------------------------------------------------


@pytest.fixture
def pg_role(pg_admin_url: str, db_url: str) -> Iterator[Callable[[], tuple[str, str]]]:
    """Fábrica de roles de prueba con acceso a la base de la prueba; los borra al terminar."""
    created: list[str] = []
    admin = create_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    database = make_url(db_url).database

    def factory() -> tuple[str, str]:
        name = f"flowner_h7_role_{os.getpid()}_{len(created)}"
        password = secrets.token_urlsafe(12)
        with admin.connect() as conn:
            conn.execute(text(f"DROP ROLE IF EXISTS {name}"))
            conn.execute(text(f"CREATE ROLE {name} LOGIN PASSWORD '{password}'"))
            conn.execute(text(f'GRANT CONNECT ON DATABASE "{database}" TO {name}'))
        created.append(name)
        return name, password

    yield factory
    # Antes de borrar un rol hay que retirarle lo que tiene en la base de la prueba.
    own = create_engine(db_url, isolation_level="AUTOCOMMIT")
    with own.connect() as conn:
        for name in created:
            conn.execute(text(f"DROP OWNED BY {name}"))
    own.dispose()
    with admin.connect() as conn:
        for name in created:
            conn.execute(text(f"DROP ROLE IF EXISTS {name}"))
    admin.dispose()


def grant_read_write(db_url: str, role: str) -> None:
    """Como `roles.sql`: lectura y escritura en todo, pero solo leer e insertar en audit_log."""
    own = create_engine(db_url, isolation_level="AUTOCOMMIT")
    with own.connect() as conn:
        conn.execute(
            text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}")
        )
        conn.execute(text(f"REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON audit_log FROM {role}"))
    own.dispose()


def as_role(db_url: str, role: str, password: str) -> str:
    return (
        make_url(db_url).set(username=role, password=password).render_as_string(hide_password=False)
    )


def test_postgres_superuser_is_rejected(pg_admin_url, engine, db_url):
    results = check_database(make_cfg(database_url=db_url))
    by_name = {r.name: r for r in results}
    assert by_name["Base de datos"].ok
    assert not by_name["Rol de la base"].ok and "superusuario" in by_name["Rol de la base"].message
    assert by_name["Migraciones"].ok


def test_postgres_unprivileged_role_passes_everything(engine, db_url, pg_role):
    role, password = pg_role()
    grant_read_write(db_url, role)
    results = check_database(make_cfg(database_url=as_role(db_url, role, password)))
    assert [r.ok for r in results] == [True, True, True, True], results
    assert password not in " ".join(r.message for r in results)


@pytest.mark.parametrize("privilege", ["UPDATE", "DELETE", "TRUNCATE", "TRIGGER"])
def test_postgres_role_with_a_forbidden_audit_log_privilege_is_rejected(
    engine, db_url, pg_role, privilege
):
    role, password = pg_role()
    grant_read_write(db_url, role)
    own = create_engine(db_url, isolation_level="AUTOCOMMIT")
    with own.connect() as conn:
        conn.execute(text(f"GRANT {privilege} ON audit_log TO {role}"))
    own.dispose()
    results = check_database(make_cfg(database_url=as_role(db_url, role, password)))
    by_name = {r.name: r for r in results}
    audit = by_name["Permisos de audit_log"]
    assert not audit.ok and privilege in audit.message and "roles.sql" in audit.message
    assert by_name["Rol de la base"].ok  # el resto del rol está bien: la falla es solo esta


def test_postgres_superuser_also_fails_the_audit_log_check(pg_admin_url, engine, db_url):
    by_name = {r.name: r for r in check_database(make_cfg(database_url=db_url))}
    assert not by_name["Permisos de audit_log"].ok


def test_postgres_role_that_owns_the_tables_is_rejected(engine, db_url, pg_role):
    role, password = pg_role()
    own = create_engine(db_url, isolation_level="AUTOCOMMIT")
    with own.connect() as conn:
        for (table,) in conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).all():
            conn.execute(text(f'ALTER TABLE "{table}" OWNER TO {role}'))
    own.dispose()
    results = check_database(make_cfg(database_url=as_role(db_url, role, password)))
    by_name = {r.name: r for r in results}
    assert not by_name["Rol de la base"].ok and "dueño" in by_name["Rol de la base"].message


def test_postgres_unmigrated_database_is_rejected(db_url, pg_role):
    # Sin `engine` la base está vacía: ni siquiera existe la tabla de revisiones.
    role, password = pg_role()
    results = check_database(make_cfg(database_url=as_role(db_url, role, password)))
    by_name = {r.name: r for r in results}
    assert (
        not by_name["Migraciones"].ok and "alembic upgrade head" in by_name["Migraciones"].message
    )


def test_full_preflight_passes_with_everything_right(engine, db_url, pg_role, certs_dir, tmp_path):
    role, password = pg_role()
    grant_read_write(db_url, role)
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("<html/>")
    cfg = cert_cfg(
        certs_dir, database_url=as_role(db_url, role, password), web_dir=tmp_path / "dist"
    )
    results = run_preflight(cfg)
    assert all(r.ok for r in results), [r for r in results if not r.ok]
    assert {r.name for r in results} >= {
        "Entorno",
        "Base de datos",
        "Rol de la base",
        "Permisos de audit_log",
        "Migraciones",
        "Dirección de escucha",
        "Certificado TLS",
        "Interfaz compilada",
    }


# --- Conjunto y programa --------------------------------------------------------------------------


def test_run_preflight_reports_every_failure_not_just_the_first(tmp_path):
    cfg = make_cfg(
        app_env="development",
        database_url="sqlite:///./x.db",
        bind_host="0.0.0.0",  # noqa: S104
        tls_cert_file=tmp_path / "a.crt",
        tls_key_file=tmp_path / "a.key",
        web_dir=tmp_path,
    )
    results = run_preflight(cfg)
    assert [r.ok for r in results] == [False] * 4 + [True, False]
    assert len({r.name for r in results}) == 6


def test_report_prints_one_line_per_check(capsys):
    preflight.report([Check("Uno", True, "bien"), Check("Dos", False, "mal")])
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["OK    Uno: bien", "FALLA Dos: mal"]


def run_cli(**env: str) -> subprocess.CompletedProcess[str]:
    own_settings = {
        "APP_ENV", "DATABASE_URL", "BIND_HOST", "PORT", "TLS_CERT_FILE", "TLS_KEY_FILE",
        "WEB_DIR", "LOG_DIR", "RATE_LIMIT_PER_MINUTE", "MAX_SESSIONS_PER_USER",
    }  # fmt: skip
    clean = {k: v for k, v in os.environ.items() if k.upper() not in own_settings}
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "app.ops.preflight"],
        cwd=BACKEND,
        env={**clean, "PYTHONUTF8": "1", **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_cli_fails_readably_with_sqlite_wildcard_host_and_no_certificate(tmp_path):
    result = run_cli(
        APP_ENV="production",
        DATABASE_URL="sqlite:///./nada.db",
        BIND_HOST="0.0.0.0",  # noqa: S104
        TLS_CERT_FILE=str(tmp_path / "no.crt"),
        TLS_KEY_FILE=str(tmp_path / "no.key"),
        WEB_DIR=str(tmp_path),
    )
    assert result.returncode == 1, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    failing = [line for line in lines if line.startswith("FALLA")]
    assert len(failing) == 4  # base, dirección, certificado e interfaz
    assert any("PostgreSQL" in line for line in failing)
    assert any("0.0.0.0" in line for line in failing)  # noqa: S104
    assert any("certificado no existe" in line for line in failing)
    assert "Traceback" not in result.stdout + result.stderr
    assert "No se puede arrancar" in result.stderr


def test_cli_does_not_start_in_development(tmp_path):
    result = run_cli(APP_ENV="development", DATABASE_URL="sqlite:///./nada.db")
    assert result.returncode == 1
    assert "FALLA Entorno" in result.stdout


# --- Fix-A 10: clave de la autoridad, IP privada y atributos del rol ---------------------


def test_the_authority_key_next_to_the_server_certificate_fails(tmp_path):
    folder = tmp_path / "certs"
    create_certificates("127.0.0.1", [], folder)  # ca-key.pem queda junto al servidor
    result = preflight.check_ca_key_not_on_server(cert_cfg(folder))
    assert not result.ok and "saca la clave de la autoridad del servidor" in result.message
    assert str(folder / "ca-key.pem") in result.message
    failures = [r for r in run_preflight(cert_cfg(folder)) if r.name == "Clave de la autoridad"]
    assert failures and not failures[0].ok


def test_the_authority_key_elsewhere_passes(certs_dir):
    result = preflight.check_ca_key_not_on_server(cert_cfg(certs_dir))
    assert result.ok
    assert not (certs_dir / "ca-key.pem").exists()


@pytest.mark.parametrize("host", ["8.8.8.8", "93.184.216.34", "2001:4860:4860::8888", "100.64.0.1"])
def test_bind_host_rejects_public_addresses(host):
    result = check_bind_host(make_cfg(bind_host=host))
    assert not result.ok and "privada" in result.message


@pytest.mark.parametrize("host", ["10.8.0.1", "192.168.1.20", "172.16.5.4", "127.0.0.1", "::1"])
def test_bind_host_accepts_private_and_loopback_addresses(host):
    assert check_bind_host(make_cfg(bind_host=host)).ok


def _admin_exec(db_url: str, *statements: str) -> None:
    own = create_engine(db_url, isolation_level="AUTOCOMMIT")
    with own.connect() as conn:
        for statement in statements:
            conn.execute(text(statement))
    own.dispose()


def _by_name(db_url: str, role: str, password: str) -> dict[str, Check]:
    results = check_database(make_cfg(database_url=as_role(db_url, role, password)))
    return {r.name: r for r in results}


@pytest.mark.parametrize("attribute", ["CREATEROLE", "CREATEDB", "BYPASSRLS"])
def test_postgres_role_with_dangerous_attributes_is_rejected(engine, db_url, pg_role, attribute):
    role, password = pg_role()
    grant_read_write(db_url, role)
    _admin_exec(db_url, f"ALTER ROLE {role} {attribute}")
    by_name = _by_name(db_url, role, password)
    assert not by_name["Rol de la base"].ok and attribute in by_name["Rol de la base"].message
    assert by_name["Permisos de audit_log"].ok  # lo demás está bien


def test_postgres_role_that_is_a_member_of_the_table_owner_is_rejected(engine, db_url, pg_role):
    role, password = pg_role()
    owner, _ = pg_role()
    grant_read_write(db_url, role)
    tables = create_engine(db_url, isolation_level="AUTOCOMMIT")
    with tables.connect() as conn:
        names = [
            r[0]
            for r in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        ]
        for table in names:
            conn.execute(text(f'ALTER TABLE "{table}" OWNER TO {owner}'))
        conn.execute(text(f"GRANT {owner} TO {role}"))
    tables.dispose()
    by_name = _by_name(db_url, role, password)
    assert not by_name["Rol de la base"].ok
    assert (
        "miembro" in by_name["Rol de la base"].message
        and owner in by_name["Rol de la base"].message
    )


def test_postgres_role_with_column_update_privilege_on_audit_log_is_rejected(
    engine, db_url, pg_role
):
    role, password = pg_role()
    grant_read_write(db_url, role)
    _admin_exec(db_url, f"GRANT UPDATE (action) ON audit_log TO {role}")
    by_name = _by_name(db_url, role, password)
    audit = by_name["Permisos de audit_log"]
    assert not audit.ok and "UPDATE (por columnas)" in audit.message
    assert by_name["Rol de la base"].ok


def test_postgres_clean_role_still_passes_the_new_checks(engine, db_url, pg_role):
    role, password = pg_role()
    grant_read_write(db_url, role)
    by_name = _by_name(db_url, role, password)
    assert by_name["Rol de la base"].ok and by_name["Permisos de audit_log"].ok
