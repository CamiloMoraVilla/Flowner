"""`roles.sql`: contraseñas separadas de los permisos, roles SUPERUSER y registro del servidor.

Todos los roles de estas pruebas llevan el prefijo `flowner_h7fix_` y se borran al terminar.
"""

import os
import secrets
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from tests.conftest import PG_ADMIN_URL, pg_create_database, pg_drop_database
from tests.pgutil import ROLES_SQL, RoleSet, find_psql, plain_engine, role_url, url_for

pytestmark = pytest.mark.skipif(PG_ADMIN_URL is None, reason="Falta FLOWNER_TEST_DATABASE_URL")

PROJECT_DIR = Path(__file__).resolve().parents[3]


def run_roles(
    database: str,
    roles: RoleSet,
    *,
    passwords: dict[str, str] | None = None,
    set_passwords: bool = False,
    pgoptions: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Corre `roles.sql` como superusuario. `passwords` son las variables de entorno que se dan
    (por omisión, ninguna).
    """
    psql = find_psql()
    assert psql is not None
    admin = make_url(PG_ADMIN_URL)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FLOWNER_", "PGOPTIONS"))}
    env["PGPASSWORD"] = str(admin.password)
    if pgoptions:
        env["PGOPTIONS"] = pgoptions
    env.update(passwords or {})
    command = [
        psql,
        *("-h", str(admin.host), "-p", str(admin.port), "-U", str(admin.username)),
        *("-d", database, "-X", "-v", "ON_ERROR_STOP=1", "-v", f"dbname={database}"),
        *("-v", f"owner_role={roles.owner}", "-v", f"app_role={roles.app}"),
        *("-v", f"backup_role={roles.backup}"),
    ]
    if set_passwords:
        command += ["-v", "set_passwords=1"]
    command += ["-f", str(ROLES_SQL)]
    return subprocess.run(command, env=env, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603


def env_passwords(roles: RoleSet) -> dict[str, str]:
    return {
        "FLOWNER_OWNER_PASSWORD": roles.owner_password,
        "FLOWNER_APP_PASSWORD": roles.app_password,
        "FLOWNER_BACKUP_PASSWORD": roles.backup_password,
    }


def can_connect(database: str, role: str, password: str) -> bool:
    engine = plain_engine(url_for(database, role, password))
    try:
        with engine.connect() as connection:
            return connection.execute(text("SELECT 1")).scalar_one() == 1
    except OperationalError:
        return False
    finally:
        engine.dispose()


def drop_roles(*names: str) -> None:
    engine = plain_engine(PG_ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            for name in names:
                connection.execute(text(f'DROP ROLE IF EXISTS "{name}"'))
    finally:
        engine.dispose()


def role_exists(name: str) -> bool:
    engine = plain_engine(PG_ADMIN_URL)
    try:
        with engine.connect() as connection:
            return bool(
                connection.execute(
                    text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": name}
                ).first()
            )
    finally:
        engine.dispose()


@pytest.fixture
def database(pg_admin_url, pg_template):
    name = f"flowner_h7fix_roles_{os.getpid()}_{secrets.token_hex(3)}"
    pg_create_database(name, template=pg_template)
    roles = RoleSet.new()
    yield name, roles
    pg_drop_database(name)
    drop_roles(roles.backup, roles.app, roles.owner)


def test_roles_sql_is_a_psql_script_that_silences_the_log_first():
    lines = ROLES_SQL.read_text(encoding="utf-8").splitlines()
    text_ = "\n".join(line for line in lines if not line.startswith("--"))
    first_statement = text_.index("SET log_statement = 'none'")
    assert first_statement < text_.index("BEGIN;")
    assert first_statement < text_.index("CREATE ROLE")
    assert first_statement < text_.index("ALTER ROLE")


def test_new_roles_are_created_with_their_passwords(database):
    name, roles = database
    done = run_roles(name, roles, passwords=env_passwords(roles))
    assert done.returncode == 0, done.stderr
    assert can_connect(name, roles.owner, roles.owner_password)
    assert can_connect(name, roles.app, roles.app_password)
    assert can_connect(name, roles.backup, roles.backup_password)


def test_reapplying_permissions_needs_no_passwords_and_keeps_the_existing_ones(database):
    name, roles = database
    assert run_roles(name, roles, passwords=env_passwords(roles)).returncode == 0
    done = run_roles(name, roles)  # sin variables de entorno
    assert done.returncode == 0, done.stderr
    assert "Roles listos" in done.stdout
    assert can_connect(name, roles.app, roles.app_password)
    assert can_connect(name, roles.owner, roles.owner_password)


def test_other_passwords_in_the_environment_do_not_change_existing_roles(database):
    name, roles = database
    assert run_roles(name, roles, passwords=env_passwords(roles)).returncode == 0
    other = {k: secrets.token_urlsafe(12) for k in env_passwords(roles)}
    assert run_roles(name, roles, passwords=other).returncode == 0
    assert can_connect(name, roles.app, roles.app_password)  # la de siempre
    assert not can_connect(name, roles.app, other["FLOWNER_APP_PASSWORD"])


def test_set_passwords_changes_them(database):
    name, roles = database
    assert run_roles(name, roles, passwords=env_passwords(roles)).returncode == 0
    other = {k: secrets.token_urlsafe(12) for k in env_passwords(roles)}
    done = run_roles(name, roles, passwords=other, set_passwords=True)
    assert done.returncode == 0, done.stderr
    assert can_connect(name, roles.app, other["FLOWNER_APP_PASSWORD"])
    assert can_connect(name, roles.owner, other["FLOWNER_OWNER_PASSWORD"])
    assert can_connect(name, roles.backup, other["FLOWNER_BACKUP_PASSWORD"])
    assert not can_connect(name, roles.app, roles.app_password)


def test_set_passwords_without_every_variable_is_refused_and_changes_nothing(database):
    name, roles = database
    assert run_roles(name, roles, passwords=env_passwords(roles)).returncode == 0
    partial = {"FLOWNER_APP_PASSWORD": secrets.token_urlsafe(12)}
    done = run_roles(name, roles, passwords=partial, set_passwords=True)
    assert "Faltan las variables de entorno" in done.stdout + done.stderr
    assert can_connect(name, roles.app, roles.app_password)


def test_a_missing_role_without_its_password_is_refused_and_nothing_is_created(database):
    name, roles = database
    done = run_roles(name, roles, passwords={"FLOWNER_OWNER_PASSWORD": "x"})
    assert "Faltan las variables de entorno" in done.stdout + done.stderr
    assert not role_exists(roles.owner) and not role_exists(roles.app)
    # Un solo rol nuevo (los otros ya existen) también exige su contraseña.
    assert run_roles(name, roles, passwords=env_passwords(roles)).returncode == 0
    drop_roles_with_grants(name, roles.backup)
    done = run_roles(name, roles)
    assert "Faltan las variables de entorno" in done.stdout + done.stderr
    assert not role_exists(roles.backup)


def drop_roles_with_grants(database: str, role: str) -> None:
    engine = plain_engine(url_for(database), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP OWNED BY "{role}"'))
    finally:
        engine.dispose()
    drop_roles(role)


@pytest.mark.parametrize("which", ["owner", "app", "backup"])
def test_an_existing_superuser_role_is_refused_and_keeps_its_attribute(database, which):
    name, roles = database
    target = getattr(roles, which)
    engine = plain_engine(PG_ADMIN_URL, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.execute(text(f'CREATE ROLE "{target}" LOGIN SUPERUSER'))
    engine.dispose()
    done = run_roles(name, roles, passwords=env_passwords(roles))
    output = done.stdout + done.stderr
    assert "SUPERUSER" in output and target in output
    engine = plain_engine(PG_ADMIN_URL)
    with engine.connect() as connection:
        still = connection.execute(
            text("SELECT rolsuper FROM pg_roles WHERE rolname = :n"), {"n": target}
        ).scalar_one()
        others = connection.execute(
            text("SELECT count(*) FROM pg_roles WHERE rolname IN (:a, :b, :c)"),
            {"a": roles.owner, "b": roles.app, "c": roles.backup},
        ).scalar_one()
    engine.dispose()
    assert still is True  # no se le quitó el atributo
    assert others == 1  # y no se creó ni tocó ningún otro rol


# --- El registro del servidor no recibe las contraseñas -------------------------------------------


def _server_log() -> Path | None:
    path = PROJECT_DIR / "tools" / "postgres.log"
    return path if path.is_file() else None


def _log_size(path: Path) -> int:
    return path.stat().st_size


def _new_log_text(path: Path, start: int) -> str:
    with path.open("rb") as stream:
        stream.seek(start)
        return stream.read().decode("utf-8", errors="replace")


def test_passwords_never_reach_the_server_log_even_with_log_statement_all(database):
    log = _server_log()
    if log is None:
        pytest.skip("No se encontró tools/postgres.log")
    name, roles = database
    # Control: con log_statement=all una contraseña escrita en una sentencia SÍ queda en el log.
    probe = "ctrl-" + secrets.token_hex(8)
    probe_role = f"flowner_h7fix_probe_{secrets.token_hex(3)}"
    start = _log_size(log)
    admin = make_url(PG_ADMIN_URL)
    done = subprocess.run(  # noqa: S603
        [
            find_psql(),
            *("-h", str(admin.host), "-p", str(admin.port), "-U", str(admin.username)),
            *("-d", name, "-X", "-c", f"CREATE ROLE {probe_role} LOGIN PASSWORD '{probe}'"),
        ],
        env={**os.environ, "PGPASSWORD": str(admin.password), "PGOPTIONS": "-c log_statement=all"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    drop_roles(probe_role)
    assert done.returncode == 0, done.stderr
    if probe not in _new_log_text(log, start):
        pytest.skip("El clúster de pruebas no escribe las sentencias en tools/postgres.log")

    # El script, corrido con la misma configuración, no deja ninguna contraseña en el log.
    start = _log_size(log)
    done = run_roles(
        name, roles, passwords=env_passwords(roles), set_passwords=True,
        pgoptions="-c log_statement=all -c log_min_error_statement=debug1",
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    written = _new_log_text(log, start)
    for secret in env_passwords(roles).values():
        assert secret not in written
    # Y una falla durante el script tampoco: la sentencia fallida no se registra.
    bad = RoleSet.new()
    start = _log_size(log)
    run_roles(
        name,
        bad,
        passwords={"FLOWNER_OWNER_PASSWORD": bad.owner_password},
        pgoptions="-c log_statement=all",
    )
    assert bad.owner_password not in _new_log_text(log, start)
    drop_roles(bad.backup, bad.app, bad.owner)


def test_role_url_helper_still_works(database):
    name, roles = database
    assert run_roles(name, roles, passwords=env_passwords(roles)).returncode == 0
    assert can_connect(name, roles.app, roles.app_password)
    assert role_url(name, roles, "app").startswith("postgresql")
