"""Fix-A 11 y 14: operación de copias (herramientas, entorno, exclusiones, reloj, bloqueo)."""

# ruff: noqa: F811  (los fixtures importados se redefinen como variables locales en algunas pruebas)

import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import text

from app import clock
from app.ops import backup, opsconfig, restore, status
from app.ops.opsconfig import OpsError, load_config
from app.ops.status import compute_status, read_status_file, update_status_file

# Fixtures y utilidades de las pruebas de copias en SQLite (config, ext, demo, made, cli_env...).
from tests.test_h7_backup_sqlite import (  # noqa: F401
    NOT_SYSTEM,
    cli_env,
    config,
    demo,
    ext,
    isolated_env,
    made,
)

# Con FLOWNER_TEST_DATABASE_URL la base de pruebas es PostgreSQL; estas pruebas usan la base como
# un archivo SQLite (la parte de PostgreSQL de las copias está en test_h7_backup_pg.py).
pytestmark = pytest.mark.sqlite_only

EXE = ".exe" if os.name == "nt" else ""


def _tool(folder: Path, name: str = "pg_dump") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}{EXE}"
    path.write_bytes(b"")
    return path


# --- (a) PG_BIN_DIR obligatorio en producción; el PATH sin la carpeta actual ---


def test_production_requires_pg_bin_dir_and_never_searches_the_path(tmp_path, monkeypatch):
    _tool(tmp_path / "enelpath")
    monkeypatch.setenv("PATH", str(tmp_path / "enelpath"))
    config = load_config(env={"APP_ENV": "production"}, env_file=False)
    with pytest.raises(OpsError, match="PG_BIN_DIR") as error:
        opsconfig.find_pg_tool(config, "pg_dump")
    assert error.value.exit_code == 2


def test_production_requires_an_absolute_existing_pg_bin_dir(tmp_path):
    relative = load_config(env={"APP_ENV": "production", "PG_BIN_DIR": "bin"}, env_file=False)
    with pytest.raises(OpsError, match="absoluta") as error:
        opsconfig.find_pg_tool(relative, "pg_dump")
    assert error.value.exit_code == 2
    missing = load_config(
        env={"APP_ENV": "production", "PG_BIN_DIR": str(tmp_path / "no-existe")}, env_file=False
    )
    with pytest.raises(OpsError, match="no existe") as error:
        opsconfig.find_pg_tool(missing, "pg_dump")
    assert error.value.exit_code == 2


def test_production_uses_the_configured_folder(tmp_path):
    tool = _tool(tmp_path / "pg")
    config = load_config(
        env={"APP_ENV": "production", "PG_BIN_DIR": str(tmp_path / "pg")}, env_file=False
    )
    assert opsconfig.find_pg_tool(config, "pg_dump") == str(tool)


def test_app_env_comes_from_the_env_file_too(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("APP_ENV=development\n", encoding="utf-8")
    assert load_config(env={}, env_file=env_file).production is False
    assert load_config(env={}, env_file=False).production is True  # sin APP_ENV: producción


def test_development_searches_the_path_but_never_the_current_folder(tmp_path, monkeypatch):
    elsewhere, trap, good = tmp_path / "otro", tmp_path / "trampa", tmp_path / "bueno"
    elsewhere.mkdir()
    _tool(trap)
    monkeypatch.chdir(trap)
    config = load_config(env={"APP_ENV": "development"}, env_file=False)

    # La herramienta solo está en la carpeta actual (y en una entrada relativa del PATH): no vale.
    monkeypatch.setenv("PATH", os.pathsep.join([str(elsewhere), ".", "", "relativa"]))
    with pytest.raises(OpsError, match="No se encontró pg_dump"):
        opsconfig.find_pg_tool(config, "pg_dump")
    # Tampoco si la carpeta actual figura (con ruta absoluta) en el PATH.
    monkeypatch.setenv("PATH", os.pathsep.join([str(elsewhere), str(trap)]))
    with pytest.raises(OpsError, match="No se encontró pg_dump"):
        opsconfig.find_pg_tool(config, "pg_dump")
    # Una carpeta absoluta distinta del PATH sí.
    tool = _tool(good)
    monkeypatch.setenv("PATH", os.pathsep.join([str(elsewhere), str(good)]))
    assert opsconfig.find_pg_tool(config, "pg_dump") == str(tool)


# --- (b) El hijo no hereda el entorno del proceso ---


def test_pg_env_does_not_copy_the_process_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:secreto-del-servicio@h/d")
    monkeypatch.setenv("SECRET_KEY", "clave-del-servicio")
    monkeypatch.setenv("BACKUP_PG_URL", "postgresql://u:otra-clave@h/d")
    monkeypatch.setenv("PGPASSWORD", "heredada")
    env = opsconfig.pg_env("postgresql+psycopg://flowner:laclave@127.0.0.1:5432/mi_base")
    assert "PATH" in env and ("SystemRoot" in env or os.name != "nt")
    assert env["PGPASSWORD"] == "laclave"  # la de la URL manda sobre la heredada
    assert not {"DATABASE_URL", "SECRET_KEY", "BACKUP_PG_URL"} & set(env)
    assert "secreto-del-servicio" not in " ".join(env.values())
    allowed = {
        "SystemRoot",
        "SystemDrive",
        "windir",
        "PATH",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "PGPASSFILE",
        "PGSSLROOTCERT",
        "PGHOST",
        "PGPORT",
        "PGUSER",
        "PGPASSWORD",
        "PGDATABASE",
        "PGSSLMODE",
        "PGCONNECT_TIMEOUT",
    }
    assert {k.upper() for k in env} <= {name.upper() for name in allowed}


def test_pg_env_passes_only_the_inherited_password_when_the_url_has_none(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "heredada")
    assert opsconfig.pg_env("postgresql+psycopg://u@h/d")["PGPASSWORD"] == "heredada"
    monkeypatch.delenv("PGPASSWORD")
    assert "PGPASSWORD" not in opsconfig.pg_env("postgresql+psycopg://u@h/d")


def test_the_child_process_gets_the_minimal_environment(tmp_path, monkeypatch):
    _tool(tmp_path / "pg")
    monkeypatch.setenv("SECRET_KEY", "clave-del-servicio")
    url = "postgresql+psycopg://flowner:laclave@127.0.0.1:5432/flowner"
    config = load_config(
        env={"APP_ENV": "production", "PG_BIN_DIR": str(tmp_path / "pg"), "BACKUP_PG_URL": url},
        env_file=False,
    )
    seen = {}

    def fake_run(command, **kwargs):
        seen["env"] = kwargs["env"]
        return backup.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(backup.subprocess, "run", fake_run)
    backup.run_tool(config, "pg_dump", ["--version"], url)
    assert "SECRET_KEY" not in seen["env"] and seen["env"]["PGPASSWORD"] == "laclave"


# --- (c) Sin los datos de sesiones ni de intentos ---


def _sqlite_rows(path: Path, table: str) -> int:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
    finally:
        connection.close()


def _add_sessions_and_attempts(engine) -> None:
    now = clock.now().isoformat()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO user_sessions (user_id, token_hash, csrf_token, created_at, "
                "last_seen_at, ip) SELECT id, 'h' || id, 'c', :now, :now, '1.2.3.4' FROM users"
            ),
            {"now": now},
        )
        connection.execute(
            text(
                "INSERT INTO login_attempts (email, ip, succeeded, created_at) "
                "VALUES ('a@b.co', '1.2.3.4', false, :now)"
            ),
            {"now": now},
        )


def test_the_sqlite_copy_has_no_session_or_attempt_data_but_the_source_keeps_it(config, ext, demo):
    _add_sessions_and_attempts(demo)
    result = backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert _sqlite_rows(result.path, "user_sessions") == 0
    assert _sqlite_rows(result.path, "login_attempts") == 0
    assert _sqlite_rows(result.path, "users") == 4  # lo demás sí va
    with demo.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM user_sessions")).scalar() == 4
        assert connection.execute(text("SELECT count(*) FROM login_attempts")).scalar() == 1


def test_a_restore_and_its_verification_tolerate_the_excluded_tables(config, demo):
    _add_sessions_and_attempts(demo)
    path = backup.run_backup(config, drive_check=NOT_SYSTEM).path
    result = restore.verify_backup(config)
    assert result.ok, [c for c in result.checks if not c.ok]
    assert restore.COUNTED_TABLES == ("users", "tasks", "clients")  # no se exigen esas tablas
    assert path.is_file()


def test_pg_dump_is_told_to_skip_the_data_of_those_tables(tmp_path, monkeypatch):
    seen = {}

    def fake_run_tool(config, name, args, url, *extra):
        seen["args"] = args
        return backup.subprocess.CompletedProcess([name], 0, "", "")

    monkeypatch.setattr(backup, "run_tool", fake_run_tool)
    config = load_config(env={"BACKUP_PG_URL": "postgresql+psycopg://u@h/d"}, env_file=False)
    backup._dump_postgres(config, tmp_path / "x.partial")
    assert "--exclude-table-data=user_sessions" in seen["args"]
    assert "--exclude-table-data=login_attempts" in seen["args"]
    assert "--no-owner" in seen["args"] and "--no-privileges" in seen["args"]


# --- (d) Retención y reloj ---


def _name(day: str, time_: str = "020000", suffix: str = "dump") -> str:
    return f"flowner-{day}-{time_}.{suffix}"


def test_retention_never_deletes_the_protected_copy_whatever_its_date(tmp_path):
    # La copia recién hecha es de 2020 (reloj mal): por fecha sería la primera en sobrar.
    for month in range(1, 13):
        for day in (1, 2, 3):
            (tmp_path / _name(f"2026{month:02d}{day:02d}")).write_bytes(b"x")
    new = tmp_path / _name("20200101")
    new.write_bytes(b"x")
    (tmp_path / (new.name + ".sha256")).write_text("x")
    deleted, _ = backup.apply_retention(tmp_path, protect=new)
    assert new.exists() and (tmp_path / (new.name + ".sha256")).exists()
    assert new not in deleted
    # Sin protección sí se habría borrado.
    deleted, _ = backup.apply_retention(tmp_path)
    assert new in deleted


def test_a_clock_behind_the_last_recorded_backup_refuses_and_deletes_nothing(
    config, ext, demo, fake_clock
):
    first = backup.run_backup(config, drive_check=NOT_SYSTEM)
    update_status_file(config.status_file, last_backup_at=clock.now().isoformat())
    fake_clock.advance(days=-3)  # el reloj retrocede
    before = sorted(p.name for p in ext.iterdir())
    with pytest.raises(OpsError, match="reloj") as error:
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert error.value.exit_code == 1
    assert sorted(p.name for p in ext.iterdir()) == before
    assert first.path.exists()


def test_a_clock_behind_the_newest_file_name_also_refuses(config, ext, demo):
    (ext / _name("20261201", "020000", "sqlite")).write_bytes(b"x")  # «mañana» para el reloj
    with pytest.raises(OpsError, match="reloj"):
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert sorted(p.name for p in ext.iterdir()) == [_name("20261201", "020000", "sqlite")]


def test_main_exits_1_and_records_the_failure_when_the_clock_is_behind(
    cli_env, ext, demo, fake_clock, capsys
):
    assert backup.main([]) == 0
    fake_clock.advance(days=-2)
    assert backup.main([]) == 1
    assert "reloj" in capsys.readouterr().err
    assert read_status_file(cli_env)["last_backup_ok"] is False


def test_a_normal_second_backup_is_not_refused(config, ext, demo, fake_clock):
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    update_status_file(config.status_file, last_backup_at=clock.now().isoformat())
    fake_clock.advance(hours=24)
    assert backup.run_backup(config, drive_check=NOT_SYSTEM).path.exists()


# --- (e) .partial huérfanos ---


def test_old_orphan_partials_are_removed_and_recent_or_foreign_ones_kept(ext):
    old = ext / "flowner-20261101-020000.dump.partial"
    old_sum = ext / "flowner-20261101-020000.dump.sha256.partial"
    recent = ext / "flowner-20261116-020000.sqlite.partial"
    foreign = ext / "otra-cosa.partial"
    for item in (old, old_sum, recent, foreign):
        item.write_bytes(b"x")
    long_ago = time.time() - 2 * 24 * 3600
    for item in (old, old_sum, foreign):
        os.utime(item, (long_ago, long_ago))
    removed = backup.clean_orphan_partials(ext)
    assert sorted(p.name for p in removed) == sorted([old.name, old_sum.name])
    assert not old.exists() and not old_sum.exists()
    assert recent.exists() and foreign.exists()


def test_run_backup_cleans_orphan_partials(config, ext, demo):
    orphan = ext / "flowner-20261101-020000.sqlite.partial"
    orphan.write_bytes(b"x")
    long_ago = time.time() - 3 * 24 * 3600
    os.utime(orphan, (long_ago, long_ago))
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert not orphan.exists()


# --- (f) Una sola copia a la vez ---


def test_a_second_backup_is_refused_while_one_is_running(config, ext, demo):
    lock = ext / backup.LOCK_NAME
    lock.write_text("pid=1 at=1\n")
    with pytest.raises(OpsError, match="otra copia"):
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert lock.exists()  # no es nuestro: no se toca
    assert [p.name for p in ext.iterdir()] == [backup.LOCK_NAME]


def test_a_lock_older_than_six_hours_is_abandoned_and_taken_over(config, ext, demo):
    lock = ext / backup.LOCK_NAME
    lock.write_text("pid=1 at=1\n")
    stale = time.time() - 7 * 3600
    os.utime(lock, (stale, stale))
    result = backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert result.path.exists() and not lock.exists()


def test_the_lock_is_released_after_success_and_after_failure(config, ext, demo, monkeypatch):
    backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert not (ext / backup.LOCK_NAME).exists()

    def boom(path):
        raise OpsError("falla a propósito")

    monkeypatch.setattr(backup, "check_sqlite_file", boom)
    with pytest.raises(OpsError):
        backup.run_backup(config, drive_check=NOT_SYSTEM)
    assert not (ext / backup.LOCK_NAME).exists()


def test_only_one_of_two_simultaneous_backups_runs(config, ext, demo, monkeypatch):
    """Una copia lenta en un hilo; la segunda, lanzada mientras, se niega."""
    entered, release = threading.Event(), threading.Event()
    real = backup._dump_sqlite

    def slow(cfg, partial):
        entered.set()
        assert release.wait(20)
        real(cfg, partial)

    monkeypatch.setattr(backup, "_dump_sqlite", slow)
    outcome: list[object] = []
    thread = threading.Thread(
        target=lambda: outcome.append(backup.run_backup(config, drive_check=NOT_SYSTEM))
    )
    thread.start()
    assert entered.wait(20)
    try:
        with pytest.raises(OpsError, match="otra copia"):
            backup.run_backup(config, drive_check=NOT_SYSTEM)
    finally:
        release.set()
        thread.join(30)
    assert len(outcome) == 1 and not (ext / backup.LOCK_NAME).exists()


def test_retention_and_listing_ignore_the_lock_file(ext):
    (ext / backup.LOCK_NAME).write_text("x")
    assert backup.list_backups(ext) == []
    backup.apply_retention(ext)
    assert (ext / backup.LOCK_NAME).exists()


# --- (h) SHA-256 en el estado local ---


def test_main_records_the_sha256_in_the_local_status(cli_env, ext, demo):
    assert backup.main([]) == 0
    state = read_status_file(cli_env)
    copy = ext / state["last_backup_file"]
    assert state["last_backup_sha256"] == backup.sha256_of(copy)


def _replace_copy_and_its_checksum(copy: Path) -> None:
    """Como lo haría alguien con acceso al disco externo: cambia el archivo y su .sha256."""
    connection = sqlite3.connect(copy)
    connection.execute("CREATE TABLE intruso (x)")
    connection.commit()
    connection.close()
    backup.write_checksum(copy, backup.sha256_of(copy))


def test_verify_and_restore_warn_when_the_copy_differs_from_the_local_status(
    cli_env, config, ext, demo, tmp_path, capsys
):
    assert backup.main([]) == 0
    capsys.readouterr()
    copy = ext / read_status_file(cli_env)["last_backup_file"]

    ok = restore.verify_backup(config)
    assert ok.ok
    assert any(c.name == "SHA-256 contra el estado local" and c.ok for c in ok.checks)

    _replace_copy_and_its_checksum(copy)
    assert restore.verify_checksum(copy) is None  # la suma de al lado "cuadra"
    tampered = restore.verify_backup(config)
    assert not tampered.ok
    mismatch = next(c for c in tampered.checks if c.name == "SHA-256 contra el estado local")
    assert not mismatch.ok and "no coincide" in mismatch.detail

    target = f"sqlite:///{(tmp_path / 'r.sqlite').as_posix()}"
    restore.restore_backup(config, copy, target)  # avisa y restaura
    assert "AVISO" in capsys.readouterr().err
    assert (tmp_path / "r.sqlite").is_file()


def test_no_warning_without_a_local_record_of_that_copy(config, ext, demo, tmp_path, capsys):
    path = backup.run_backup(config, drive_check=NOT_SYSTEM).path  # no escribe el estado
    assert restore.local_sha_matches(config, path) is None
    restore.restore_backup(config, path, f"sqlite:///{(tmp_path / 'r.sqlite').as_posix()}")
    assert "AVISO" not in capsys.readouterr().err
    assert not any(
        c.name == "SHA-256 contra el estado local" for c in restore.verify_backup(config).checks
    )


# --- 14. /ops/status con un disco que no responde ---


def test_status_gives_up_on_a_disk_that_never_answers(ext, monkeypatch):
    config = load_config(env={"BACKUP_DIR": str(ext)}, env_file=False)
    release = threading.Event()
    real_is_dir = Path.is_dir

    def hanging(self, *args, **kwargs):
        if self == ext:
            release.wait(30)
        return real_is_dir(self, *args, **kwargs)

    monkeypatch.setattr(status, "DISK_TIMEOUT", 0.2)
    monkeypatch.setattr(Path, "is_dir", hanging)
    started = time.monotonic()
    try:
        result = compute_status(config, drive_check=NOT_SYSTEM)
        assert time.monotonic() - started < 5
        assert "El disco de copias no responde." in result["warnings"]
        assert "El disco de copias no está conectado." not in result["warnings"]

        # Mientras la comprobación anterior siga colgada no se lanza otro hilo: responde ya.
        threads_before = threading.active_count()
        again_started = time.monotonic()
        again = compute_status(config, drive_check=NOT_SYSTEM)
        assert time.monotonic() - again_started < 0.15
        assert "El disco de copias no responde." in again["warnings"]
        assert threading.active_count() == threads_before
    finally:
        release.set()
        thread = status._disk_probe
        if thread is not None:
            thread.join(5)


def test_status_still_reports_a_connected_and_a_missing_disk(ext, tmp_path):
    connected = compute_status(
        load_config(env={"BACKUP_DIR": str(ext)}, env_file=False), drive_check=NOT_SYSTEM
    )
    assert not any("disco" in w for w in connected["warnings"])
    missing = compute_status(
        load_config(env={"BACKUP_DIR": str(tmp_path / "no")}, env_file=False),
        drive_check=NOT_SYSTEM,
    )
    assert "El disco de copias no está conectado." in missing["warnings"]
    on_system = compute_status(
        load_config(env={"BACKUP_DIR": str(ext)}, env_file=False), drive_check=lambda _p: True
    )
    assert any("unidad del sistema" in w for w in on_system["warnings"])
