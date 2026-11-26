"""Estado de las copias de seguridad: el archivo local `STATUS_FILE` y los avisos para el líder.

El archivo es JSON con los campos `last_backup_at`, `last_backup_file`, `last_backup_ok`,
`last_backup_size`, `last_backup_sha256`, `last_restore_test_at`, `last_restore_test_ok` y
`last_error` (más `last_restore_test_error`). Vive en el disco local (no en el externo), así que
el aviso funciona aunque el disco de copias esté desconectado. Nunca contiene contraseñas ni
rutas de secretos.
"""

import json
import os
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import clock
from app.ops import opsconfig
from app.ops.opsconfig import DriveCheck, OpsConfig

# Un disco de red desconectado puede dejar colgada la consulta `is_dir()` mucho rato: la
# comprobación corre en un hilo auxiliar y se espera como máximo esto (segundos).
DISK_TIMEOUT = 3.0
DISK_UNRESPONSIVE = "El disco de copias no responde."
_disk_lock = threading.Lock()
_disk_probe: threading.Thread | None = None

STATUS_FIELDS = (
    "last_backup_at",
    "last_backup_file",
    "last_backup_ok",
    "last_backup_size",
    "last_backup_sha256",
    "last_restore_test_at",
    "last_restore_test_ok",
    "last_error",
    "last_restore_test_error",
)


def read_status_file(path: Path) -> dict[str, Any]:
    """El contenido del archivo de estado; vacío si falta o está dañado (nunca lanza)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def update_status_file(path: Path, **changes: Any) -> dict[str, Any]:
    """Mezcla `changes` en el archivo de estado con escritura atómica. Devuelve el resultado."""
    unknown = set(changes) - set(STATUS_FIELDS)
    if unknown:
        raise ValueError(f"Campos de estado desconocidos: {sorted(unknown)}")
    data = read_status_file(path)
    data.update(changes)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return data


def _parse_moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _backup_part(data: dict[str, Any], config: OpsConfig, now: datetime) -> dict[str, Any]:
    last_at = _parse_moment(data.get("last_backup_at"))
    last_ok = data.get("last_backup_ok") is True
    age_hours = None if last_at is None else max((now - last_at).total_seconds() / 3600, 0.0)
    stale = last_at is None or (age_hours is not None and age_hours > config.backup_max_age_hours)
    if last_at is None:
        message = "No hay ninguna copia de seguridad registrada."
        if data.get("last_backup_ok") is False:
            message = "La última copia de seguridad falló y no hay ninguna anterior."
    elif data.get("last_backup_ok") is False:
        message = "La última copia de seguridad falló."
    elif stale:
        message = f"La última copia tiene más de {config.backup_max_age_hours} horas."
    else:
        message = "La última copia de seguridad es reciente."
    return {
        "last_at": last_at,
        "age_hours": None if age_hours is None else round(age_hours, 1),
        "ok": last_ok,
        "stale": stale,
        "message": message,
    }


def _restore_part(data: dict[str, Any], config: OpsConfig, now: datetime) -> dict[str, Any]:
    last_at = _parse_moment(data.get("last_restore_test_at"))
    last_ok = data.get("last_restore_test_ok") is True
    age_days = None if last_at is None else max((now - last_at).total_seconds() / 86400, 0.0)
    limit = config.restore_test_max_age_days
    stale = last_at is None or (age_days is not None and age_days > limit)
    if last_at is None:
        message = "La prueba de restauración del mes no se ha hecho."
    elif not last_ok:
        message = "La última prueba de restauración falló."
    elif stale:
        message = f"La última prueba de restauración tiene más de {limit} días."
    else:
        message = "La última prueba de restauración salió bien."
    return {
        "last_at": last_at,
        "age_days": None if age_days is None else round(age_days, 1),
        "ok": last_ok,
        "stale": stale,
        "message": message,
    }


def _probe_directory(directory: Path, on_system_drive: DriveCheck) -> tuple[bool, bool] | None:
    """(existe, está en la unidad del sistema) o `None` si el disco no respondió a tiempo.

    El hilo auxiliar que se cuelga no se puede matar: mientras siga vivo no se lanza otro (cada
    consulta de estado sumaría un hilo atascado) y se contesta «no responde» enseguida.
    """
    global _disk_probe
    with _disk_lock:
        if _disk_probe is not None and _disk_probe.is_alive():
            return None
        outcome: list[tuple[bool, bool]] = []

        def work() -> None:
            try:
                connected = directory.is_dir()
            except OSError:
                connected = False
            outcome.append((connected, connected and on_system_drive(directory)))

        thread = threading.Thread(target=work, name="flowner-disk-probe", daemon=True)
        _disk_probe = thread
        thread.start()
    thread.join(DISK_TIMEOUT)
    return outcome[0] if outcome else None


def compute_status(
    config: OpsConfig, *, now: datetime | None = None, drive_check: DriveCheck | None = None
) -> dict[str, Any]:
    """Lo que devuelve `GET /ops/status`. Del disco externo solo comprueba si la carpeta existe."""
    moment = now or clock.now()
    data = read_status_file(config.status_file)
    backup = _backup_part(data, config, moment)
    restore_test = _restore_part(data, config, moment)

    warnings: list[str] = []
    directory = config.backup_dir
    if directory is None:
        warnings.append("No se configuró la carpeta de copias de seguridad (BACKUP_DIR).")
    else:
        probe = _probe_directory(directory, drive_check or opsconfig.is_on_system_drive)
        if probe is None:
            warnings.append(DISK_UNRESPONSIVE)
        elif not probe[0]:
            warnings.append("El disco de copias no está conectado.")
        elif probe[1]:
            warnings.append(
                "La carpeta de copias está en la unidad del sistema, no en un disco externo."
            )
    if backup["stale"] or not backup["ok"]:
        warnings.append(backup["message"])
    if restore_test["stale"] or not restore_test["ok"]:
        warnings.append(restore_test["message"])
    return {"backup": backup, "restore_test": restore_test, "warnings": warnings}
