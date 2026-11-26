"""El rol de copias (`flowner_backup` en `roles.sql`): puede copiar y restaurar, no puede escribir.

Lo usan `BACKUP_PG_URL` (pg_dump diario) y `RESTORE_PG_URL` (la prueba mensual, que crea y borra
una base temporal `flowner_restoretest_*`).
"""

import os
import subprocess

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from tests.pgutil import find_pg_tool, plain_engine, role_url

DENIED = "permission denied|permiso denegado|must be owner|debe ser due"


@pytest.fixture
def backup_engine(role_db):
    engine = plain_engine(role_db.backup_url)
    yield engine
    engine.dispose()


def run_tool(name, url, *args):
    tool = find_pg_tool(name)
    if tool is None:
        pytest.skip(f"No se encontró {name}")
    parsed = make_url(url)
    env = {**os.environ, "PGPASSWORD": str(parsed.password)}
    return subprocess.run(  # noqa: S603  (rutas y argumentos fijos de la prueba)
        [tool, "-h", str(parsed.host), "-p", str(parsed.port), "-U", str(parsed.username), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_the_backup_role_has_exactly_the_attributes_it_needs(role_db, role_engines):
    owner, _ = role_engines
    with owner.connect() as conn:
        attrs = conn.execute(
            text(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, "
                "rolcanlogin, pg_has_role(rolname, 'pg_read_all_data', 'MEMBER') "
                "FROM pg_roles WHERE rolname = :r"
            ),
            {"r": role_db.roles.backup},
        ).one()
        assert tuple(attrs) == (False, True, False, False, False, True, True)
        owned = conn.execute(
            text(
                "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                "WHERE r.rolname = :r"
            ),
            {"r": role_db.roles.backup},
        ).scalar_one()
        assert owned == 0
        for table in ("audit_log", "tasks", "users"):
            for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER"):
                assert not conn.execute(
                    text("SELECT has_table_privilege(:r, :t, :p)"),
                    {"r": role_db.roles.backup, "t": table, "p": priv},
                ).scalar_one(), (table, priv)


def test_pg_dump_and_a_restore_test_database_round_trip(role_db, tmp_path):
    owner = plain_engine(role_db.owner_url)
    try:
        with owner.begin() as conn:
            conn.execute(text("INSERT INTO clients (name) VALUES ('Dentro de la copia')"))
            conn.execute(
                text(
                    "INSERT INTO audit_log (action, detail, created_at) "
                    "VALUES ('x', CAST('{}' AS json), now())"
                )
            )
    finally:
        owner.dispose()
    dump = tmp_path / "copia.dump"
    done = run_tool(
        "pg_dump",
        role_db.backup_url,
        *("-Fc", "--no-owner", "--no-privileges", "-f", str(dump), role_db.database),
    )
    assert done.returncode == 0, done.stderr
    listing = run_tool("pg_restore", role_db.backup_url, "--list", str(dump))
    assert listing.returncode == 0, listing.stderr
    assert "TABLE DATA public audit_log" in listing.stdout
    assert "TABLE DATA public clients" in listing.stdout

    # La prueba mensual: crear una base temporal con el mismo rol, restaurar, comprobar, borrar.
    temp = f"flowner_restoretest_{role_db.database[-8:]}"
    maintenance = plain_engine(
        role_url("postgres", role_db.roles, "backup"), isolation_level="AUTOCOMMIT"
    )
    try:
        with maintenance.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{temp}"'))
        try:
            restored = run_tool(
                "pg_restore",
                role_url(temp, role_db.roles, "backup"),
                *("--no-owner", "-d", temp, str(dump)),
            )
            assert restored.returncode == 0, restored.stderr
            check = plain_engine(role_url(temp, role_db.roles, "backup"))
            try:
                with check.connect() as conn:
                    assert conn.execute(text("SELECT count(*) FROM clients")).scalar_one() == 1
                    assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar_one() == 1
                    triggers = conn.execute(
                        text(
                            "SELECT count(*) FROM pg_trigger "
                            "WHERE tgrelid = 'audit_log'::regclass AND NOT tgisinternal"
                        )
                    ).scalar_one()
                    assert triggers == 2  # los disparadores viajan en la copia
            finally:
                check.dispose()
        finally:
            with maintenance.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{temp}" WITH (FORCE)'))
    finally:
        maintenance.dispose()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'otra'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "TRUNCATE tasks CASCADE",
        "INSERT INTO clients (name) VALUES ('Intruso')",
        "UPDATE users SET is_admin = true",
        "DELETE FROM users",
        "DROP TABLE tasks",
        "DROP TABLE audit_log",
        "ALTER TABLE audit_log DISABLE TRIGGER ALL",
        "ALTER TABLE tasks ADD COLUMN extra integer",
        "CREATE TABLE intruso (id integer)",
        "SET session_replication_role = replica",
        "CREATE ROLE intruso",
        "ALTER ROLE CURRENT_USER SUPERUSER",
    ],
)
def test_the_backup_role_cannot_write_or_alter_the_app_database(backup_engine, statement):
    with pytest.raises(DBAPIError, match=DENIED), backup_engine.begin() as conn:
        conn.execute(text(statement))


def test_the_backup_role_cannot_drop_the_app_database(role_db):
    maintenance = plain_engine(
        role_url("postgres", role_db.roles, "backup"), isolation_level="AUTOCOMMIT"
    )
    try:
        with pytest.raises(DBAPIError, match=DENIED), maintenance.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{role_db.database}"'))
    finally:
        maintenance.dispose()
