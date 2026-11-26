"""`roles.sql` (H8): membresías de los roles, INHERIT y código de salida cuando se niega.

Los roles de la base de cada prueba son los de `fresh_role_db` (borrados al terminar); el rol
extra que otorga membresías lleva el prefijo `flowner_h8t_` y se borra aquí.
"""

import dataclasses
import os
import secrets
import subprocess

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.conftest import PG_ADMIN_URL
from tests.pg.conftest import RoleDb
from tests.pgutil import ROLES_SQL, find_psql, plain_engine, run_roles_sql

pytestmark = pytest.mark.skipif(PG_ADMIN_URL is None, reason="Falta FLOWNER_TEST_DATABASE_URL")


def _admin(db: RoleDb):
    return plain_engine(db.superuser_url, isolation_level="AUTOCOMMIT")


def _memberships(conn, role: str) -> list[str]:
    return list(
        conn.execute(
            text(
                "SELECT r.rolname FROM pg_auth_members am "
                "JOIN pg_roles m ON m.oid = am.member JOIN pg_roles r ON r.oid = am.roleid "
                "WHERE m.rolname = :m ORDER BY r.rolname"
            ),
            {"m": role},
        ).scalars()
    )


def _inherit(conn, role: str) -> bool:
    return bool(
        conn.execute(
            text("SELECT rolinherit FROM pg_roles WHERE rolname = :r"), {"r": role}
        ).scalar_one()
    )


def test_roles_sql_revokes_extra_memberships_and_restores_inherit(fresh_role_db):
    db = fresh_role_db
    roles = db.roles
    grantor = f"flowner_h8t_g{secrets.token_hex(3)}"
    admin = _admin(db)
    try:
        with admin.connect() as conn:
            version = conn.execute(text("SHOW server_version_num")).scalar_one()
            conn.execute(text(f'GRANT pg_write_all_data TO "{roles.app}"'))
            conn.execute(text(f'GRANT pg_monitor TO "{roles.app}" WITH ADMIN OPTION'))
            conn.execute(text(f'GRANT pg_write_all_data TO "{roles.backup}"'))
            if int(version) >= 160000:
                # Una membresía otorgada por otro rol (no por el superusuario): también se revoca.
                conn.execute(text(f'CREATE ROLE "{grantor}" NOLOGIN'))
                conn.execute(text(f'GRANT pg_signal_backend TO "{grantor}" WITH ADMIN OPTION'))
                conn.execute(
                    text(f'GRANT pg_signal_backend TO "{roles.app}" GRANTED BY "{grantor}"')
                )
            conn.execute(text(f'ALTER ROLE "{roles.app}" NOINHERIT'))
            conn.execute(text(f'ALTER ROLE "{roles.backup}" NOINHERIT'))
            assert _memberships(conn, roles.app)  # la deriva existe
            assert not _inherit(conn, roles.app)

        done = run_roles_sql(db.database, roles)
        assert done.returncode == 0, done.stderr

        with admin.connect() as conn:
            assert _memberships(conn, roles.app) == []
            assert _memberships(conn, roles.backup) == ["pg_read_all_data"]
            assert _inherit(conn, roles.app) and _inherit(conn, roles.backup)
            assert _inherit(conn, roles.owner)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP ROLE IF EXISTS "{grantor}"'))
        admin.dispose()


def test_roles_sql_is_idempotent_with_the_memberships_already_right(fresh_role_db):
    db = fresh_role_db
    for _ in range(2):
        done = run_roles_sql(db.database, db.roles)
        assert done.returncode == 0, done.stderr
    admin = _admin(db)
    try:
        with admin.connect() as conn:
            assert _memberships(conn, db.roles.app) == []
            assert _memberships(conn, db.roles.backup) == ["pg_read_all_data"]
    finally:
        admin.dispose()


def test_roles_sql_exits_nonzero_when_it_refuses_a_superuser_role(fresh_role_db):
    db = fresh_role_db
    superuser_role = f"flowner_h8t_su{secrets.token_hex(3)}"
    admin = _admin(db)
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE ROLE "{superuser_role}" LOGIN SUPERUSER'))
        done = run_roles_sql(db.database, dataclasses.replace(db.roles, owner=superuser_role))
        output = done.stdout + done.stderr
        assert done.returncode != 0, output
        assert "SUPERUSER" in output and superuser_role in output
        with admin.connect() as conn:
            still = conn.execute(
                text("SELECT rolsuper FROM pg_roles WHERE rolname = :r"), {"r": superuser_role}
            ).scalar_one()
        assert still is True  # no se le quitó el atributo
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP ROLE IF EXISTS "{superuser_role}"'))
        admin.dispose()


def _psql_command(db: RoleDb, *, dbname: str, extra: list[str]) -> tuple[list[str], dict]:
    psql = find_psql()
    assert psql is not None
    admin = make_url(PG_ADMIN_URL)
    command = [
        psql,
        *("-h", str(admin.host), "-p", str(admin.port), "-U", str(admin.username)),
        *("-d", db.database, "-X", "-v", "ON_ERROR_STOP=1", "-v", f"dbname={dbname}"),
        *("-v", f"owner_role={db.roles.owner}", "-v", f"app_role={db.roles.app}"),
        *("-v", f"backup_role={db.roles.backup}"),
        *extra,
        *("-f", str(ROLES_SQL)),
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith("FLOWNER_")}
    env["PGPASSWORD"] = str(admin.password)
    return command, env


def test_roles_sql_exits_nonzero_on_the_wrong_database_and_on_missing_passwords(fresh_role_db):
    db = fresh_role_db
    command, env = _psql_command(db, dbname="otra_base", extra=[])
    done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
    assert done.returncode != 0 and "no es a la base indicada" in done.stdout + done.stderr

    command, env = _psql_command(db, dbname=db.database, extra=["-v", "set_passwords=1"])
    done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
    assert done.returncode != 0 and "Faltan las variables de entorno" in done.stdout + done.stderr
