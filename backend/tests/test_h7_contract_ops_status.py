"""Contrato H7: `GET /ops/status` (solo el administrador; avisos de copia ausente o vieja).

Escritas desde `h7-contract.md`. El archivo de estado es el JSON del contrato (`STATUS_FILE`) y las
variables de entorno se leen directamente (`BACKUP_DIR`, `STATUS_FILE`, `BACKUP_MAX_AGE_HOURS`,
`RESTORE_TEST_MAX_AGE_DAYS`). El reloj de la prueba es el `fake_clock` (lunes 2026-11-16 09:00 UTC).
"""

import json
from datetime import timedelta
from pathlib import Path

import pytest

from app import clock

NO_BACKUP = "No hay ninguna copia de seguridad registrada."
OLD_BACKUP = "La última copia tiene más de 36 horas."
NO_RESTORE_TEST = "La prueba de restauración del mes no se ha hecho."
DISK_MISSING = "El disco de copias no está conectado."


@pytest.fixture
def ops_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    backup_dir = tmp_path / "copias"
    backup_dir.mkdir()
    status_file = tmp_path / "estado" / "backup-status.json"
    monkeypatch.setenv("BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("STATUS_FILE", str(status_file))
    # El disco de copias debe ser externo: se simula con otra unidad del sistema (%SystemDrive%).
    monkeypatch.setenv("SystemDrive", "Z:")
    for name in ("BACKUP_MAX_AGE_HOURS", "RESTORE_TEST_MAX_AGE_DAYS"):
        monkeypatch.delenv(name, raising=False)
    return {"backup_dir": backup_dir, "status_file": status_file}


def write_status(env: dict[str, Path], **fields) -> None:
    now = clock.now()
    data = {
        "last_backup_at": None,
        "last_backup_file": None,
        "last_backup_ok": None,
        "last_backup_size": None,
        "last_restore_test_at": None,
        "last_restore_test_ok": None,
        "last_error": None,
    }
    for key, value in fields.items():
        if key.endswith("_ago_hours"):
            data[key.removesuffix("_ago_hours") + "_at"] = (
                now - timedelta(hours=value)
            ).isoformat()
        elif key.endswith("_ago_days"):
            data[key.removesuffix("_ago_days") + "_at"] = (now - timedelta(days=value)).isoformat()
        else:
            data[key] = value
    env["status_file"].parent.mkdir(parents=True, exist_ok=True)
    env["status_file"].write_text(json.dumps(data), encoding="utf-8")


def healthy(env: dict[str, Path], backup_hours: float = 2, restore_days: float = 5) -> None:
    write_status(
        env,
        last_backup_ago_hours=backup_hours,
        last_backup_file="flowner-20261116-030000.dump",
        last_backup_ok=True,
        last_backup_size=12345,
        last_restore_test_ago_days=restore_days,
        last_restore_test_ok=True,
    )


def get_status(api):
    response = api.get("/ops/status")
    assert response.status_code == 200, response.text
    return response.json()


# --- Permisos -----------------------------------------------------------------------------------


def test_status_requires_a_session(anonymous, users, ops_env):
    assert anonymous.get("/ops/status").status_code == 401


def test_status_is_forbidden_to_developers(dev, ops_env):
    assert dev.get("/ops/status").status_code == 403


def test_status_is_open_to_the_admin(admin, ops_env):
    assert admin.get("/ops/status").status_code == 200


def test_status_only_accepts_get(admin, ops_env):
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert admin.request(method, "/ops/status").status_code in (404, 405), method


# --- Forma de la respuesta ----------------------------------------------------------------------


def test_response_has_the_documented_shape(admin, ops_env):
    healthy(ops_env)
    body = get_status(admin)
    assert set(body) == {"backup", "restore_test", "warnings"}
    assert {"last_at", "age_hours", "ok", "stale", "message"} <= set(body["backup"])
    assert {"last_at", "age_days", "ok", "stale", "message"} <= set(body["restore_test"])
    assert isinstance(body["backup"]["stale"], bool)
    assert isinstance(body["restore_test"]["stale"], bool)
    assert isinstance(body["warnings"], list)


def test_healthy_status_has_no_warnings(admin, ops_env):
    healthy(ops_env, backup_hours=2, restore_days=5)
    body = get_status(admin)
    assert body["warnings"] == []
    assert body["backup"]["stale"] is False
    assert body["restore_test"]["stale"] is False
    assert body["backup"]["last_at"] is not None
    assert body["backup"]["age_hours"] == pytest.approx(2, abs=0.1)
    assert body["restore_test"]["age_days"] == pytest.approx(5, abs=0.1)


# --- Copia ausente ------------------------------------------------------------------------------


def test_missing_status_file_warns_that_there_is_no_backup(admin, ops_env):
    assert not ops_env["status_file"].exists()
    body = get_status(admin)
    assert body["backup"]["stale"] is True
    assert body["backup"]["last_at"] is None
    assert NO_BACKUP in body["warnings"]
    assert NO_BACKUP in body["backup"]["message"]


def test_missing_status_file_also_warns_about_the_restore_test(admin, ops_env):
    body = get_status(admin)
    assert body["restore_test"]["stale"] is True
    assert body["restore_test"]["last_at"] is None
    assert NO_RESTORE_TEST in body["warnings"]


def test_reading_the_status_does_not_create_files_or_folders(admin, ops_env, tmp_path):
    before = sorted(p.name for p in tmp_path.iterdir())
    get_status(admin)
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert list(ops_env["backup_dir"].iterdir()) == []


# --- Copia vieja --------------------------------------------------------------------------------


def test_a_backup_older_than_36_hours_is_stale(admin, ops_env):
    healthy(ops_env, backup_hours=40)
    body = get_status(admin)
    assert body["backup"]["stale"] is True
    assert body["backup"]["age_hours"] == pytest.approx(40, abs=0.1)
    assert OLD_BACKUP in body["warnings"]
    assert NO_BACKUP not in body["warnings"]


def test_a_backup_just_inside_the_limit_is_not_stale(admin, ops_env):
    healthy(ops_env, backup_hours=35)
    body = get_status(admin)
    assert body["backup"]["stale"] is False
    assert body["warnings"] == []


def test_the_age_follows_the_application_clock(login, ops_env, fake_clock):
    healthy(ops_env, backup_hours=2)
    assert get_status(login())["backup"]["stale"] is False
    fake_clock.advance(hours=40)  # la sesión anterior vence (2 h de inactividad): se abre otra
    assert get_status(login())["backup"]["stale"] is True


def test_max_age_is_configurable(admin, ops_env, monkeypatch):
    healthy(ops_env, backup_hours=10)
    monkeypatch.setenv("BACKUP_MAX_AGE_HOURS", "6")
    body = get_status(admin)
    assert body["backup"]["stale"] is True
    assert any("copia" in warning.lower() for warning in body["warnings"])


def test_a_failed_last_backup_is_reported(admin, ops_env):
    write_status(
        ops_env,
        last_backup_ago_hours=2,
        last_backup_ok=False,
        last_error="pg_dump terminó con error",
        last_restore_test_ago_days=3,
        last_restore_test_ok=True,
    )
    body = get_status(admin)
    assert body["backup"]["ok"] is False
    assert body["warnings"], "una copia fallida debe avisar"


# --- Prueba de restauración ---------------------------------------------------------------------


def test_an_old_restore_test_is_stale(admin, ops_env):
    healthy(ops_env, backup_hours=2, restore_days=40)
    body = get_status(admin)
    assert body["restore_test"]["stale"] is True
    assert body["restore_test"]["age_days"] == pytest.approx(40, abs=0.1)
    assert any("restauraci" in warning.lower() for warning in body["warnings"]), body["warnings"]
    assert body["backup"]["stale"] is False


def test_a_failed_restore_test_is_reported(admin, ops_env):
    write_status(
        ops_env,
        last_backup_ago_hours=2,
        last_backup_ok=True,
        last_restore_test_ago_days=3,
        last_restore_test_ok=False,
        last_error="La revisión de Alembic no es la última",
    )
    body = get_status(admin)
    assert body["restore_test"]["ok"] is False
    assert body["warnings"]


# --- Disco de copias ----------------------------------------------------------------------------


def test_a_missing_backup_disk_warns_and_is_not_created(admin, ops_env, monkeypatch, tmp_path):
    healthy(ops_env)
    missing = tmp_path / "disco-desconectado"
    monkeypatch.setenv("BACKUP_DIR", str(missing))
    body = get_status(admin)
    assert DISK_MISSING in body["warnings"]
    assert not missing.exists()


def test_an_existing_backup_dir_gives_no_disk_warning(admin, ops_env):
    healthy(ops_env)
    assert DISK_MISSING not in get_status(admin)["warnings"]


# --- Sin secretos -------------------------------------------------------------------------------


def test_status_does_not_leak_secrets(admin, ops_env, monkeypatch):
    monkeypatch.setenv(
        "BACKUP_PG_URL", "postgresql://copias:ClaveSecreta-77@127.0.0.1:5432/flowner"
    )
    monkeypatch.setenv("PGPASSWORD", "ClaveSecreta-77")
    healthy(ops_env)
    text = admin.get("/ops/status").text
    assert "ClaveSecreta-77" not in text
    assert "postgresql://" not in text
