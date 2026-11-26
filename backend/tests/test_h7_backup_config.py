"""H7 · copias de seguridad: configuración, comprobación de unidad, estado y `GET /ops/status`."""

import json
import os
from datetime import timedelta
from pathlib import Path

import pytest

from app import clock
from app.ops import opsconfig, status
from app.ops.opsconfig import OpsError, load_config

SECRET = "contrasena-super-secreta-777"  # noqa: S105  # nosec B105


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Ni el `.env` real ni el entorno del equipo influyen: cada prueba arma lo que necesita."""
    monkeypatch.setattr(opsconfig, "ENV_FILE", tmp_path / "no-existe.env")
    for name in (
        "BACKUP_DIR",
        "PG_BIN_DIR",
        "BACKUP_PG_URL",
        "RESTORE_PG_URL",
        "DATABASE_URL",
        "BACKUP_MAX_AGE_HOURS",
        "RESTORE_TEST_MAX_AGE_DAYS",
        "STATUS_FILE",
    ):
        monkeypatch.delenv(name, raising=False)


# --- Configuración ---------------------------------------------------------------------------


def test_defaults_when_nothing_is_set():
    config = load_config(env={}, env_file=False)
    assert config.backup_dir is None
    assert config.pg_bin_dir is None
    assert config.backup_max_age_hours == 36
    assert config.restore_test_max_age_days == 35
    assert config.backup_url == config.database_url
    assert config.restore_url == config.backup_url
    assert config.status_file.name == "backup-status.json"
    assert config.status_file.parent.name == "logs"
    assert config.status_file.is_absolute()


def test_backup_url_defaults_to_database_url_and_can_be_overridden():
    only_db = load_config(env={"DATABASE_URL": "postgresql+psycopg://app@h/db"}, env_file=False)
    assert only_db.backup_url == "postgresql+psycopg://app@h/db"
    both = load_config(
        env={
            "DATABASE_URL": "postgresql+psycopg://app@h/db",
            "BACKUP_PG_URL": "postgresql+psycopg://backup@h/db",
        },
        env_file=False,
    )
    assert both.backup_url == "postgresql+psycopg://backup@h/db"
    assert both.database_url == "postgresql+psycopg://app@h/db"
    assert both.restore_url == "postgresql+psycopg://backup@h/db"


def test_numbers_and_paths_come_from_the_environment(tmp_path):
    config = load_config(
        env={
            "BACKUP_DIR": str(tmp_path / "copias"),
            "PG_BIN_DIR": str(tmp_path / "pg"),
            "BACKUP_MAX_AGE_HOURS": "12",
            "RESTORE_TEST_MAX_AGE_DAYS": "7",
            "STATUS_FILE": str(tmp_path / "estado.json"),
        },
        env_file=False,
    )
    assert config.backup_dir == tmp_path / "copias"
    assert config.pg_bin_dir == tmp_path / "pg"
    assert config.backup_max_age_hours == 12
    assert config.restore_test_max_age_days == 7
    assert config.status_file == tmp_path / "estado.json"


@pytest.mark.parametrize("bad", ["abc", "0", "-3"])
def test_bad_numbers_are_rejected_in_spanish(bad):
    with pytest.raises(OpsError, match="BACKUP_MAX_AGE_HOURS"):
        load_config(env={"BACKUP_MAX_AGE_HOURS": bad}, env_file=False)


def test_env_file_is_a_fallback_and_only_known_keys_are_read(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        '# comentario\nBACKUP_DIR="E:\\copias"\nSECRET_KEY=no-se-lee\nBACKUP_MAX_AGE_HOURS=10\n',
        encoding="utf-8",
    )
    config = load_config(env={"BACKUP_MAX_AGE_HOURS": "20"}, env_file=env_file)
    assert str(config.backup_dir) == "E:\\copias"
    assert config.backup_max_age_hours == 20  # el entorno manda sobre el archivo
    assert "SECRET_KEY" not in repr(config)


def test_missing_env_file_is_not_an_error(tmp_path):
    assert load_config(env={}, env_file=tmp_path / "no-hay.env").backup_dir is None


# --- URL y contraseñas -----------------------------------------------------------------------


def test_redact_and_scrub_hide_the_password():
    url = f"postgresql+psycopg://flowner:{SECRET}@127.0.0.1:5432/flowner"
    assert SECRET not in opsconfig.redact_url(url)
    assert "***" in opsconfig.redact_url(url)
    assert SECRET not in opsconfig.scrub(f"fallo con {SECRET} dentro", url)
    assert opsconfig.redact_url("esto no es una URL") == "<URL de base de datos no válida>"


def test_pg_env_carries_the_password_in_the_environment_only():
    url = f"postgresql+psycopg://flowner:{SECRET}@10.0.0.5:5433/mi_base?sslmode=require"
    env = opsconfig.pg_env(url)
    assert env["PGPASSWORD"] == SECRET
    assert (env["PGHOST"], env["PGPORT"], env["PGUSER"], env["PGDATABASE"]) == (
        "10.0.0.5",
        "5433",
        "flowner",
        "mi_base",
    )
    assert env["PGSSLMODE"] == "require"


def test_pg_env_without_a_password_keeps_the_inherited_one(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "heredada")
    env = opsconfig.pg_env("postgresql+psycopg://flowner@127.0.0.1/mi_base")
    assert env["PGPASSWORD"] == "heredada"


def test_dialect_and_sqlite_path():
    assert opsconfig.dialect_of("postgresql+psycopg://u@h/d") == "postgresql"
    assert opsconfig.dialect_of("sqlite:///x.db") == "sqlite"
    with pytest.raises(OpsError, match="sin soporte"):
        opsconfig.dialect_of("mysql://u@h/d")
    with pytest.raises(OpsError, match="no es válida"):
        opsconfig.dialect_of("esto no es una URL")
    with pytest.raises(OpsError, match="no está en un archivo"):
        opsconfig.sqlite_path("sqlite://")


def test_find_pg_tool_uses_pg_bin_dir_and_explains_when_missing(tmp_path):
    config = load_config(env={"PG_BIN_DIR": str(tmp_path)}, env_file=False)
    with pytest.raises(OpsError, match="No se encontró pg_dump en PG_BIN_DIR"):
        opsconfig.find_pg_tool(config, "pg_dump")
    suffix = ".exe" if os.name == "nt" else ""
    (tmp_path / f"pg_dump{suffix}").write_bytes(b"")
    assert opsconfig.find_pg_tool(config, "pg_dump") == str(tmp_path / f"pg_dump{suffix}")


# --- Carpeta de copias y unidad del sistema --------------------------------------------------


def _config(tmp_path, **env):
    return load_config(env={k: str(v) for k, v in env.items()}, env_file=False)


def test_backup_dir_must_be_configured(tmp_path):
    with pytest.raises(OpsError, match="BACKUP_DIR") as caught:
        opsconfig.check_backup_dir(_config(tmp_path), drive_check=lambda _: False)
    assert caught.value.exit_code == 2


def test_backup_dir_on_the_system_drive_is_refused_and_not_created(tmp_path):
    target = tmp_path / "copias"
    with pytest.raises(OpsError, match="unidad del sistema") as caught:
        opsconfig.check_backup_dir(_config(tmp_path, BACKUP_DIR=target), drive_check=lambda _: True)
    assert caught.value.exit_code == 2
    assert not target.exists()


def test_missing_backup_dir_is_refused_and_not_created(tmp_path):
    target = tmp_path / "disco-desconectado"
    with pytest.raises(OpsError, match="no está conectado") as caught:
        opsconfig.check_backup_dir(
            _config(tmp_path, BACKUP_DIR=target), drive_check=lambda _: False
        )
    assert caught.value.exit_code == 2
    assert not target.exists()


def test_unwritable_backup_dir_is_refused(tmp_path, monkeypatch):
    def deny(*args, **kwargs):
        raise PermissionError("denegado")

    monkeypatch.setattr(opsconfig.tempfile, "NamedTemporaryFile", deny)
    with pytest.raises(OpsError, match="No se puede escribir") as caught:
        opsconfig.check_backup_dir(
            _config(tmp_path, BACKUP_DIR=tmp_path), drive_check=lambda _: False
        )
    assert caught.value.exit_code == 2


def test_backup_dir_check_leaves_no_files_behind(tmp_path):
    external = tmp_path / "externo"
    external.mkdir()
    opsconfig.check_backup_dir(_config(tmp_path, BACKUP_DIR=external), drive_check=lambda _: False)
    assert list(external.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="La comparación por letra de unidad es de Windows")
def test_system_drive_check_compares_the_drive_letter(tmp_path, monkeypatch):
    drive = tmp_path.resolve().drive
    monkeypatch.setenv("SystemDrive", drive)
    assert opsconfig.is_on_system_drive(tmp_path) is True
    # Con otra unidad como «sistema», la misma carpeta cuenta como disco externo.
    monkeypatch.setenv("SystemDrive", "Q:" if drive.upper() != "Q:" else "R:")
    assert opsconfig.is_on_system_drive(tmp_path) is False
    # Una ruta de red no está en la unidad del sistema.
    assert opsconfig.is_on_system_drive(Path(r"\\servidor\copias")) is False


def test_real_check_refuses_the_system_drive_by_default(tmp_path, monkeypatch):
    """Sin inyectar nada: si la carpeta de pruebas está en la unidad del sistema se rechaza."""
    if not opsconfig.is_on_system_drive(tmp_path):
        pytest.skip("La carpeta temporal no está en la unidad del sistema en este equipo")
    with pytest.raises(OpsError, match="unidad del sistema"):
        opsconfig.check_backup_dir(_config(tmp_path, BACKUP_DIR=tmp_path))


# --- Archivo de estado -----------------------------------------------------------------------


def test_status_file_is_merged_atomically(tmp_path):
    path = tmp_path / "logs" / "estado.json"
    status.update_status_file(path, last_backup_ok=True, last_backup_file="a.dump")
    status.update_status_file(path, last_restore_test_ok=False)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {
        "last_backup_ok": True,
        "last_backup_file": "a.dump",
        "last_restore_test_ok": False,
    }
    assert [p.name for p in path.parent.iterdir()] == ["estado.json"]


def test_status_file_rejects_unknown_fields_and_survives_corruption(tmp_path):
    path = tmp_path / "estado.json"
    with pytest.raises(ValueError, match="desconocidos"):
        status.update_status_file(path, password="x")
    path.write_text("{no es json", encoding="utf-8")
    assert status.read_status_file(path) == {}
    assert status.update_status_file(path, last_backup_ok=True) == {"last_backup_ok": True}


# --- Estado calculado ------------------------------------------------------------------------


def _write_state(config, **fields):
    status.update_status_file(config.status_file, **fields)


@pytest.fixture
def ext(tmp_path):
    directory = tmp_path / "externo"
    directory.mkdir()
    return directory


@pytest.fixture
def ops(tmp_path, ext):
    return _config(tmp_path, BACKUP_DIR=ext, STATUS_FILE=tmp_path / "estado.json")


def _iso(delta):
    return (clock.now() - delta).isoformat()


def _warnings(config):
    return status.compute_status(config, drive_check=lambda _: False)["warnings"]


def test_status_without_any_record(ops):
    result = status.compute_status(ops, drive_check=lambda _: False)
    assert result["backup"]["last_at"] is None
    assert result["backup"]["age_hours"] is None
    assert result["backup"]["stale"] is True and result["backup"]["ok"] is False
    assert result["backup"]["message"] == "No hay ninguna copia de seguridad registrada."
    assert result["restore_test"]["message"] == "La prueba de restauración del mes no se ha hecho."
    assert result["warnings"] == [
        "No hay ninguna copia de seguridad registrada.",
        "La prueba de restauración del mes no se ha hecho.",
    ]


def test_status_all_green_has_no_warnings(ops):
    _write_state(
        ops,
        last_backup_at=_iso(timedelta(hours=5)),
        last_backup_ok=True,
        last_restore_test_at=_iso(timedelta(days=3)),
        last_restore_test_ok=True,
    )
    result = status.compute_status(ops, drive_check=lambda _: False)
    assert result["warnings"] == []
    assert result["backup"]["age_hours"] == 5.0 and result["backup"]["stale"] is False
    assert result["restore_test"]["age_days"] == 3.0 and result["restore_test"]["stale"] is False


def test_old_backup_warns_with_the_configured_limit(ops):
    _write_state(
        ops,
        last_backup_at=_iso(timedelta(hours=37)),
        last_backup_ok=True,
        last_restore_test_at=_iso(timedelta(days=1)),
        last_restore_test_ok=True,
    )
    result = status.compute_status(ops, drive_check=lambda _: False)
    assert result["backup"]["stale"] is True
    assert result["warnings"] == ["La última copia tiene más de 36 horas."]


def test_backup_exactly_at_the_limit_is_not_stale(ops):
    _write_state(
        ops,
        last_backup_at=_iso(timedelta(hours=36)),
        last_backup_ok=True,
        last_restore_test_at=_iso(timedelta(days=1)),
        last_restore_test_ok=True,
    )
    assert _warnings(ops) == []


def test_failed_last_backup_warns_even_if_recent(ops):
    _write_state(
        ops,
        last_backup_at=_iso(timedelta(hours=2)),
        last_backup_ok=False,
        last_restore_test_at=_iso(timedelta(days=1)),
        last_restore_test_ok=True,
    )
    result = status.compute_status(ops, drive_check=lambda _: False)
    assert result["backup"]["ok"] is False and result["backup"]["stale"] is False
    assert result["warnings"] == ["La última copia de seguridad falló."]


def test_restore_test_old_or_failed_warns(ops):
    fresh_backup = {"last_backup_at": _iso(timedelta(hours=1)), "last_backup_ok": True}
    _write_state(
        ops,
        **fresh_backup,
        last_restore_test_at=_iso(timedelta(days=40)),
        last_restore_test_ok=True,
    )
    assert _warnings(ops) == ["La última prueba de restauración tiene más de 35 días."]
    _write_state(ops, last_restore_test_at=_iso(timedelta(days=2)), last_restore_test_ok=False)
    assert _warnings(ops) == ["La última prueba de restauración falló."]


def test_disconnected_disk_warns(tmp_path):
    config = _config(
        tmp_path, BACKUP_DIR=tmp_path / "no-esta", STATUS_FILE=tmp_path / "estado.json"
    )
    _write_state(
        config,
        last_backup_at=_iso(timedelta(hours=1)),
        last_backup_ok=True,
        last_restore_test_at=_iso(timedelta(days=1)),
        last_restore_test_ok=True,
    )
    assert _warnings(config) == ["El disco de copias no está conectado."]


def test_unconfigured_backup_dir_and_system_drive_warn(tmp_path, ops):
    unconfigured = _config(tmp_path, STATUS_FILE=tmp_path / "estado.json")
    assert "No se configuró la carpeta de copias de seguridad (BACKUP_DIR)." in _warnings(
        unconfigured
    )
    on_system = status.compute_status(ops, drive_check=lambda _: True)["warnings"]
    assert (
        "La carpeta de copias está en la unidad del sistema, no en un disco externo." in on_system
    )


def test_naive_timestamps_in_the_file_are_read_as_utc(ops):
    naive = (clock.now() - timedelta(hours=1)).replace(tzinfo=None).isoformat()
    _write_state(ops, last_backup_at=naive, last_backup_ok=True)
    assert status.compute_status(ops, drive_check=lambda _: False)["backup"]["age_hours"] == 1.0


# --- API -------------------------------------------------------------------------------------


@pytest.fixture
def ops_api_env(monkeypatch, tmp_path, ext):
    """Entorno que lee `GET /ops/status` en cada llamada."""
    monkeypatch.setenv("BACKUP_DIR", str(ext))
    monkeypatch.setenv("STATUS_FILE", str(tmp_path / "estado.json"))
    monkeypatch.setenv("DATABASE_URL", f"postgresql+psycopg://flowner:{SECRET}@127.0.0.1/flowner")
    monkeypatch.setattr(opsconfig, "is_on_system_drive", lambda _: False)
    return tmp_path / "estado.json"


def test_status_route_is_admin_only(anonymous, dev, admin, ops_api_env):
    assert anonymous.get("/ops/status").status_code == 401
    forbidden = dev.get("/ops/status")
    assert forbidden.status_code == 403
    assert forbidden.json() == {"detail": "No tienes permiso para esta acción."}
    assert admin.get("/ops/status").status_code == 200


def test_status_route_without_records(admin, ops_api_env):
    body = admin.get("/ops/status").json()
    assert set(body) == {"backup", "restore_test", "warnings"}
    assert set(body["backup"]) == {"last_at", "age_hours", "ok", "stale", "message"}
    assert set(body["restore_test"]) == {"last_at", "age_days", "ok", "stale", "message"}
    assert body["backup"]["stale"] is True
    assert body["warnings"][0] == "No hay ninguna copia de seguridad registrada."


def test_status_route_all_green(admin, ops_api_env):
    status.update_status_file(
        ops_api_env,
        last_backup_at=_iso(timedelta(hours=3)),
        last_backup_ok=True,
        last_restore_test_at=_iso(timedelta(days=2)),
        last_restore_test_ok=True,
    )
    body = admin.get("/ops/status").json()
    assert body["warnings"] == []
    assert body["backup"]["ok"] is True and body["backup"]["age_hours"] == 3.0
    assert body["backup"]["last_at"].startswith("2026-11-16T06:00:00")


def test_status_route_warns_with_an_old_backup(admin, ops_api_env):
    status.update_status_file(
        ops_api_env,
        last_backup_at=_iso(timedelta(hours=50)),
        last_backup_ok=True,
        last_restore_test_at=_iso(timedelta(days=2)),
        last_restore_test_ok=True,
    )
    body = admin.get("/ops/status").json()
    assert body["warnings"] == ["La última copia tiene más de 36 horas."]


def test_status_route_warns_when_the_disk_is_not_connected(
    admin, ops_api_env, monkeypatch, tmp_path
):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "desconectado"))
    assert "El disco de copias no está conectado." in admin.get("/ops/status").json()["warnings"]


def test_status_route_survives_a_bad_setting(admin, ops_api_env, monkeypatch):
    monkeypatch.setenv("BACKUP_MAX_AGE_HOURS", "muchas")
    response = admin.get("/ops/status")
    assert response.status_code == 200
    assert "BACKUP_MAX_AGE_HOURS" in response.json()["warnings"][0]


def test_status_route_exposes_no_secrets_or_paths(admin, ops_api_env, ext):
    status.update_status_file(
        ops_api_env,
        last_backup_at=_iso(timedelta(hours=3)),
        last_backup_file="flowner-20261116-060000.dump",
        last_backup_ok=True,
        last_error="no debería salir",
    )
    text = admin.get("/ops/status").text
    assert SECRET not in text
    assert str(ext) not in text
    assert "flowner-20261116" not in text
    assert "no debería salir" not in text
