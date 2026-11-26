"""Los roles de `backend/sql/roles.sql`: `flowner_owner` (migraciones) y `flowner_app` (la app).

Los nombres reales de los roles se cambian por otros propios de cada ejecución (`owner_role` y
`app_role` del script), para no pisar roles que ya existan en el clúster de pruebas.
"""

import os
import subprocess

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, ProgrammingError

from tests.conftest import alembic_config
from tests.pgutil import ROLES_SQL, find_psql, plain_engine, run_roles_sql


def _alembic_head() -> str:
    """Revisión head de las migraciones, leída del script (no se fija a mano)."""
    return str(ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head())


TABLES = {
    "clients",
    "comments",
    "login_attempts",
    "pauses",
    "tasks",
    "test_runs",
    "user_sessions",
    "users",
}
CRUD = {"SELECT", "INSERT", "UPDATE", "DELETE"}
DENIED = "permission denied|permiso denegado|must be owner|debe ser due"
AUDIT_ROW = text(
    "INSERT INTO audit_log (action, detail, created_at) VALUES ('x', CAST('{}' AS json), now())"
)


def privileges(conn, role, table):
    return {
        priv
        for priv in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
        if conn.execute(
            text("SELECT has_table_privilege(:r, :t, :p)"), {"r": role, "t": table, "p": priv}
        ).scalar_one()
    }


def test_the_privilege_matrix_is_exact(role_db, role_engines):
    owner, _ = role_engines
    app_role = role_db.roles.app
    with owner.connect() as conn:
        for table in TABLES:
            assert privileges(conn, app_role, table) == CRUD, table
        assert privileges(conn, app_role, "audit_log") == {"SELECT", "INSERT"}
        assert privileges(conn, app_role, "alembic_version") == {"SELECT"}
        # Las secuencias: solo usarlas (nextval) y leerlas, nunca fijarlas.
        sequences = conn.execute(
            text("SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'")
        ).scalars()
        for seq in list(sequences):
            usage = text("SELECT has_sequence_privilege(:r, :s, 'USAGE')")
            update = text("SELECT has_sequence_privilege(:r, :s, 'UPDATE')")
            assert conn.execute(usage, {"r": app_role, "s": seq}).scalar_one()
            assert not conn.execute(update, {"r": app_role, "s": seq}).scalar_one()


def test_the_app_role_owns_nothing_and_has_no_special_attributes(role_db, role_engines):
    owner, _ = role_engines
    role = {"r": role_db.roles.app}
    with owner.connect() as conn:
        attrs = conn.execute(
            text(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, "
                "rolcanlogin FROM pg_roles WHERE rolname = :r"
            ),
            role,
        ).one()
        assert tuple(attrs) == (False, False, False, False, False, True)
        owned = conn.execute(
            text(
                "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                "WHERE r.rolname = :r"
            ),
            role,
        ).scalar_one()
        assert owned == 0
        member_of = conn.execute(
            text(
                "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
                "WHERE r.rolname = :r"
            ),
            role,
        ).scalar_one()
        assert member_of == 0


def test_the_tables_belong_to_the_owner_role_not_to_the_superuser(role_db, role_engines):
    owner, _ = role_engines
    with owner.connect() as conn:
        tables = set(
            conn.execute(
                text("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )
        assert tables == {role_db.roles.owner}
        functions = set(
            conn.execute(
                text(
                    "SELECT pg_get_userbyid(proowner) FROM pg_proc p JOIN pg_namespace n "
                    "ON n.oid = p.pronamespace WHERE n.nspname = 'public'"
                )
            ).scalars()
        )
        assert functions == {role_db.roles.owner}


def test_the_app_role_can_read_and_write_normal_tables(role_engines):
    _, app = role_engines
    with app.begin() as conn:
        client_id = conn.execute(
            text("INSERT INTO clients (name) VALUES ('Cliente de rol') RETURNING id")
        ).scalar_one()
        conn.execute(text("UPDATE clients SET is_active = false WHERE id = :i"), {"i": client_id})
        conn.execute(text("DELETE FROM clients WHERE id = :i"), {"i": client_id})
        conn.execute(AUDIT_ROW)
        assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar_one() >= 1
        assert (
            conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == _alembic_head()
        )


@pytest.mark.parametrize(
    "statement",
    [
        "DROP TABLE tasks",
        "DROP TABLE audit_log",
        "ALTER TABLE tasks ADD COLUMN extra integer",
        "ALTER TABLE audit_log DISABLE TRIGGER ALL",
        "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete",
        "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_truncate",
        "DROP TRIGGER audit_log_no_update_delete ON audit_log",
        "DROP FUNCTION audit_log_reject_change() CASCADE",
        "CREATE OR REPLACE FUNCTION audit_log_reject_change() RETURNS trigger AS "
        "$$ BEGIN RETURN NEW; END; $$ LANGUAGE plpgsql",
        "CREATE TABLE intruso (id integer)",
        "CREATE INDEX ix_intruso ON tasks (title)",
        "TRUNCATE tasks",
        "TRUNCATE audit_log",
        "UPDATE audit_log SET action = 'otra'",
        "DELETE FROM audit_log",
        "UPDATE alembic_version SET version_num = '0001'",
        "DELETE FROM alembic_version",
        "SET session_replication_role = replica",
        "ALTER TABLE tasks OWNER TO CURRENT_USER",
        "DROP SCHEMA public CASCADE",
        "CREATE ROLE intruso",
    ],
)
def test_the_app_role_cannot_do_ddl_or_touch_the_audit_protections(role_engines, statement):
    _, app = role_engines
    with app.begin() as conn:  # una fila para que los UPDATE/DELETE tengan algo que tocar
        conn.execute(AUDIT_ROW)
    with pytest.raises(DBAPIError, match=DENIED), app.begin() as conn:
        conn.execute(text(statement))


def test_the_database_is_closed_to_other_roles(role_db):
    other = role_db.roles.owner + "_x"
    admin = plain_engine(role_db.superuser_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE ROLE "{other}" LOGIN'))
            try:
                connect = text("SELECT has_database_privilege(:r, :d, 'CONNECT')")
                usage = text("SELECT has_schema_privilege(:r, 'public', 'USAGE')")
                assert not conn.execute(connect, {"r": other, "d": role_db.database}).scalar_one()
                assert not conn.execute(usage, {"r": other}).scalar_one()
            finally:
                conn.execute(text(f'DROP ROLE "{other}"'))
    finally:
        admin.dispose()


# --- Migraciones: solo con el dueño ------------------------------------------------------------


def test_migrations_only_run_with_the_owner(fresh_role_db):
    roles = fresh_role_db.roles
    # Con el rol de la app, bajar de versión falla y no cambia nada.
    with pytest.raises(ProgrammingError, match=DENIED):
        command.downgrade(alembic_config(fresh_role_db.app_url), "0001")
    engine = plain_engine(fresh_role_db.owner_url)
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert version == _alembic_head()
    finally:
        engine.dispose()
    # Con el dueño sí: baja, sube y los permisos del rol de la app siguen como estaban.
    command.downgrade(alembic_config(fresh_role_db.owner_url), "0001")
    command.upgrade(alembic_config(fresh_role_db.owner_url), "head")
    engine = plain_engine(fresh_role_db.owner_url)
    try:
        with engine.connect() as conn:
            assert privileges(conn, roles.app, "audit_log") == {"SELECT", "INSERT"}
            assert privileges(conn, roles.app, "test_runs") == CRUD
    finally:
        engine.dispose()


def test_the_app_role_cannot_create_the_schema_on_an_empty_database(empty_role_db):
    with pytest.raises(ProgrammingError, match=DENIED):
        command.upgrade(alembic_config(empty_role_db.app_url), "head")


def test_migrating_as_owner_after_roles_sql_and_rerunning_it(empty_role_db):
    """Orden inverso al recomendado: roles primero, migración después.

    Las tablas nuevas heredan permisos por ALTER DEFAULT PRIVILEGES, incluida `audit_log` con
    UPDATE/DELETE; volver a correr `roles.sql` (idempotente) los quita. Por eso el script debe
    correrse después de cada migración.
    """
    roles = empty_role_db.roles
    command.upgrade(alembic_config(empty_role_db.owner_url), "head")
    engine = plain_engine(empty_role_db.owner_url)
    try:
        with engine.connect() as conn:
            assert privileges(conn, roles.app, "tasks") == CRUD
            # Hallazgo: justo después de migrar, la app aún conserva UPDATE/DELETE en audit_log.
            assert {"UPDATE", "DELETE"} <= privileges(conn, roles.app, "audit_log")
        done = run_roles_sql(empty_role_db.database, roles)
        assert done.returncode == 0, done.stderr
        with engine.connect() as conn:
            assert privileges(conn, roles.app, "audit_log") == {"SELECT", "INSERT"}
            assert privileges(conn, roles.app, "alembic_version") == {"SELECT"}
    finally:
        engine.dispose()


def test_roles_sql_is_idempotent_and_keeps_the_data(fresh_role_db):
    owner = plain_engine(fresh_role_db.owner_url)
    try:
        with owner.begin() as conn:
            conn.execute(text("INSERT INTO clients (name) VALUES ('Sigue aquí')"))
        for _ in range(2):
            done = run_roles_sql(fresh_role_db.database, fresh_role_db.roles)
            assert done.returncode == 0, done.stderr
        with owner.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM clients")).scalar_one() == 1
            assert privileges(conn, fresh_role_db.roles.app, "audit_log") == {"SELECT", "INSERT"}
    finally:
        owner.dispose()


def test_roles_sql_refuses_without_passwords_or_on_the_wrong_database(pg_admin_url, role_db):
    """Con `set_passwords=1` hacen falta las tres contraseñas (sin él, los roles que ya existen
    conservan la suya: ver `test_pg_roles_passwords.py`).
    """
    psql = find_psql()
    assert psql is not None
    admin = make_url(pg_admin_url)
    base = [
        psql,
        *("-h", str(admin.host), "-p", str(admin.port), "-U", str(admin.username)),
        *("-d", role_db.database, "-X", "-v", "ON_ERROR_STOP=1"),
        *("-v", f"dbname={role_db.database}", "-v", "set_passwords=1"),
        *("-v", f"owner_role={role_db.roles.owner}", "-v", f"app_role={role_db.roles.app}"),
        *("-v", f"backup_role={role_db.roles.backup}"),
        *("-f", str(ROLES_SQL)),
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith("FLOWNER_")}
    env["PGPASSWORD"] = str(admin.password)
    done = subprocess.run(base, env=env, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
    assert "Faltan las variables de entorno" in done.stdout + done.stderr
    # Si solo falta la de copias, también se niega.
    env["FLOWNER_OWNER_PASSWORD"] = env["FLOWNER_APP_PASSWORD"] = "x"
    done = subprocess.run(base, env=env, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
    assert "FLOWNER_BACKUP_PASSWORD" in done.stdout + done.stderr
    # Con las tres contraseñas pero indicando otra base en dbname: se niega.
    env["FLOWNER_BACKUP_PASSWORD"] = "x"
    wrong = [*base]
    wrong[wrong.index(f"dbname={role_db.database}")] = "dbname=otra_base"
    done = subprocess.run(wrong, env=env, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
    assert "no es a la base indicada" in done.stdout + done.stderr
    # Los roles no se tocaron: la app sigue pudiendo conectarse con su clave de siempre.
    engine = plain_engine(role_db.app_url)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        engine.dispose()
