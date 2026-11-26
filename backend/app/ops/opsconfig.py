"""Configuración de las copias de seguridad (H7).

Lee las variables de entorno directamente (y, como respaldo, solo las claves de esta lista del
archivo `backend/.env`); no toca `app/config.py`. Nada de aquí se imprime con contraseñas: las URL
de base de datos se muestran siempre con `redact_url`.

Variables:

- `BACKUP_DIR`: carpeta de las copias. Debe estar en una unidad distinta de la del sistema.
- `PG_BIN_DIR`: carpeta con `pg_dump`, `pg_restore` y `psql`. En producción es obligatoria (ruta
  absoluta de una carpeta que existe): no se busca en el `PATH`, que podría llevar a un programa
  puesto por otro usuario. En desarrollo, si falta, se busca en el `PATH` (nunca en la carpeta
  actual).
- `APP_ENV`: `production` (por omisión, igual que la app) o `development`.
- `BACKUP_PG_URL`: URL con el rol que copia; si falta se usa `DATABASE_URL`.
- `RESTORE_PG_URL`: URL con el rol que puede crear bases de datos para la prueba de
  restauración; si falta se usa la de la copia.
- `BACKUP_MAX_AGE_HOURS` (36), `RESTORE_TEST_MAX_AGE_DAYS` (35).
- `STATUS_FILE`: estado de las copias (por defecto `logs\\backup-status.json`, local).
"""

import os
import re
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import URL, make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
PROJECT_DIR = BACKEND_DIR.parent
ENV_FILE = BACKEND_DIR / ".env"

# Solo estas claves se leen de `.env`; el resto de secretos de ese archivo no se tocan.
_ENV_FILE_KEYS = (
    "BACKUP_DIR",
    "PG_BIN_DIR",
    "BACKUP_PG_URL",
    "RESTORE_PG_URL",
    "DATABASE_URL",
    "BACKUP_MAX_AGE_HOURS",
    "RESTORE_TEST_MAX_AGE_DAYS",
    "STATUS_FILE",
    "APP_ENV",
)

DEFAULT_DATABASE_URL = "sqlite:///./flowner.db"
DEFAULT_BACKUP_MAX_AGE_HOURS = 36
DEFAULT_RESTORE_TEST_MAX_AGE_DAYS = 35

# Códigos de salida de los comandos.
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_BAD_BACKUP_DIR = 2


class OpsError(Exception):
    """Error operativo con mensaje en español y código de salida."""

    def __init__(self, message: str, exit_code: int = EXIT_FAILED) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


@dataclass(frozen=True)
class OpsConfig:
    backup_dir: Path | None
    pg_bin_dir: Path | None
    database_url: str
    backup_url: str
    restore_url: str
    backup_max_age_hours: int
    restore_test_max_age_days: int
    status_file: Path
    # En producción `PG_BIN_DIR` es obligatoria (ver `find_pg_tool`). Por omisión no, para las
    # configuraciones armadas a mano (pruebas).
    production: bool = False


def _read_env_file(path: Path) -> dict[str, str]:
    """Lee `CLAVE=valor` del archivo, solo para las claves de `_ENV_FILE_KEYS`."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key not in _ENV_FILE_KEYS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def _positive_int(value: str | None, default: int, name: str) -> int:
    if value is None or not value.strip():
        return default
    try:
        number = int(value)
    except ValueError:
        raise OpsError(f"{name} debe ser un número entero positivo.") from None
    if number < 1:
        raise OpsError(f"{name} debe ser un número entero positivo.")
    return number


def _path(value: str, base: Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else base / path


def load_config(env: Mapping[str, str] | None = None, env_file: Path | bool = True) -> OpsConfig:
    """Arma la configuración. `env` sustituye a `os.environ` (pruebas); `env_file=False` no lee
    `.env`; `env_file=True` usa `backend/.env` (se busca al llamar, así una prueba puede cambiar
    `ENV_FILE`). Las variables de entorno mandan sobre el archivo.
    """
    values: dict[str, str] = {}
    if env_file is not False:
        values.update(_read_env_file(ENV_FILE if env_file is True else env_file))
    source = os.environ if env is None else env
    values.update({k: v for k in _ENV_FILE_KEYS if (v := source.get(k)) is not None and v != ""})

    backup_dir = values.get("BACKUP_DIR")
    pg_bin = values.get("PG_BIN_DIR")
    production = values.get("APP_ENV", "production").strip().lower() == "production"
    database_url = values.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    backup_url = values.get("BACKUP_PG_URL", database_url)
    return OpsConfig(
        backup_dir=_path(backup_dir, PROJECT_DIR) if backup_dir else None,
        # En producción la ruta se guarda tal cual para poder exigir que sea absoluta.
        pg_bin_dir=(Path(pg_bin).expanduser() if production else _path(pg_bin, PROJECT_DIR))
        if pg_bin
        else None,
        database_url=database_url,
        backup_url=backup_url,
        restore_url=values.get("RESTORE_PG_URL", backup_url),
        backup_max_age_hours=_positive_int(
            values.get("BACKUP_MAX_AGE_HOURS"), DEFAULT_BACKUP_MAX_AGE_HOURS, "BACKUP_MAX_AGE_HOURS"
        ),
        restore_test_max_age_days=_positive_int(
            values.get("RESTORE_TEST_MAX_AGE_DAYS"),
            DEFAULT_RESTORE_TEST_MAX_AGE_DAYS,
            "RESTORE_TEST_MAX_AGE_DAYS",
        ),
        status_file=_path(values["STATUS_FILE"], PROJECT_DIR)
        if "STATUS_FILE" in values
        else PROJECT_DIR / "logs" / "backup-status.json",
        production=production,
    )


# --- URL de base de datos --------------------------------------------------------------------


def redact_url(url: str) -> str:
    """La URL sin contraseña, segura para mostrar o registrar."""
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:  # noqa: BLE001  # la URL puede venir mal escrita; no debe filtrar nada
        return "<URL de base de datos no válida>"


def _password_of(url: str) -> str | None:
    try:
        return make_url(url).password
    except Exception:  # noqa: BLE001  # una URL mal escrita no tiene contraseña que ocultar
        return None


def scrub(text: str, *urls: str) -> str:
    """Quita de un texto (la salida de un programa externo) las contraseñas de las URL dadas."""
    for url in urls:
        password = _password_of(url)
        if password:
            text = text.replace(password, "***")
    return text


def parse_url(url: str) -> URL:
    try:
        return make_url(url)
    except Exception:  # noqa: BLE001
        raise OpsError("La URL de la base de datos no es válida.") from None


def dialect_of(url: str) -> str:
    """`postgresql` o `sqlite`; cualquier otro motor no tiene copias."""
    name = parse_url(url).get_backend_name()
    if name not in ("postgresql", "sqlite"):
        raise OpsError(f"Motor de base de datos sin soporte para copias: {name}.")
    return name


def sqlite_path(url: str) -> Path:
    parsed = parse_url(url)
    database = parsed.database
    if not database or database == ":memory:":
        raise OpsError("La base SQLite no está en un archivo; no se puede copiar.")
    return Path(database)


# Lo único que se hereda del entorno del proceso a `pg_dump`/`pg_restore`: lo que Windows y libpq
# necesitan para arrancar y localizar su configuración. No se copia nada más (ni `DATABASE_URL`,
# ni claves, ni el resto de las variables del servicio).
_INHERITED_ENV = (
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
)


def _inherited(name: str) -> str | None:
    """El valor de la variable heredada; en Windows los nombres no distinguen mayúsculas."""
    if name in os.environ:
        return os.environ[name]
    lowered = name.lower()
    return next((v for k, v in os.environ.items() if k.lower() == lowered), None)


def pg_env(url: str) -> dict[str, str]:
    """Entorno mínimo de libpq para un proceso hijo: la contraseña nunca va en la línea de
    comandos y el hijo no recibe el resto de las variables del proceso. Si la URL no trae
    contraseña se usa `PGPASSWORD` del entorno (o `PGPASSFILE`).
    """
    parsed = parse_url(url)
    env: dict[str, str] = {}
    for name in _INHERITED_ENV:
        value = _inherited(name)
        if value is not None:
            env[name] = value
    if not parsed.password and (inherited := _inherited("PGPASSWORD")):
        env["PGPASSWORD"] = inherited
    mapping = {
        "PGHOST": parsed.host,
        "PGPORT": str(parsed.port) if parsed.port else None,
        "PGUSER": parsed.username,
        "PGPASSWORD": parsed.password,
        "PGDATABASE": parsed.database,
    }
    for key, value in mapping.items():
        if value:
            env[key] = value
    for query_key, env_key in (
        ("sslmode", "PGSSLMODE"),
        ("sslrootcert", "PGSSLROOTCERT"),
        ("connect_timeout", "PGCONNECT_TIMEOUT"),
    ):
        value = parsed.query.get(query_key)
        if isinstance(value, str) and value:
            env[env_key] = value
    return env


def with_database(url: str, database: str) -> str:
    """La misma URL apuntando a otra base (con la contraseña tal cual, para usar en memoria)."""
    return parse_url(url).set(database=database).render_as_string(hide_password=False)


# --- Herramientas de PostgreSQL --------------------------------------------------------------


def _search_path(name: str) -> str | None:
    """Busca el programa solo en las carpetas absolutas del `PATH`, nunca en la carpeta actual
    (`shutil.which` en Windows mira primero ahí: un `pg_dump.exe` puesto en la carpeta desde la
    que se lanza la copia se ejecutaría con las credenciales de la copia).
    """
    suffixes = [".exe"] if sys.platform == "win32" else [""]
    current = Path.cwd().resolve()
    for folder in (os.environ.get("PATH") or "").split(os.pathsep):
        if not folder or not Path(folder).is_absolute():
            continue
        try:
            directory = Path(folder).resolve()
        except OSError:
            continue
        if directory == current:
            continue
        for suffix in suffixes:
            candidate = directory / f"{name}{suffix}"
            if candidate.is_file():
                return str(candidate)
    return None


def find_pg_tool(config: OpsConfig, name: str) -> str:
    """Ruta de `pg_dump`, `pg_restore` o `psql`.

    En producción solo vale `PG_BIN_DIR` (obligatoria, absoluta y existente; si no, `OpsError` con
    código 2). En desarrollo, sin `PG_BIN_DIR`, se busca en el `PATH` (sin la carpeta actual).
    """
    suffix = ".exe" if sys.platform == "win32" else ""
    folder = config.pg_bin_dir
    if config.production:
        if folder is None:
            raise OpsError(
                "En producción hay que fijar PG_BIN_DIR: la carpeta de las herramientas de "
                f"PostgreSQL (con {name}). No se busca en el PATH.",
                EXIT_BAD_BACKUP_DIR,
            )
        if not folder.is_absolute():
            raise OpsError(
                f"PG_BIN_DIR ({folder}) debe ser una ruta absoluta en producción.",
                EXIT_BAD_BACKUP_DIR,
            )
        if not folder.is_dir():
            raise OpsError(
                f"No se encontró {name}: PG_BIN_DIR ({folder}) no existe.", EXIT_BAD_BACKUP_DIR
            )
    if folder is not None:
        candidate = folder / f"{name}{suffix}"
        if candidate.is_file():
            return str(candidate)
        raise OpsError(f"No se encontró {name} en PG_BIN_DIR ({folder}).")
    found = _search_path(name)
    if found is None:
        raise OpsError(
            f"No se encontró {name}. Instala las herramientas de PostgreSQL o fija PG_BIN_DIR."
        )
    return found


# --- Carpeta de copias -----------------------------------------------------------------------


def is_on_system_drive(path: Path) -> bool:
    """¿La carpeta está en la misma unidad que el sistema? En Windows se compara la letra de unidad
    con `%SystemDrive%`; en otros sistemas, el dispositivo con el de `/`.
    """
    resolved = Path(os.path.abspath(path))
    try:
        resolved = resolved.resolve()
    except OSError:
        pass
    if os.name == "nt":
        system_drive = os.environ.get("SystemDrive", "C:").rstrip("\\/").upper()
        return resolved.drive.upper() == system_drive
    try:
        return os.stat(resolved).st_dev == os.stat("/").st_dev
    except OSError:
        return True


DriveCheck = Callable[[Path], bool]


def check_backup_dir(config: OpsConfig, drive_check: DriveCheck | None = None) -> Path:
    """Verifica `BACKUP_DIR`: configurada, fuera de la unidad del sistema, existente y escribible.

    Nunca crea la carpeta ni cae a otra: si algo falla, `OpsError` con código 2.
    """
    on_system_drive = drive_check or is_on_system_drive
    directory = config.backup_dir
    if directory is None:
        raise OpsError(
            "No se configuró BACKUP_DIR: indica la carpeta del disco externo para las copias.",
            EXIT_BAD_BACKUP_DIR,
        )
    if on_system_drive(directory):
        raise OpsError(
            f"BACKUP_DIR ({directory}) está en la unidad del sistema. Las copias van solo a un "
            "disco externo: apunta BACKUP_DIR a otra unidad.",
            EXIT_BAD_BACKUP_DIR,
        )
    if not directory.is_dir():
        raise OpsError(
            f"El disco de copias no está conectado o la carpeta no existe: {directory}.",
            EXIT_BAD_BACKUP_DIR,
        )
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".flowner-escritura-"):
            pass
    except OSError:
        raise OpsError(
            f"No se puede escribir en la carpeta de copias: {directory}.", EXIT_BAD_BACKUP_DIR
        ) from None
    return directory


# --- Nombres de archivos de copia ------------------------------------------------------------

BACKUP_NAME = re.compile(r"^flowner-(\d{8})-(\d{6})\.(dump|sqlite)$")
CHECKSUM_SUFFIX = ".sha256"
