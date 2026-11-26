"""H7 · copias de seguridad en PostgreSQL real: copia, restauración y prueba de restauración.

Corre solo si hay un PostgreSQL de pruebas: con `FLOWNER_TEST_DATABASE_URL` (superusuario) o con
la contraseña de `tools\\pg-superuser.pw`, más las herramientas `pg_dump`/`pg_restore` (en
`tools\\postgres\\bin`, en `PG_BIN_DIR` o en el `PATH`). Usa bases propias `flowner_h7_backup_*`
y las borra al terminar.
"""

import os
import shutil
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import sessionmaker

from app import cli
from app.ops import backup, opsconfig, restore
from app.ops.opsconfig import OpsError, load_config
from app.ops.status import read_status_file

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
NOT_SYSTEM = lambda _path: False  # noqa: E731  # simula un disco externo
TABLES = ("users", "clients", "tasks", "pauses", "test_runs", "audit_log", "comments")


def _bin_dir() -> Path | None:
    candidates = []
    if os.environ.get("PG_BIN_DIR"):
        candidates.append(Path(os.environ["PG_BIN_DIR"]))
    candidates.append(PROJECT_DIR / "tools" / "postgres" / "bin")
    for candidate in candidates:
        if (candidate / "pg_dump.exe").is_file() or (candidate / "pg_dump").is_file():
            return candidate
    found = shutil.which("pg_dump")
    return Path(found).parent if found else None


def _superuser_url() -> URL | None:
    """URL del superusuario de pruebas hacia la base `postgres`, o `None` si no hay."""
    given = os.environ.get("FLOWNER_TEST_DATABASE_URL")
    if given:
        return make_url(given).set(drivername="postgresql+psycopg", database="postgres")
    password_file = PROJECT_DIR / "tools" / "pg-superuser.pw"
    if not password_file.is_file():
        return None
    return URL.create(
        "postgresql+psycopg",
        username="flowner_pg",
        password=password_file.read_text(encoding="utf-8").strip(),
        host="127.0.0.1",
        port=54329,
        database="postgres",
    )


@pytest.fixture(scope="module")
def pg_admin_url():
    url = _superuser_url()
    if url is None:
        pytest.skip(
            "No hay PostgreSQL de pruebas (FLOWNER_TEST_DATABASE_URL o tools/pg-superuser.pw)"
        )
    if _bin_dir() is None:
        pytest.skip("No se encontraron pg_dump/pg_restore")
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        pytest.skip("El PostgreSQL de pruebas no responde")
    finally:
        engine.dispose()
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="module")
def pg(pg_admin_url):
    """Ayudante para crear, consultar y borrar las bases `flowner_h7_backup_*` de las pruebas."""
    created: list[str] = []
    admin = create_engine(pg_admin_url, isolation_level="AUTOCOMMIT")

    class Helper:
        admin_url = pg_admin_url

        def url(self, name: str) -> str:
            return opsconfig.with_database(pg_admin_url, name)

        def new_name(self, suffix: str = "") -> str:
            name = f"flowner_h7_backup_{uuid.uuid4().hex[:8]}{suffix}"
            created.append(name)
            return name

        def create(self, template: str | None = None) -> str:
            name = self.new_name()
            clause = f' TEMPLATE "{template}"' if template else ""
            with admin.connect() as connection:
                connection.execute(text(f'CREATE DATABASE "{name}"{clause}'))
            return name

        def exists(self, name: str) -> bool:
            with admin.connect() as connection:
                return bool(
                    connection.execute(
                        text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
                    ).first()
                )

        def names_like(self, pattern: str) -> list[str]:
            with admin.connect() as connection:
                rows = connection.execute(
                    text("SELECT datname FROM pg_database WHERE datname LIKE :p"), {"p": pattern}
                )
                return [row[0] for row in rows]

        def query(self, name: str, sql: str):
            engine = create_engine(self.url(name))
            try:
                with engine.begin() as connection:
                    result = connection.execute(text(sql))
                    return list(result) if result.returns_rows else None
            finally:
                engine.dispose()

        def counts(self, name: str) -> dict[str, int]:
            return {
                table: self.query(name, f"SELECT count(*) FROM {table}")[0][0]  # noqa: S608
                for table in TABLES
            }

        def migrate(self, name: str) -> None:
            config = Config(str(BACKEND_DIR / "alembic.ini"))
            config.set_main_option("sqlalchemy.url", self.url(name).replace("%", "%%"))
            command.upgrade(config, "head")

    yield Helper()
    with admin.connect() as connection:
        for name in created:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="module")
def source(pg):
    """Una base PostgreSQL migrada con Alembic y llena con los datos de `seed-demo`."""
    name = pg.create()
    pg.migrate(name)
    engine = create_engine(pg.url(name))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
        cli.seed_demo()
    engine.dispose()
    return name


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    monkeypatch.setattr(opsconfig, "ENV_FILE", tmp_path / "no-existe.env")
    for key in ("BACKUP_DIR", "BACKUP_PG_URL", "RESTORE_PG_URL", "DATABASE_URL", "STATUS_FILE"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def ext(tmp_path):
    directory = tmp_path / "externo"
    directory.mkdir()
    return directory


def _config(pg, ext, tmp_path, name):
    return load_config(
        env={
            "BACKUP_DIR": str(ext),
            "PG_BIN_DIR": str(_bin_dir()),
            "BACKUP_PG_URL": pg.url(name),
            "RESTORE_PG_URL": pg.admin_url,
            "DATABASE_URL": pg.url(name),
            "STATUS_FILE": str(tmp_path / "estado.json"),
        },
        env_file=False,
    )


@pytest.fixture
def config(pg, source, ext, tmp_path):
    return _config(pg, ext, tmp_path, source)


def test_pg_round_trip_backup_restore_and_verify(pg, source, config, ext):
    result = backup.run_backup(config, drive_check=NOT_SYSTEM)

    assert result.path.name == "flowner-20261116-040000.dump"
    assert result.path.stat().st_size > 0
    assert (ext / (result.path.name + ".sha256")).is_file()
    assert sorted(p.name for p in ext.iterdir()) == [result.path.name, result.path.name + ".sha256"]

    target = pg.new_name("_restaurada")
    restore.restore_backup(config, result.path, pg.url(target))
    original = pg.counts(source)
    assert original["users"] == 4 and original["tasks"] > 0 and original["audit_log"] > 0
    assert pg.counts(target) == original
    assert pg.query(target, "SELECT version_num FROM alembic_version") == pg.query(
        source, "SELECT version_num FROM alembic_version"
    )

    outcome = restore.verify_backup(config)
    assert outcome.ok, [c for c in outcome.checks if not c.ok]
    assert [c.name for c in outcome.checks][:2] == ["Restauración", "Revisión de Alembic"]
    # La base temporal de la prueba ya no existe.
    assert pg.names_like("flowner_restoretest_20261116%") == []


def test_pg_restored_copy_keeps_the_audit_protections(pg, source, config):
    path = backup.run_backup(config, drive_check=NOT_SYSTEM).path
    target = pg.new_name("_auditoria")
    restore.restore_backup(config, path, pg.url(target))
    triggers = {
        row[0]
        for row in pg.query(
            target,
            "SELECT tgname FROM pg_trigger WHERE tgrelid = 'audit_log'::regclass "
            "AND NOT tgisinternal",
        )
    }
    assert triggers == {"audit_log_no_update_delete", "audit_log_no_truncate"}


def test_pg_restore_refuses_a_database_with_tables(pg, source, config):
    path = backup.run_backup(config, drive_check=NOT_SYSTEM).path
    with pytest.raises(OpsError, match="ya tiene tablas"):
        restore.restore_backup(config, path, pg.url(source))
    with pytest.raises(OpsError, match="tiene datos"):
        restore.restore_backup(config, path, pg.url(source), replace_empty_schema=True)
    assert pg.counts(source)["users"] == 4  # no se tocó


def test_pg_restore_replaces_an_empty_migrated_schema_when_asked(pg, config, source):
    path = backup.run_backup(config, drive_check=NOT_SYSTEM).path
    empty = pg.create()
    pg.migrate(empty)
    with pytest.raises(OpsError, match="ya tiene tablas"):
        restore.restore_backup(config, path, pg.url(empty))
    restore.restore_backup(config, path, pg.url(empty), replace_empty_schema=True)
    assert pg.counts(empty) == pg.counts(source)


def test_pg_restore_creates_the_target_database_and_accepts_a_role(pg, config, source):
    path = backup.run_backup(config, drive_check=NOT_SYSTEM).path
    target = pg.new_name("_nueva")
    assert not pg.exists(target)
    restore.restore_backup(config, path, pg.url(target), role=make_url(pg.admin_url).username)
    assert pg.exists(target) and pg.counts(target)["users"] == 4

    other = pg.new_name("_sin_rol")
    with pytest.raises(OpsError, match="pg_restore falló"):
        restore.restore_backup(config, path, pg.url(other), role="rol_que_no_existe")
    # La restauración va en una sola transacción: no queda nada a medias.
    assert pg.query(other, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")[0][0] == 0


def test_pg_verify_fails_when_a_protection_is_missing(pg, source, ext, tmp_path):
    clone = pg.create(template=source)
    pg.query(clone, "DROP TRIGGER audit_log_no_truncate ON audit_log")
    config = _config(pg, ext, tmp_path, clone)
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    outcome = restore.verify_backup(config)
    assert not outcome.ok
    assert [c.name for c in outcome.checks if not c.ok] == ["Protecciones de audit_log"]


def test_pg_verify_fails_when_audit_rows_can_be_changed(pg, source, ext, tmp_path):
    clone = pg.create(template=source)
    pg.query(clone, "DROP TRIGGER audit_log_no_update_delete ON audit_log")
    config = _config(pg, ext, tmp_path, clone)
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    failed = [c.name for c in restore.verify_backup(config).checks if not c.ok]
    assert "audit_log es de solo inserción" in failed
    assert "Protecciones de audit_log" in failed


def test_pg_verify_fails_when_the_copy_is_out_of_date(pg, source, ext, tmp_path):
    clone = pg.create(template=source)
    pg.query(clone, "UPDATE alembic_version SET version_num = '0001'")
    config = _config(pg, ext, tmp_path, clone)
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert [c.name for c in restore.verify_backup(config).checks if not c.ok] == [
        "Revisión de Alembic"
    ]


def test_pg_backup_failure_is_clear_and_leaves_nothing(pg, ext, tmp_path):
    fake_password = "clave-que-no-debe-salir-42"  # noqa: S105
    url = URL.create(
        "postgresql+psycopg",
        username="flowner_pg",
        password=fake_password,
        host="127.0.0.1",
        port=54329,
        database="flowner_h7_backup_no_existe",
    ).render_as_string(hide_password=False)
    config = load_config(
        env={
            "BACKUP_DIR": str(ext),
            "PG_BIN_DIR": str(_bin_dir()),
            "BACKUP_PG_URL": url,
            "STATUS_FILE": str(tmp_path / "estado.json"),
        },
        env_file=False,
    )
    with pytest.raises(OpsError) as caught:
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert "pg_dump falló" in caught.value.message
    assert fake_password not in caught.value.message
    assert list(ext.iterdir()) == []


def test_pg_command_line_flow_with_status_and_no_secrets(
    pg, source, ext, tmp_path, monkeypatch, capsys
):
    status_file = tmp_path / "estado.json"
    admin_password = make_url(pg.admin_url).password
    for key, value in {
        "BACKUP_DIR": str(ext),
        "PG_BIN_DIR": str(_bin_dir()),
        "BACKUP_PG_URL": pg.url(source),
        "RESTORE_PG_URL": pg.admin_url,
        "STATUS_FILE": str(status_file),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(opsconfig, "is_on_system_drive", NOT_SYSTEM)

    assert backup.main([]) == 0
    assert restore.main(["--test-latest"]) == 0
    target = pg.new_name("_cli")
    monkeypatch.setenv("DESTINO_RESTAURAR", pg.url(target))
    dump = next(p.name for p in ext.iterdir() if p.suffix == ".dump")
    assert restore.main(["--file", dump, "--target-url-env", "DESTINO_RESTAURAR"]) == 0

    output = capsys.readouterr()
    assert admin_password not in output.out + output.err
    state = read_status_file(status_file)
    assert state["last_backup_ok"] is True and state["last_restore_test_ok"] is True
    assert admin_password not in status_file.read_text(encoding="utf-8")
    assert pg.counts(target)["users"] == 4


def test_pg_restore_cli_refuses_a_non_empty_target(pg, source, ext, tmp_path, monkeypatch, capsys):
    status_file = tmp_path / "estado.json"
    for key, value in {
        "BACKUP_DIR": str(ext),
        "PG_BIN_DIR": str(_bin_dir()),
        "BACKUP_PG_URL": pg.url(source),
        "STATUS_FILE": str(status_file),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(opsconfig, "is_on_system_drive", NOT_SYSTEM)
    assert backup.main([]) == 0
    dump = next(p.name for p in ext.iterdir() if p.suffix == ".dump")
    assert restore.main(["--file", dump, "--target-url", pg.url(source)]) == 1
    assert "ya tiene tablas" in capsys.readouterr().err


def test_pg_copy_excludes_the_data_of_sessions_and_login_attempts(pg, source, config):
    """Fix-A 11(c): las tablas van en la copia pero vacías; la base de origen conserva sus filas."""
    pg.query(
        source,
        "INSERT INTO user_sessions (user_id, token_hash, csrf_token, created_at, last_seen_at) "
        "SELECT id, 'h' || id, 'c', now(), now() FROM users",
    )
    pg.query(
        source,
        "INSERT INTO login_attempts (email, ip, succeeded, created_at) "
        "VALUES ('a@b.co', '1.2.3.4', false, now())",
    )
    try:
        path = backup.run_backup(config, drive_check=NOT_SYSTEM).path
        target = pg.new_name("_sin_sesiones")
        restore.restore_backup(config, path, pg.url(target))
        assert pg.query(target, "SELECT count(*) FROM user_sessions")[0][0] == 0
        assert pg.query(target, "SELECT count(*) FROM login_attempts")[0][0] == 0
        assert pg.counts(target)["users"] == 4  # el resto sí va
        assert pg.query(source, "SELECT count(*) FROM user_sessions")[0][0] == 4
        outcome = restore.verify_backup(config)
        assert outcome.ok, [c for c in outcome.checks if not c.ok]
    finally:
        pg.query(source, "DELETE FROM user_sessions")
        pg.query(source, "DELETE FROM login_attempts")


def test_pg_backup_needs_pg_bin_dir_in_production(pg, source, ext, tmp_path):
    config = load_config(
        env={
            "APP_ENV": "production",
            "BACKUP_DIR": str(ext),
            "BACKUP_PG_URL": pg.url(source),
            "STATUS_FILE": str(tmp_path / "estado.json"),
        },
        env_file=False,
    )
    with pytest.raises(OpsError, match="PG_BIN_DIR") as error:
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert error.value.exit_code == 2
    assert [p.name for p in ext.iterdir()] == []
