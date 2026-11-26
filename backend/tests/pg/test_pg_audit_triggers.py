"""Los disparadores de `audit_log` en PostgreSQL: rechazan UPDATE, DELETE y TRUNCATE.

Se prueban con el superusuario de pruebas (que además es dueño de las tablas) y con el rol de la
app. Un superusuario puede saltarse los disparadores con `session_replication_role = replica`
o desactivándolos: por eso la app nunca se conecta como superusuario ni como dueño.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.pgutil import plain_engine

MESSAGE = "audit_log es de solo inserción"

INSERT = text(
    "INSERT INTO audit_log (action, detail, created_at) "
    "VALUES ('prueba', CAST('{}' AS json), now()) RETURNING id"
)


@pytest.fixture
def audit_id(engine):
    with engine.begin() as conn:
        return conn.execute(INSERT).scalar_one()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'otra' WHERE id = :id",
        "UPDATE audit_log SET action = action",  # aunque no cambie nada
        "DELETE FROM audit_log WHERE id = :id",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "TRUNCATE audit_log RESTART IDENTITY",
        "TRUNCATE users CASCADE",  # el CASCADE alcanza a audit_log por su clave foránea
    ],
)
def test_superuser_cannot_change_audit_log(engine, audit_id, statement):
    with pytest.raises(DBAPIError, match=MESSAGE), engine.begin() as conn:
        conn.execute(text(statement), {"id": audit_id})
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT action FROM audit_log WHERE id = :id"), {"id": audit_id}
            ).scalar_one()
            == "prueba"
        )


def test_insert_and_select_are_fine(engine, audit_id):
    with engine.begin() as conn:
        conn.execute(INSERT)
        assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar_one() == 2


def test_the_triggers_exist_with_the_expected_shape(engine):
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT tgname, tgtype, tgenabled FROM pg_trigger "
                "WHERE tgrelid = 'audit_log'::regclass AND NOT tgisinternal ORDER BY tgname"
            )
        ).all()
    by_name = {name: (tgtype, enabled) for name, tgtype, enabled in rows}
    assert set(by_name) == {"audit_log_no_truncate", "audit_log_no_update_delete"}
    assert all(enabled == "O" for _, enabled in by_name.values())  # O = activo siempre
    # tgtype: bit 1 = por fila, bit 2 = BEFORE, 8 = DELETE, 16 = UPDATE, 32 = TRUNCATE
    update_delete, truncate = (
        by_name["audit_log_no_update_delete"][0],
        by_name["audit_log_no_truncate"][0],
    )
    assert update_delete & 1 and update_delete & 2 and update_delete & 8 and update_delete & 16
    assert not update_delete & 4  # no actúa sobre INSERT
    assert truncate & 2 and truncate & 32 and not truncate & 1


def test_a_rolled_back_insert_leaves_no_row(engine):
    with engine.connect() as conn:
        conn.execute(INSERT)
        conn.rollback()
        assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar_one() == 0


def test_deleting_a_user_with_audit_rows_is_blocked_by_the_foreign_key(engine, users):
    with engine.begin() as conn:
        user_id = next(iter(users.values()))
        conn.execute(
            text(
                "INSERT INTO audit_log (user_id, action, detail, created_at) "
                "VALUES (:u, 'x', CAST('{}' AS json), now())"
            ),
            {"u": user_id},
        )
    with pytest.raises(DBAPIError, match="audit_log|violates"), engine.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})


# --- Con el rol de la app (flowner_app) --------------------------------------------------------


@pytest.fixture
def app_engine(role_db):
    engine = plain_engine(role_db.app_url)
    yield engine
    engine.dispose()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'otra'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "TRUNCATE users CASCADE",
    ],
)
def test_the_app_role_cannot_change_audit_log(role_db, app_engine, statement):
    # Antes que los disparadores actúan los permisos: el rol de la app no tiene UPDATE, DELETE
    # ni TRUNCATE en audit_log (y la prueba siguiente confirma que los disparadores siguen ahí).
    with app_engine.begin() as conn:
        conn.execute(INSERT)
    with pytest.raises(DBAPIError, match="permission denied|permiso denegado|solo inserción"):
        with app_engine.begin() as conn:
            conn.execute(text(statement))


def test_the_app_role_cannot_bypass_the_triggers(app_engine):
    with pytest.raises(DBAPIError, match="permission denied|permiso denegado"):
        with app_engine.begin() as conn:
            conn.execute(text("SET session_replication_role = replica"))
    with pytest.raises(DBAPIError, match="permission denied|must be owner|permiso denegado"):
        with app_engine.begin() as conn:
            conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER ALL"))
    with pytest.raises(DBAPIError, match="must be owner|permission denied|debe ser due"):
        with app_engine.begin() as conn:
            conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
