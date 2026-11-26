"""Copia de seguridad de la base de datos: `python -m app.ops.backup` (desde `backend/`).

- PostgreSQL: `pg_dump -Fc --no-owner --no-privileges` a `flowner-AAAAMMDD-HHMMSS.dump`. Al ir
  sin dueños ni permisos, se restaura con el rol dueño (`--role`) y después se vuelven a aplicar
  los permisos con `sql/roles.sql`.
- SQLite: copia en línea con la API de respaldo de SQLite a `flowner-AAAAMMDD-HHMMSS.sqlite`.

La copia se escribe como `.partial`, se verifica (`pg_restore --list` o `PRAGMA integrity_check`) y
solo entonces recibe su nombre definitivo y su suma `.sha256`. Después se aplica la retención
(14 diarias, 8 semanales y 12 mensuales). Solo se copia a un disco externo: si `BACKUP_DIR` falta,
no existe o está en la unidad del sistema, no se hace nada (salida 2).

Datos que no se copian: el contenido de `user_sessions` y `login_attempts` (tokens de sesión e
historial de intentos): una copia robada no debe traer sesiones abiertas. Las tablas van vacías.

Además: una sola copia a la vez (archivo `.flowner-backup.lock` con creación exclusiva en
`BACKUP_DIR`, que caduca a las 6 horas), la copia recién hecha nunca se borra en la retención, la
copia se niega si el reloj va por detrás de la última copia (cambio de hora o reloj dañado: la
retención podría borrar copias buenas) y se limpian los `.partial` huérfanos de más de un día.

La salida es 0 solo si todo salió bien. Nada de lo que se imprime o guarda lleva contraseñas.
"""

import hashlib
import os
import re
import sqlite3
import subprocess  # noqa: S404  # nosec B404
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app import clock
from app.ops import opsconfig
from app.ops.opsconfig import (
    BACKUP_NAME,
    CHECKSUM_SUFFIX,
    EXIT_FAILED,
    EXIT_OK,
    DriveCheck,
    OpsConfig,
    OpsError,
)
from app.ops.status import read_status_file, update_status_file

DAILY_KEEP = 14
WEEKLY_KEEP = 8
MONTHLY_KEEP = 12

# Tablas cuyo contenido no entra en la copia (sesiones abiertas e historial de intentos).
EXCLUDED_DATA_TABLES = ("user_sessions", "login_attempts")

# Tolerancia al comparar el reloj con la última copia (ajustes finos de hora, no saltos atrás).
CLOCK_TOLERANCE = timedelta(minutes=5)
# Sentencias fijas (no se arman con texto): una por tabla excluida.
_EMPTY_STATEMENTS = {
    "user_sessions": "DELETE FROM user_sessions",
    "login_attempts": "DELETE FROM login_attempts",
}
LOCK_NAME = ".flowner-backup.lock"
LOCK_MAX_AGE = 6 * 60 * 60  # segundos: pasado este tiempo el bloqueo se considera abandonado
PARTIAL_MAX_AGE = 24 * 60 * 60
_PARTIAL_NAME = re.compile(r"^flowner-\d{8}-\d{6}\.(dump|sqlite)(\.sha256)?\.partial$")

# Tiempo máximo de pg_dump / pg_restore (segundos): una base de este tamaño tarda segundos.
TOOL_TIMEOUT = 2 * 60 * 60


@dataclass(frozen=True)
class BackupResult:
    path: Path
    size: int
    sha256: str
    deleted: tuple[Path, ...] = ()
    retention_error: str | None = None


# --- Utilidades ------------------------------------------------------------------------------


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_checksum(path: Path, digest: str) -> Path:
    """Escribe `<copia>.sha256` (formato de `sha256sum`) de forma atómica."""
    target = path.with_name(path.name + CHECKSUM_SUFFIX)
    partial = target.with_name(target.name + ".partial")
    partial.write_text(f"{digest}  {path.name}\n", encoding="ascii")
    partial.replace(target)
    return target


def run_tool(
    config: OpsConfig, name: str, args: list[str], url: str, *extra_urls: str
) -> subprocess.CompletedProcess[str]:
    """Corre una herramienta de PostgreSQL con la contraseña solo en el entorno del hijo."""
    executable = opsconfig.find_pg_tool(config, name)
    try:
        return subprocess.run(  # noqa: S603  # nosec B603
            [executable, *args],
            env=opsconfig.pg_env(url),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TOOL_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise OpsError(f"{name} tardó demasiado y se canceló.") from None
    except OSError as error:
        raise OpsError(f"No se pudo ejecutar {name}: {error.strerror or error}") from None


def tool_failure(name: str, result: subprocess.CompletedProcess[str], *urls: str) -> OpsError:
    detail = opsconfig.scrub((result.stderr or "").strip(), *urls)
    detail = detail.splitlines()[-1] if detail else f"código {result.returncode}"
    return OpsError(f"{name} falló: {detail}")


def next_free_name(directory: Path, moment: datetime, suffix: str) -> Path:
    """`flowner-AAAAMMDD-HHMMSS.<suffix>` con la hora de Bogotá; si existe, un segundo después."""
    local = moment.astimezone(clock.BUSINESS_TZ).replace(microsecond=0)
    while True:
        candidate = directory / f"flowner-{local:%Y%m%d-%H%M%S}.{suffix}"
        taken = candidate.exists() or candidate.with_name(candidate.name + ".partial").exists()
        if not taken:
            return candidate
        local += timedelta(seconds=1)


# --- Copia -----------------------------------------------------------------------------------


def _dump_postgres(config: OpsConfig, partial: Path) -> None:
    url = config.backup_url
    result = run_tool(
        config,
        "pg_dump",
        [
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            *(f"--exclude-table-data={table}" for table in EXCLUDED_DATA_TABLES),
            f"--file={partial}",
        ],
        url,
    )
    if result.returncode != 0:
        raise tool_failure("pg_dump", result, url)


def _verify_postgres(config: OpsConfig, partial: Path) -> None:
    result = run_tool(config, "pg_restore", ["--list", str(partial)], config.backup_url)
    if result.returncode != 0:
        raise tool_failure("pg_restore --list", result, config.backup_url)
    if "TABLE DATA" not in result.stdout:
        raise OpsError("La copia de PostgreSQL no contiene datos de tablas.")


def _dump_sqlite(config: OpsConfig, partial: Path) -> None:
    source_path = opsconfig.sqlite_path(config.backup_url)
    if not source_path.is_file():
        raise OpsError(f"No existe la base SQLite que se iba a copiar: {source_path}.")
    source = sqlite3.connect(f"{source_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(partial)
        try:
            source.backup(target)
            _empty_excluded_tables(target)
        finally:
            target.close()
    except sqlite3.Error as error:
        raise OpsError(f"No se pudo copiar la base SQLite: {error}") from None
    finally:
        source.close()


def _empty_excluded_tables(connection: sqlite3.Connection) -> None:
    """Vacía, en la COPIA, las tablas de sesiones e intentos (la base de origen no se toca)."""
    existing = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table in EXCLUDED_DATA_TABLES:
        if table in existing:
            connection.execute(_EMPTY_STATEMENTS[table])
    connection.commit()
    connection.execute("VACUUM")  # no deja páginas con los datos borrados


def check_sqlite_file(path: Path) -> None:
    """`PRAGMA integrity_check` sobre una copia SQLite; lanza `OpsError` si no devuelve «ok»."""
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            rows = connection.execute("PRAGMA integrity_check").fetchall()
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise OpsError(f"La copia SQLite no se puede abrir: {error}") from None
    if rows != [("ok",)]:
        raise OpsError("La copia SQLite no pasó la verificación de integridad.")


def parse_backup_moment(name: str) -> datetime | None:
    match = BACKUP_NAME.match(name)
    if match is None:
        return None
    try:
        return datetime.strptime(f"{match[1]}{match[2]}", "%Y%m%d%H%M%S")  # noqa: DTZ007
    except ValueError:
        return None


def list_backups(directory: Path) -> list[Path]:
    """Copias de `directory` (solo archivos con el nombre exacto), la más reciente primero."""
    found = [
        item
        for item in directory.iterdir()
        if item.is_file() and parse_backup_moment(item.name) is not None
    ]
    return sorted(found, key=lambda item: item.name, reverse=True)


def select_to_keep(
    names: list[str],
    daily: int = DAILY_KEEP,
    weekly: int = WEEKLY_KEEP,
    monthly: int = MONTHLY_KEEP,
) -> set[str]:
    """Qué copias se conservan: la más reciente de cada uno de los últimos `daily` días,
    `weekly` semanas ISO y `monthly` meses que tengan copias. Todo lo demás sobra.
    """
    dated = sorted(
        (name for name in names if parse_backup_moment(name) is not None), reverse=True
    )  # el nombre ordena igual que la fecha: la más reciente primero

    def newest_per(key: Callable[[datetime], object], limit: int) -> set[str]:
        newest: dict[object, str] = {}
        for name in dated:
            moment = parse_backup_moment(name)
            if moment is not None:
                newest.setdefault(key(moment), name)  # la primera de cada periodo es la más nueva
        return set(list(newest.values())[:limit])

    keep = newest_per(lambda m: m.date(), daily)
    keep |= newest_per(lambda m: m.isocalendar()[:2], weekly)
    keep |= newest_per(lambda m: (m.year, m.month), monthly)
    return keep


def apply_retention(directory: Path, protect: Path | None = None) -> tuple[list[Path], str | None]:
    """Borra las copias que sobran (y sus `.sha256`). Solo toca `flowner-*.dump|sqlite|sha256`.

    La copia `protect` (la recién hecha) no se borra nunca, sea cual sea su fecha.
    """
    backups = list_backups(directory)
    keep = select_to_keep([item.name for item in backups])
    if protect is not None:
        keep.add(protect.name)
    deleted: list[Path] = []
    error: str | None = None
    for item in backups:
        if item.name in keep:
            continue
        for target in (item, item.with_name(item.name + CHECKSUM_SUFFIX)):
            try:
                target.unlink(missing_ok=True)
                deleted.append(target)
            except OSError as problem:
                error = f"No se pudo borrar la copia vieja {target.name}: {problem.strerror}"
    # Sumas sin copia (quedaron huérfanas): se borran también.
    for item in directory.glob(f"flowner-*{CHECKSUM_SUFFIX}"):
        data_name = item.name[: -len(CHECKSUM_SUFFIX)]
        if parse_backup_moment(data_name) and not (directory / data_name).exists():
            try:
                item.unlink()
                deleted.append(item)
            except OSError as problem:
                error = f"No se pudo borrar {item.name}: {problem.strerror}"
    return deleted, error


def clean_orphan_partials(directory: Path) -> list[Path]:
    """Borra los `.partial` de copias (y de sumas) que quedaron de una caída y tienen más de un
    día. Usa la hora real del archivo, no el reloj de la app.
    """
    removed: list[Path] = []
    limit = time.time() - PARTIAL_MAX_AGE
    for item in directory.glob("flowner-*.partial"):
        if not _PARTIAL_NAME.match(item.name):
            continue
        try:
            if item.is_file() and item.stat().st_mtime < limit:
                item.unlink()
                removed.append(item)
        except OSError:
            continue  # alguien lo está usando o no se puede borrar: no es motivo para fallar
    return removed


def check_clock(directory: Path, status_file: Path) -> None:
    """Se niega si el reloj va por detrás de la última copia registrada (en el estado local o en
    los nombres de los archivos): con la hora atrasada la retención podría tomar por «vieja» una
    copia buena y borrarla.
    """
    now = clock.now()
    local_now = now.astimezone(clock.BUSINESS_TZ).replace(tzinfo=None)
    recorded = read_status_file(status_file).get("last_backup_at")
    if isinstance(recorded, str):
        try:
            last = datetime.fromisoformat(recorded)
        except ValueError:
            last = None
        if last is not None and last.tzinfo is not None and last > now + CLOCK_TOLERANCE:
            raise OpsError(
                "El reloj del equipo va por detrás de la última copia registrada "
                f"({last.astimezone(clock.BUSINESS_TZ):%Y-%m-%d %H:%M}): no se hace la copia ni "
                "se borra nada. Corrige la fecha y hora del equipo."
            )
    newest = max(
        (m for item in list_backups(directory) if (m := parse_backup_moment(item.name))),
        default=None,
    )
    if newest is not None and newest > local_now + CLOCK_TOLERANCE:
        raise OpsError(
            f"El reloj del equipo va por detrás de la copia más reciente de la carpeta "
            f"({newest:%Y-%m-%d %H:%M}): no se hace la copia ni se borra nada. Corrige la fecha "
            "y hora del equipo."
        )


class BackupLock:
    """Una sola copia a la vez: `.flowner-backup.lock` en `BACKUP_DIR`, con creación exclusiva.

    Un bloqueo de más de 6 horas se da por abandonado (la copia murió sin soltarlo). Solo guarda
    el PID y la hora: nada secreto.
    """

    def __init__(self, directory: Path) -> None:
        self.path = directory / LOCK_NAME
        self._held = False

    def acquire(self) -> None:
        for _ in range(2):
            try:
                descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                if self._is_stale():
                    self.path.unlink(missing_ok=True)
                    continue
                raise OpsError(
                    "Ya hay otra copia de seguridad en curso (bloqueo "
                    f"{LOCK_NAME}). Si no es así y pasaron más de 6 horas, el bloqueo caduca solo."
                ) from None
            except OSError as problem:
                raise OpsError(
                    f"No se pudo crear el bloqueo de copias: {problem.strerror}."
                ) from None
            with os.fdopen(descriptor, "w", encoding="ascii") as stream:
                stream.write(f"pid={os.getpid()} at={int(time.time())}\n")
            self._held = True
            return
        raise OpsError("No se pudo tomar el bloqueo de copias.")

    def _is_stale(self) -> bool:
        try:
            return time.time() - self.path.stat().st_mtime > LOCK_MAX_AGE
        except OSError:
            return True  # desapareció entre medias

    def release(self) -> None:
        if self._held:
            self.path.unlink(missing_ok=True)
            self._held = False

    def __enter__(self) -> BackupLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def run_backup(config: OpsConfig, *, drive_check: DriveCheck | None = None) -> BackupResult:
    """Hace la copia, la verifica y aplica la retención. Lanza `OpsError` si algo falla."""
    directory = opsconfig.check_backup_dir(config, drive_check)
    dialect = opsconfig.dialect_of(config.backup_url)
    suffix = "dump" if dialect == "postgresql" else "sqlite"
    with BackupLock(directory):
        check_clock(directory, config.status_file)
        clean_orphan_partials(directory)
        final = next_free_name(directory, clock.now(), suffix)
        partial = final.with_name(final.name + ".partial")
        try:
            if dialect == "postgresql":
                _dump_postgres(config, partial)
                _verify_postgres(config, partial)
            else:
                _dump_sqlite(config, partial)
                check_sqlite_file(partial)
            digest = sha256_of(partial)
            partial.replace(final)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        size = final.stat().st_size
        write_checksum(final, digest)
        deleted, retention_error = apply_retention(directory, protect=final)
    return BackupResult(final, size, digest, tuple(deleted), retention_error)


def main(argv: list[str] | None = None) -> int:
    """Entrada de línea de comandos: imprime el resultado y actualiza el archivo de estado."""
    if argv:
        print("Uso: python -m app.ops.backup (sin argumentos; se configura con variables).")
        return EXIT_FAILED
    try:
        config = opsconfig.load_config()
    except OpsError as error:
        print(error.message, file=sys.stderr)
        return error.exit_code

    def record(**changes) -> None:
        try:
            update_status_file(config.status_file, **changes)
        except OSError as problem:
            print(
                f"No se pudo guardar el estado de las copias: {problem.strerror}", file=sys.stderr
            )

    try:
        result = run_backup(config)
    except OpsError as error:
        print(error.message, file=sys.stderr)
        record(last_backup_ok=False, last_error=error.message)
        return error.exit_code
    except Exception as error:  # noqa: BLE001  # cualquier fallo debe quedar en el estado
        message = f"La copia falló por un error inesperado ({type(error).__name__})."
        print(message, file=sys.stderr)
        record(last_backup_ok=False, last_error=message)
        return EXIT_FAILED

    record(
        last_backup_at=clock.now().isoformat(),
        last_backup_file=result.path.name,
        last_backup_ok=True,
        last_backup_size=result.size,
        last_backup_sha256=result.sha256,
        last_error=result.retention_error,
    )
    print(f"Copia lista: {result.path.name} ({result.size} bytes).")
    if result.deleted:
        print(f"Retención: se borraron {len(result.deleted)} archivos viejos.")
    if result.retention_error:
        print(result.retention_error, file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
