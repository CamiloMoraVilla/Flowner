"""H7 · copias de seguridad en SQLite: copia, retención, restauración y prueba de restauración."""

import hashlib
import json
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import cli, clock
from app.models import AuditLog, Client, Task, User
from app.ops import backup, opsconfig, restore
from app.ops.opsconfig import OpsError, load_config
from app.ops.status import read_status_file

NOT_SYSTEM = lambda _path: False  # noqa: E731  # simula un disco externo
SECRET = "contrasena-super-secreta-777"  # noqa: S105  # nosec B105


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    monkeypatch.setattr(opsconfig, "ENV_FILE", tmp_path / "no-existe.env")
    for name in (
        "BACKUP_DIR",
        "PG_BIN_DIR",
        "BACKUP_PG_URL",
        "RESTORE_PG_URL",
        "DATABASE_URL",
        "STATUS_FILE",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def ext(tmp_path):
    directory = tmp_path / "externo"
    directory.mkdir()
    return directory


@pytest.fixture
def config(tmp_path, ext, db_url, engine):
    """Configuración con la base de pruebas migrada como origen y un «disco externo»."""
    return load_config(
        env={
            "BACKUP_DIR": str(ext),
            "DATABASE_URL": db_url,
            "STATUS_FILE": str(tmp_path / "estado.json"),
        },
        env_file=False,
    )


@pytest.fixture
def demo(engine, monkeypatch):
    """La base de pruebas con los datos de `seed-demo`."""
    monkeypatch.setattr(cli, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    assert cli.main(["seed-demo"]) == 0
    return engine


def _count(url_or_engine, model):
    from sqlalchemy import create_engine

    engine = create_engine(url_or_engine) if isinstance(url_or_engine, str) else url_or_engine
    with Session(engine) as db:
        total = db.scalar(select(func.count()).select_from(model))
    if isinstance(url_or_engine, str):
        engine.dispose()
    return total


def _sqlite_exec(url, *statements):
    path = url.removeprefix("sqlite:///")
    connection = sqlite3.connect(path)
    try:
        for statement in statements:
            connection.execute(statement)
        connection.commit()
    finally:
        connection.close()


# --- Copia -----------------------------------------------------------------------------------


def test_backup_creates_a_verified_sqlite_copy_with_checksum(config, ext, demo):
    result = backup.run_backup(config, drive_check=NOT_SYSTEM)

    # 2026-11-16 09:00 UTC es 04:00 en Bogotá.
    assert result.path == ext / "flowner-20261116-040000.sqlite"
    assert result.size == result.path.stat().st_size > 0
    sidecar = ext / "flowner-20261116-040000.sqlite.sha256"
    digest = hashlib.sha256(result.path.read_bytes()).hexdigest()
    assert sidecar.read_text(encoding="ascii") == f"{digest}  {result.path.name}\n"
    assert result.sha256 == digest
    assert sorted(p.name for p in ext.iterdir()) == [result.path.name, sidecar.name]
    assert _count(f"sqlite:///{result.path.as_posix()}", User) == 4


def test_backup_is_a_consistent_copy_while_the_source_is_open(config, ext, demo):
    """La copia en línea no se estorba con la base abierta y con una transacción de lectura."""
    with Session(demo) as db:
        db.scalar(select(func.count()).select_from(User))
        result = backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert _count(f"sqlite:///{result.path.as_posix()}", Task) == _count(demo, Task)


def test_two_backups_in_the_same_second_get_different_names(config, ext, demo):
    first = backup.run_backup(config, drive_check=NOT_SYSTEM)
    second = backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert first.path != second.path
    assert second.path.name == "flowner-20261116-040001.sqlite"


def test_backup_refuses_the_system_drive_and_writes_nothing(config, ext, demo):
    with pytest.raises(OpsError, match="unidad del sistema") as caught:
        backup.run_backup(config, drive_check=lambda _: True)
    assert caught.value.exit_code == 2
    assert list(ext.iterdir()) == []


def test_backup_never_falls_back_to_another_folder(config, tmp_path, demo):
    gone = tmp_path / "desconectado"
    unplugged = load_config(
        env={"BACKUP_DIR": str(gone), "DATABASE_URL": config.database_url}, env_file=False
    )
    with pytest.raises(OpsError, match="no está conectado") as caught:
        backup.run_backup(unplugged, drive_check=NOT_SYSTEM)
    assert caught.value.exit_code == 2
    assert not gone.exists()
    assert [p for p in tmp_path.rglob("flowner-*") if p.is_file()] == []


def test_failed_verification_leaves_no_official_file(config, ext, demo, monkeypatch):
    def broken(path):
        raise OpsError("La copia SQLite no pasó la verificación de integridad.")

    monkeypatch.setattr(backup, "check_sqlite_file", broken)
    with pytest.raises(OpsError, match="verificación"):
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert list(ext.iterdir()) == []


def test_missing_source_database_is_reported(tmp_path, ext):
    config = load_config(
        env={
            "BACKUP_DIR": str(ext),
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'nada.db').as_posix()}",
        },
        env_file=False,
    )
    with pytest.raises(OpsError, match="No existe la base SQLite"):
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert list(ext.iterdir()) == []


def test_check_sqlite_file_detects_garbage(tmp_path):
    bad = tmp_path / "mala.sqlite"
    bad.write_bytes(b"esto no es una base de datos" * 100)
    with pytest.raises(OpsError):
        backup.check_sqlite_file(bad)


# --- Línea de comandos y archivo de estado ---------------------------------------------------


@pytest.fixture
def cli_env(monkeypatch, config, db_url, ext, tmp_path):
    monkeypatch.setenv("BACKUP_DIR", str(ext))
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("STATUS_FILE", str(tmp_path / "estado.json"))
    monkeypatch.setattr(opsconfig, "is_on_system_drive", NOT_SYSTEM)
    return tmp_path / "estado.json"


def test_main_records_a_successful_backup(cli_env, ext, demo, capsys):
    assert backup.main([]) == 0
    assert "Copia lista: flowner-20261116-040000.sqlite" in capsys.readouterr().out
    state = read_status_file(cli_env)
    assert state["last_backup_ok"] is True
    assert state["last_backup_file"] == "flowner-20261116-040000.sqlite"
    assert state["last_backup_at"] == clock.now().isoformat()
    assert state["last_backup_size"] > 0
    assert state["last_error"] is None


def test_main_exit_code_2_and_status_when_the_folder_is_wrong(
    cli_env, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "desconectado"))
    assert backup.main([]) == 2
    assert "no está conectado" in capsys.readouterr().err
    state = read_status_file(cli_env)
    assert state["last_backup_ok"] is False
    assert "no está conectado" in state["last_error"]
    assert not (tmp_path / "desconectado").exists()


def test_main_refuses_the_system_drive(cli_env, monkeypatch, ext, capsys):
    monkeypatch.setattr(opsconfig, "is_on_system_drive", lambda _: True)
    assert backup.main([]) == 2
    assert "unidad del sistema" in capsys.readouterr().err
    assert list(ext.iterdir()) == []


def test_failure_after_a_success_keeps_the_last_good_date(
    cli_env, demo, monkeypatch, capsys, fake_clock
):
    assert backup.main([]) == 0
    good_at = read_status_file(cli_env)["last_backup_at"]
    fake_clock.advance(hours=24)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(Path(cli_env).parent / "no-existe.db"))
    assert backup.main([]) == 1
    state = read_status_file(cli_env)
    assert state["last_backup_ok"] is False
    assert state["last_backup_at"] == good_at
    assert "No existe la base SQLite" in state["last_error"]


def test_unexpected_errors_are_recorded_without_details(cli_env, demo, monkeypatch, capsys):
    def explode(*args, **kwargs):
        raise RuntimeError(f"fallo con {SECRET}")

    monkeypatch.setattr(backup, "run_backup", explode)
    assert backup.main([]) == 1
    output = capsys.readouterr()
    assert SECRET not in output.out + output.err
    state = read_status_file(cli_env)
    assert SECRET not in json.dumps(state)
    assert state["last_backup_ok"] is False


def test_main_rejects_arguments(capsys):
    assert backup.main(["--algo"]) == 1


# --- Retención -------------------------------------------------------------------------------


def _name(day: str, time: str = "020000", suffix: str = "dump") -> str:
    return f"flowner-{day.replace('-', '')}-{time}.{suffix}"


def _days(start: str, end: str) -> list[str]:
    from datetime import date, timedelta

    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return [(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)]


def test_select_to_keep_14_daily_8_weekly_12_monthly():
    # Una copia diaria durante más de un año, hasta el jueves 2026-11-19.
    names = [_name(day) for day in _days("2025-09-01", "2026-11-19")]
    keep = backup.select_to_keep(names)

    daily = set(_days("2026-11-06", "2026-11-19"))  # los últimos 14 días
    weekly = {  # la más reciente de cada una de las últimas 8 semanas ISO (la actual y 7 más)
        "2026-11-19",
        "2026-11-15",
        "2026-11-08",
        "2026-11-01",
        "2026-10-25",
        "2026-10-18",
        "2026-10-11",
        "2026-10-04",
    }
    monthly = {  # la más reciente de cada uno de los últimos 12 meses
        "2026-11-19",
        "2026-10-31",
        "2026-09-30",
        "2026-08-31",
        "2026-07-31",
        "2026-06-30",
        "2026-05-31",
        "2026-04-30",
        "2026-03-31",
        "2026-02-28",
        "2026-01-31",
        "2025-12-31",
    }
    assert keep == {_name(day) for day in daily | weekly | monthly}
    assert len(keep) == 14 + 5 + 11  # 14 diarias + 5 semanales + 11 mensuales aparte de ellas


def test_select_to_keep_keeps_only_the_latest_of_each_day():
    names = [_name("2026-11-18", "020000"), _name("2026-11-18", "230000"), _name("2026-11-19")]
    assert backup.select_to_keep(names) == {_name("2026-11-18", "230000"), _name("2026-11-19")}


def test_select_to_keep_with_few_backups_keeps_them_all():
    names = [_name(day) for day in _days("2026-11-10", "2026-11-19")]
    assert backup.select_to_keep(names) == set(names)


def test_select_to_keep_counts_periods_that_have_backups_not_calendar_time():
    """Un disco que estuvo desconectado meses no pierde todo: se cuenta desde las copias."""
    names = [_name(day) for day in _days("2025-01-01", "2025-01-20")]
    # Los últimos 14 días con copia (7 al 20) y la del domingo 5 (la más reciente de su semana).
    assert backup.select_to_keep(names) == {
        _name(day) for day in _days("2025-01-07", "2025-01-20")
    } | {_name("2025-01-05")}


def test_apply_retention_deletes_only_flowner_backups_and_their_checksums(tmp_path):
    directory = tmp_path / "copias"
    directory.mkdir()
    old = [_name(day, suffix="sqlite") for day in _days("2025-01-01", "2025-01-03")]
    recent = [_name(day, suffix="sqlite") for day in _days("2026-11-06", "2026-11-19")]
    for name in old + recent:
        (directory / name).write_bytes(b"x")
        (directory / (name + ".sha256")).write_text("abc  " + name)
    # Archivos ajenos o a medias: nunca se tocan.
    foreign = [
        "notas.txt",
        "flowner-20250101-020000.dump.partial",
        "flowner-latest.dump",
        "otra-flowner-20250101-020000.sqlite",
        "flowner-20250101-020000.sqlite.bak",
        "flowner-20250102-020000.txt",
    ]
    for name in foreign:
        (directory / name).write_bytes(b"x")
    (directory / "flowner-20240101-020000.sqlite.sha256").write_text("huérfana")

    deleted, error = backup.apply_retention(directory)

    assert error is None
    present = {p.name for p in directory.iterdir()}
    # 2025-01-01..03 son una copia por semana/mes: se conservan la última de la semana y del mes.
    kept_old = {_name("2025-01-03", suffix="sqlite")}
    assert (
        present
        == (
            {name for name in recent}
            | {name + ".sha256" for name in recent}
            | kept_old
            | {name + ".sha256" for name in kept_old}
            | set(foreign)
        )
        - set()
    )
    assert (directory / "flowner-20240101-020000.sqlite.sha256") not in directory.iterdir()
    assert all(p.suffix in (".sqlite", ".sha256") for p in deleted)


def test_apply_retention_never_deletes_the_newest(tmp_path):
    directory = tmp_path
    names = [_name(day, suffix="sqlite") for day in _days("2024-01-01", "2026-11-19")[::7]]
    for name in names:
        (directory / name).write_bytes(b"x")
    backup.apply_retention(directory)
    assert (directory / names[-1]).exists()


def test_run_backup_applies_retention(config, ext, demo):
    # Veinte días seguidos de octubre (el 1 fue jueves). Quedan los 14 últimos días con copia
    # y, de las semanas más viejas, la más reciente de cada una (4 y 11); se borran el resto.
    for day in _days("2026-10-01", "2026-10-20"):
        (ext / _name(day, suffix="sqlite")).write_bytes(b"x")
        (ext / (_name(day, suffix="sqlite") + ".sha256")).write_text("x")
    result = backup.run_backup(config, drive_check=NOT_SYSTEM)

    gone = ["2026-10-01", "2026-10-02", "2026-10-03", "2026-10-05", "2026-10-06", "2026-10-07"]
    for day in gone:
        assert not (ext / _name(day, suffix="sqlite")).exists()
        assert not (ext / (_name(day, suffix="sqlite") + ".sha256")).exists()
    for day in ("2026-10-04", "2026-10-08", "2026-10-11", "2026-10-20"):
        assert (ext / _name(day, suffix="sqlite")).exists()
    assert result.path.exists() and result.path.with_name(result.path.name + ".sha256").exists()
    assert len(result.deleted) == 12


# --- Restauración ----------------------------------------------------------------------------


@pytest.fixture
def made(config, demo):
    """Una copia ya hecha de la base con los datos de demostración."""
    return backup.run_backup(config, drive_check=NOT_SYSTEM).path


def test_round_trip_backup_restore_and_verify_with_demo_data(config, made, tmp_path, demo, capsys):
    target = f"sqlite:///{(tmp_path / 'restaurada.sqlite').as_posix()}"
    restore.restore_backup(config, made, target)

    restored = tmp_path / "restaurada.sqlite"
    assert restored.is_file() and not (tmp_path / "restaurada.sqlite.restoring").exists()
    for model in (User, Client, Task, AuditLog):
        assert _count(target, model) == _count(demo, model) > 0
    connection = sqlite3.connect(restored)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()

    result = restore.verify_backup(config)
    assert result.ok, [c for c in result.checks if not c.ok]
    assert [c.name for c in result.checks] == [
        "Restauración",
        "Revisión de Alembic",
        "Protecciones de audit_log",
        "audit_log es de solo inserción",
        "Claves foráneas",
        "Conteos de usuarios, tareas y clientes",
    ]
    assert result.backup == made


def test_verify_leaves_no_temporary_files(config, made):
    import tempfile

    before = set(Path(tempfile.gettempdir()).glob("flowner-restoretest-*"))
    assert restore.verify_backup(config).ok
    assert set(Path(tempfile.gettempdir()).glob("flowner-restoretest-*")) == before


def test_restore_refuses_a_target_with_tables(config, made, db_url):
    with pytest.raises(OpsError, match="ya tiene tablas"):
        restore.restore_backup(config, made, db_url)


def test_restore_replace_empty_schema_only_when_there_is_no_data(
    config, made, tmp_path, template_db
):
    """Una base migrada y vacía se reemplaza con la bandera; con datos, nunca."""
    from shutil import copyfile

    empty = tmp_path / "vacia.sqlite"
    copyfile(template_db, empty)
    url = f"sqlite:///{empty.as_posix()}"
    with pytest.raises(OpsError, match="ya tiene tablas"):
        restore.restore_backup(config, made, url)

    restore.restore_backup(config, made, url, replace_empty_schema=True)
    assert _count(url, User) == 4

    occupied = tmp_path / "con-datos.sqlite"
    copyfile(template_db, occupied)
    _sqlite_exec(f"sqlite:///{occupied.as_posix()}", "INSERT INTO clients (name) VALUES ('X')")
    with pytest.raises(OpsError, match="tiene datos"):
        restore.restore_backup(
            config, made, f"sqlite:///{occupied.as_posix()}", replace_empty_schema=True
        )
    assert _count(f"sqlite:///{occupied.as_posix()}", Client) == 1


def test_restore_accepts_an_empty_existing_file(config, made, tmp_path):
    target = tmp_path / "vacio.sqlite"
    target.write_bytes(b"")
    restore.restore_backup(config, made, f"sqlite:///{target.as_posix()}")
    assert _count(f"sqlite:///{target.as_posix()}", User) == 4


def test_restore_refuses_a_corrupted_copy_before_touching_the_target(config, made, tmp_path):
    with made.open("r+b") as stream:
        stream.seek(2048)
        stream.write(b"\x00corrupto\x00")
    target = tmp_path / "destino.sqlite"
    with pytest.raises(OpsError, match="SHA-256"):
        restore.restore_backup(config, made, f"sqlite:///{target.as_posix()}")
    assert not target.exists()


def test_restore_refuses_a_copy_without_checksum(config, made, tmp_path):
    made.with_name(made.name + ".sha256").unlink()
    with pytest.raises(OpsError, match="Falta la suma de verificación"):
        restore.restore_backup(config, made, f"sqlite:///{(tmp_path / 'd.sqlite').as_posix()}")


def test_restore_refuses_a_different_engine(config, made):
    with pytest.raises(OpsError, match="otro tipo de motor"):
        restore.restore_backup(config, made, "postgresql+psycopg://u@127.0.0.1:1/x")


def test_restore_validates_target_folder_and_role(config, made, tmp_path):
    with pytest.raises(OpsError, match="carpeta destino no existe"):
        restore.restore_backup(
            config, made, f"sqlite:///{(tmp_path / 'no' / 'd.sqlite').as_posix()}"
        )
    with pytest.raises(OpsError, match="rol"):
        restore.restore_backup(
            config, made, f"sqlite:///{(tmp_path / 'd.sqlite').as_posix()}", role="x; DROP"
        )


def test_failed_restore_leaves_no_partial_file(config, made, tmp_path, monkeypatch):
    target = tmp_path / "destino.sqlite"
    calls = {"n": 0}
    real = restore.check_sqlite_file

    def fail_second(path):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OpsError("integridad")
        real(path)

    monkeypatch.setattr(restore, "check_sqlite_file", fail_second)
    with pytest.raises(OpsError, match="integridad"):
        restore.restore_backup(config, made, f"sqlite:///{target.as_posix()}")
    assert not target.exists() and not list(tmp_path.glob("destino*"))


# --- Restauración por línea de comandos ------------------------------------------------------


def test_restore_cli_with_url_from_the_environment(cli_env, made, tmp_path, monkeypatch, capsys):
    target = f"sqlite:///{(tmp_path / 'cli.sqlite').as_posix()}"
    monkeypatch.setenv("RESTAURAR_A", target)
    assert restore.main(["--file", made.name, "--target-url-env", "RESTAURAR_A"]) == 0
    assert "Restauración lista" in capsys.readouterr().out
    assert _count(target, User) == 4


def test_restore_cli_requires_file_and_target(cli_env, capsys):
    with pytest.raises(SystemExit):
        restore.main(["--file", "x.sqlite"])
    assert "--target-url" in capsys.readouterr().err


def test_restore_cli_reports_missing_variable_and_missing_file(cli_env, capsys):
    assert restore.main(["--file", "x.sqlite", "--target-url-env", "NO_EXISTE"]) == 1
    assert "NO_EXISTE" in capsys.readouterr().err
    assert restore.main(["--file", "no-existe.sqlite", "--target-url", "sqlite:///x.db"]) == 1
    assert "No se encontró la copia" in capsys.readouterr().err


def test_restore_cli_never_prints_the_password(cli_env, made, monkeypatch, capsys):
    url = f"sqlite:///{made.parent.as_posix()}/no/x.sqlite"
    restore.main(["--file", made.name, "--target-url", url])
    # Aunque la URL traiga contraseña (PostgreSQL), el mensaje de éxito usa `redact_url`.
    assert SECRET not in capsys.readouterr().out
    assert SECRET not in opsconfig.redact_url(f"postgresql://u:{SECRET}@h/d")


def test_test_latest_cli_records_the_result(cli_env, made, capsys):
    assert restore.main(["--test-latest"]) == 0
    output = capsys.readouterr().out
    assert "OK    Revisión de Alembic" in output
    assert "FALLA" not in output
    state = read_status_file(cli_env)
    assert state["last_restore_test_ok"] is True
    assert state["last_restore_test_at"] == clock.now().isoformat()
    assert state["last_restore_test_error"] is None


def test_verify_with_a_named_file(cli_env, made, capsys):
    assert restore.main(["--verify", "--file", made.name]) == 0


def test_test_latest_fails_when_there_are_no_backups(cli_env, config, capsys):
    assert restore.main(["--test-latest"]) == 1
    assert "No hay ninguna copia" in capsys.readouterr().err
    state = read_status_file(cli_env)
    assert state["last_restore_test_ok"] is False
    assert "No hay ninguna copia" in state["last_restore_test_error"]


def test_test_latest_fails_when_the_disk_is_missing(cli_env, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "desconectado"))
    assert restore.main(["--test-latest"]) == 1
    assert "no está conectado" in capsys.readouterr().err


def test_test_latest_picks_the_newest_copy(config, made, ext, demo, fake_clock):
    fake_clock.advance(days=1)
    newer = backup.run_backup(config, drive_check=NOT_SYSTEM).path
    assert restore.latest_backup(config) == newer
    (ext / "flowner-20990101-000000.sqlite.partial").write_bytes(b"x")
    assert restore.latest_backup(config) == newer


# --- Fallos que la prueba de restauración debe detectar --------------------------------------


@pytest.mark.parametrize(
    ("break_statement", "failing_check"),
    [
        ("DROP TRIGGER audit_log_no_update", "Protecciones de audit_log"),
        ("DROP TRIGGER audit_log_no_delete", "audit_log es de solo inserción"),
        ("UPDATE alembic_version SET version_num = '0001'", "Revisión de Alembic"),
    ],
)
def test_verify_fails_when_the_copy_lost_a_protection_or_is_out_of_date(
    config, demo, db_url, break_statement, failing_check
):
    _sqlite_exec(db_url, break_statement)
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    result = restore.verify_backup(config)
    assert not result.ok
    assert failing_check in [c.name for c in result.checks if not c.ok]


def test_verify_fails_with_orphan_rows(config, demo, db_url):
    _sqlite_exec(
        db_url,
        "PRAGMA foreign_keys = OFF",
        "INSERT INTO comments (task_id, author_id, body, created_at) "
        "VALUES (9999, 1, 'huérfano', '2026-11-16 09:00:00')",
    )
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    result = restore.verify_backup(config)
    assert [c.name for c in result.checks if not c.ok] == ["Claves foráneas"]
    assert "comments" in next(c.detail for c in result.checks if not c.ok)


def test_verify_fails_when_the_copy_is_empty_but_the_source_has_data(config, engine, users):
    # Se copia la base sin usuarios y después el origen recibe uno: la copia debería tenerlo.
    _sqlite_exec(config.database_url, "DELETE FROM user_sessions", "DELETE FROM users")
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    with Session(engine) as db:
        db.add(User(name="Nuevo", email="nuevo@empresa.co", password_hash="x", is_admin=True))
        db.commit()
    result = restore.verify_backup(config)
    assert "Conteos de usuarios, tareas y clientes" in [c.name for c in result.checks if not c.ok]


def test_verify_skips_the_count_check_when_the_source_is_unavailable(config, made, ext):
    away = load_config(
        env={
            "BACKUP_DIR": str(ext),
            "DATABASE_URL": f"sqlite:///{(ext.parent / 'borrada.db').as_posix()}",
        },
        env_file=False,
    )
    result = restore.verify_backup(away)
    counts = result.checks[-1]
    assert counts.ok and counts.detail.startswith("Omitido")
    assert result.ok


def test_verify_detects_a_tampered_checksum(config, made):
    sidecar = made.with_name(made.name + ".sha256")
    sidecar.write_text("0" * 64 + f"  {made.name}\n", encoding="ascii")
    with pytest.raises(OpsError, match="SHA-256"):
        restore.verify_backup(config)


def test_audit_probe_does_not_touch_the_source(config, made, demo):
    before = _count(demo, AuditLog)
    assert restore.verify_backup(config).ok
    assert _count(demo, AuditLog) == before


# --- Herramientas externas: la contraseña solo viaja por el entorno --------------------------


def test_pg_tools_get_the_password_only_through_the_environment(tmp_path, monkeypatch):
    suffix = ".exe" if opsconfig.os.name == "nt" else ""
    (tmp_path / f"pg_dump{suffix}").write_bytes(b"")
    url = f"postgresql+psycopg://flowner:{SECRET}@127.0.0.1:5432/flowner"
    config = load_config(env={"PG_BIN_DIR": str(tmp_path), "BACKUP_PG_URL": url}, env_file=False)
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"], seen["env"] = command, kwargs["env"]
        return subprocess.CompletedProcess(command, 1, "", f"fallo de conexión con {SECRET}")

    monkeypatch.setattr(backup.subprocess, "run", fake_run)
    result = backup.run_tool(config, "pg_dump", ["--format=custom"], url)
    assert SECRET not in " ".join(seen["command"])
    assert seen["env"]["PGPASSWORD"] == SECRET
    message = backup.tool_failure("pg_dump", result, url).message
    assert SECRET not in message and "***" in message


def test_pg_backup_without_tools_explains_it(tmp_path, ext, monkeypatch):
    url = "postgresql+psycopg://flowner@127.0.0.1:5432/flowner"
    config = load_config(
        env={"BACKUP_DIR": str(ext), "BACKUP_PG_URL": url, "PG_BIN_DIR": str(tmp_path / "vacio")},
        env_file=False,
    )
    with pytest.raises(OpsError, match="No se encontró pg_dump"):
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert list(ext.iterdir()) == []


def test_timestamps_in_names_use_the_business_timezone():
    moment = datetime(2026, 11, 17, 3, 30, tzinfo=UTC)  # 22:30 del día 16 en Bogotá
    path = backup.next_free_name(Path("."), moment, "dump")
    assert path.name == "flowner-20261116-223000.dump"
