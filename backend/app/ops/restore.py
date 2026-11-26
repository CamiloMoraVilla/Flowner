"""Restauración y prueba de restauración de las copias (`python -m app.ops.restore`).

Restaurar a una base nueva o vacía:

    python -m app.ops.restore --file flowner-20261119-020000.dump --target-url <URL>
        [--replace-empty-schema] [--role flowner_owner]

La URL lleva la contraseña: en vez de escribirla en la línea de comandos, guárdala en una variable
de entorno y usa `--target-url-env NOMBRE` (así lo hace `scripts\\restore.ps1`). Antes de tocar
nada se comprueba la suma SHA-256 de la copia. En PostgreSQL se usa `pg_restore --no-owner` (los
objetos quedan a nombre del rol que restaura o de `--role`); como la copia no lleva permisos, hay
que volver a aplicar `backend/sql/roles.sql` después de restaurar en el servidor.

Prueba de restauración (la mensual): `--verify` (con `--file` opcional) o `--test-latest`. Restaura
la copia en una base temporal (`flowner_restoretest_<fecha>`; en SQLite, un archivo temporal),
comprueba que está íntegra y la borra. Actualiza el estado de las copias.
"""

import argparse
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import and_, column, create_engine, func, inspect, literal, select, text
from sqlalchemy import table as sa_table
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.pool import NullPool

from app import clock
from app.ops import opsconfig
from app.ops.backup import check_sqlite_file, run_tool, sha256_of, tool_failure
from app.ops.backup import list_backups as list_backup_files
from app.ops.opsconfig import (
    BACKEND_DIR,
    CHECKSUM_SUFFIX,
    EXIT_FAILED,
    EXIT_OK,
    OpsConfig,
    OpsError,
)
from app.ops.status import read_status_file, update_status_file

TEMP_DB_PREFIX = "flowner_restoretest_"
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
# Tablas de las que se comparan los conteos con la base de origen.
COUNTED_TABLES = ("users", "tasks", "clients")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class VerifyResult:
    backup: Path
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)


# --- Utilidades ------------------------------------------------------------------------------


def _engine(url: str, *, autocommit: bool = False) -> Engine:
    """Motor sin reserva de conexiones. `postgresql://` se toma como psycopg 3 (el instalado)."""
    parsed = opsconfig.parse_url(url)
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+psycopg")
    options = {"isolation_level": "AUTOCOMMIT"} if autocommit else {}
    return create_engine(parsed, poolclass=NullPool, **options)


def _connection_error(error: Exception, *urls: str) -> OpsError:
    first = (str(error).strip().splitlines() or ["sin detalle"])[0]
    return OpsError("No se pudo conectar con la base de datos: " + opsconfig.scrub(first, *urls))


def _identifier(name: str, what: str) -> str:
    if not _IDENTIFIER.match(name):
        raise OpsError(f"{what} no es un nombre válido: usa letras, números y guion bajo.")
    return name


def verify_checksum(path: Path) -> None:
    """Compara la copia con su `.sha256`. Sin suma o con otra suma, no se sigue."""
    sidecar = path.with_name(path.name + CHECKSUM_SUFFIX)
    try:
        expected = sidecar.read_text(encoding="ascii").split()[0].lower()
    except OSError, IndexError:
        raise OpsError(
            f"Falta la suma de verificación {sidecar.name} junto a la copia: no se restaura."
        ) from None
    if sha256_of(path) != expected:
        raise OpsError(f"La copia {path.name} no coincide con su suma SHA-256: está dañada.")


SHA_MISMATCH = (
    "La suma SHA-256 de {name} no coincide con la que quedó registrada en este equipo al "
    "hacer la copia (STATUS_FILE): alguien pudo reemplazar el archivo y su .sha256."
)


def local_sha_matches(config: OpsConfig, path: Path) -> bool | None:
    """¿El SHA-256 del archivo es el que este equipo registró al hacer esa copia?

    `None` si no hay registro local de esa copia (solo se guarda el de la última). El `.sha256`
    junto a la copia vive en el mismo disco que ella: quien reemplaza el archivo puede reemplazar
    también la suma; el estado local (en el disco del servidor) no.
    """
    data = read_status_file(config.status_file)
    expected = data.get("last_backup_sha256")
    if data.get("last_backup_file") != path.name or not isinstance(expected, str):
        return None
    return sha256_of(path) == expected.lower()


def _locate(config: OpsConfig, file: str) -> Path:
    path = Path(file)
    if not path.is_file() and config.backup_dir and path.name == file:
        path = config.backup_dir / file
    if not path.is_file():
        raise OpsError(f"No se encontró la copia: {file}.")
    if path.suffix not in (".dump", ".sqlite"):
        raise OpsError("El archivo no es una copia de Flowner (.dump o .sqlite).")
    return path


# --- Base destino ----------------------------------------------------------------------------

_PG_TABLES = text(
    "SELECT n.nspname || '.' || c.relname FROM pg_class c "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') "
    "AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%'"
)


def _ensure_pg_database(url: str) -> None:
    """Crea la base destino si no existe (necesita permiso CREATEDB en el servidor)."""
    parsed = opsconfig.parse_url(url)
    name = _identifier(parsed.database or "", "El nombre de la base destino")
    admin = _engine(opsconfig.with_database(url, "postgres"), autocommit=True)
    try:
        with admin.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            ).first()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{name}"'))
    except DBAPIError as error:
        raise OpsError(
            f"La base destino {name} no existe y no se pudo crear: "
            + opsconfig.scrub((str(error.orig or error).splitlines() or [""])[0], url)
        ) from None
    finally:
        admin.dispose()


def _non_empty_tables(engine: Engine, tables: Sequence[str]) -> list[str]:
    found: list[str] = []
    with engine.connect() as connection:
        for qualified in tables:
            *schema, name = qualified.split(".")
            if name == "alembic_version":
                continue
            relation = sa_table(name, schema=schema[0] if schema else None)
            if connection.execute(select(literal(1)).select_from(relation).limit(1)).first():
                found.append(qualified)
    return found


def _prepare_pg_target(url: str, replace_empty_schema: bool) -> None:
    _ensure_pg_database(url)
    engine = _engine(url, autocommit=True)
    try:
        try:
            with engine.connect() as connection:
                tables = [row[0] for row in connection.execute(_PG_TABLES)]
        except DBAPIError as error:
            raise _connection_error(error, url) from None
        if not tables:
            return
        if not replace_empty_schema:
            raise OpsError(
                "La base destino ya tiene tablas: la restauración va en una base nueva o vacía "
                "(o usa --replace-empty-schema si solo tiene tablas sin datos)."
            )
        occupied = _non_empty_tables(engine, tables)
        if occupied:
            raise OpsError(
                "La base destino tiene datos (" + ", ".join(sorted(occupied)[:5]) + "): no se "
                "reemplaza. Restaura en una base nueva."
            )
        with engine.connect() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    finally:
        engine.dispose()


def _sqlite_has_tables(path: Path) -> list[str]:
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        raise OpsError(f"El archivo destino no es una base SQLite válida: {path}.") from None
    return [row[0] for row in rows]


def _prepare_sqlite_target(path: Path, replace_empty_schema: bool) -> None:
    if not path.parent.is_dir():
        raise OpsError(f"La carpeta destino no existe: {path.parent}.")
    if not path.exists() or path.stat().st_size == 0:
        return
    tables = _sqlite_has_tables(path)
    if not tables:
        return
    if not replace_empty_schema:
        raise OpsError(
            "La base destino ya tiene tablas: la restauración va en una base nueva o vacía "
            "(o usa --replace-empty-schema si solo tiene tablas sin datos)."
        )
    engine = _engine(f"sqlite:///{path.as_posix()}")
    try:
        occupied = _non_empty_tables(engine, tables)
    finally:
        engine.dispose()
    if occupied:
        raise OpsError(
            "La base destino tiene datos (" + ", ".join(sorted(occupied)[:5]) + "): no se "
            "reemplaza. Restaura en una base nueva."
        )


# --- Restauración ----------------------------------------------------------------------------


def restore_backup(
    config: OpsConfig,
    file: Path,
    target_url: str,
    *,
    replace_empty_schema: bool = False,
    role: str | None = None,
    check_local_sha: bool = True,
) -> None:
    """Restaura `file` en la base de `target_url` (nueva o vacía). Lanza `OpsError` si no puede.

    Si el SHA-256 de la copia no es el registrado en este equipo, avisa por la salida de errores
    y sigue (restaurar es una urgencia; la decisión es de quien restaura).
    """
    verify_checksum(file)
    if check_local_sha and local_sha_matches(config, file) is False:
        print("AVISO: " + SHA_MISMATCH.format(name=file.name), file=sys.stderr)
    kind = "postgresql" if file.suffix == ".dump" else "sqlite"
    if opsconfig.dialect_of(target_url) != kind:
        raise OpsError(
            f"La copia {file.name} es de {kind} pero la base destino es de otro tipo de motor."
        )
    if role is not None:
        _identifier(role, "El rol")

    if kind == "sqlite":
        target = opsconfig.sqlite_path(target_url)
        _prepare_sqlite_target(target, replace_empty_schema)
        check_sqlite_file(file)
        partial = target.with_name(target.name + ".restoring")
        partial.unlink(missing_ok=True)
        try:
            source = sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True)
            try:
                destination = sqlite3.connect(partial)
                try:
                    source.backup(destination)
                finally:
                    destination.close()
            finally:
                source.close()
            check_sqlite_file(partial)
            partial.replace(target)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        return

    _prepare_pg_target(target_url, replace_empty_schema)
    database = _identifier(opsconfig.parse_url(target_url).database or "", "La base destino")
    args = ["--no-owner", "--single-transaction", f"--dbname={database}"]
    if role:
        args.append(f"--role={role}")
    args.append(str(file))
    result = run_tool(config, "pg_restore", args, target_url)
    if result.returncode != 0:
        raise tool_failure("pg_restore", result, target_url)


# --- Prueba de restauración ------------------------------------------------------------------


def _alembic_head() -> str | None:
    alembic_config = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(alembic_config).get_current_head()


def _table_count(engine: Engine, name: str) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(select(func.count()).select_from(sa_table(name))).scalar_one()
        )


def _check_alembic(engine: Engine) -> Check:
    try:
        with engine.connect() as connection:
            current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except SQLAlchemyError:
        return Check("Revisión de Alembic", False, "La copia no tiene la tabla alembic_version.")
    head = _alembic_head()
    if current != head:
        return Check(
            "Revisión de Alembic", False, f"La copia está en {current}; se esperaba {head}."
        )
    return Check("Revisión de Alembic", True, f"Al día ({head}).")


def _check_triggers(engine: Engine) -> Check:
    name = "Protecciones de audit_log"
    with engine.connect() as connection:
        if engine.dialect.name == "sqlite":
            rows = connection.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'trigger' AND tbl_name = 'audit_log'"
                )
            ).all()
            found = {row[0] for row in rows}
            expected = {"audit_log_no_update", "audit_log_no_delete"}
        else:
            rows = connection.execute(
                text(
                    "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                    "WHERE c.relname = 'audit_log' AND NOT t.tgisinternal AND t.tgenabled <> 'D'"
                )
            ).all()
            found = {row[0] for row in rows}
            expected = {"audit_log_no_update_delete", "audit_log_no_truncate"}
    missing = sorted(expected - found)
    if missing:
        return Check(name, False, "Faltan los disparadores: " + ", ".join(missing) + ".")
    return Check(name, True, "Los disparadores existen y están activos.")


def _check_audit_immutable(engine: Engine) -> Check:
    """Inserta una fila de prueba en la COPIA y comprueba que no se puede editar ni borrar."""
    name = "audit_log es de solo inserción"
    try:
        with engine.begin() as connection:
            row_id = connection.execute(
                text(
                    "INSERT INTO audit_log (action, detail, created_at) "
                    "VALUES ('restore-test', '{}', :now) RETURNING id"
                ),
                {"now": clock.now().isoformat()},
            ).scalar_one()
    except SQLAlchemyError:
        return Check(name, False, "No se pudo insertar en audit_log de la copia.")
    for verb, statement in (
        ("editar", "UPDATE audit_log SET action = 'x' WHERE id = :id"),
        ("borrar", "DELETE FROM audit_log WHERE id = :id"),
    ):
        try:
            with engine.begin() as connection:
                connection.execute(text(statement), {"id": row_id})
        except DBAPIError:
            continue  # lo esperado: el disparador lo rechazó
        return Check(name, False, f"Una fila de audit_log se pudo {verb}: faltan protecciones.")
    return Check(name, True, "Editar y borrar filas de audit_log se rechaza.")


def _check_foreign_keys(engine: Engine) -> Check:
    name = "Claves foráneas"
    inspector = inspect(engine)
    broken: list[str] = []
    with engine.connect() as connection:
        for table_name in inspector.get_table_names():
            for fk in inspector.get_foreign_keys(table_name):
                child_columns, parent_columns = fk["constrained_columns"], fk["referred_columns"]
                if not child_columns or not parent_columns or not fk.get("referred_table"):
                    continue
                child = sa_table(table_name, *(column(c) for c in child_columns)).alias("c")
                parent = sa_table(fk["referred_table"], *(column(c) for c in parent_columns)).alias(
                    "p"
                )
                joined = child.outerjoin(
                    parent,
                    and_(
                        *(
                            child.c[a] == parent.c[b]
                            for a, b in zip(child_columns, parent_columns, strict=True)
                        )
                    ),
                )
                orphans = connection.execute(
                    select(func.count())
                    .select_from(joined)
                    .where(*(child.c[c].is_not(None) for c in child_columns))
                    .where(parent.c[parent_columns[0]].is_(None))
                ).scalar_one()
                if orphans:
                    broken.append(f"{table_name}.{','.join(child_columns)} ({orphans})")
    if broken:
        return Check(name, False, "Filas huérfanas en: " + "; ".join(broken) + ".")
    return Check(name, True, "Sin filas huérfanas.")


def _source_counts(source_url: str | None) -> dict[str, int] | None:
    """Conteos de la base de origen; `None` si no hay origen o no se puede consultar."""
    if source_url is None:
        return None
    try:
        engine = _engine(source_url)
    except OpsError:
        return None
    try:
        return {table: _table_count(engine, table) for table in COUNTED_TABLES}
    except SQLAlchemyError:
        return None
    finally:
        engine.dispose()


def _check_counts(engine: Engine, source: dict[str, int] | None) -> Check:
    name = "Conteos de usuarios, tareas y clientes"
    if source is None:
        return Check(name, True, "Omitido: la base de origen no está disponible para comparar.")
    empty = []
    for table in COUNTED_TABLES:
        if source[table] > 0 and _table_count(engine, table) == 0:
            empty.append(table)
    if empty:
        return Check(name, False, "La copia no tiene filas en: " + ", ".join(empty) + ".")
    return Check(name, True, "La copia tiene datos donde el origen los tenía.")


def check_restored_database(url: str, source_url: str | None) -> list[Check]:
    """Las comprobaciones de la prueba de restauración sobre la base ya restaurada."""
    source = _source_counts(source_url)
    engine = _engine(url)
    try:
        return [
            _check_alembic(engine),
            _check_triggers(engine),
            _check_audit_immutable(engine),
            _check_foreign_keys(engine),
            _check_counts(engine, source),
        ]
    except SQLAlchemyError as error:
        raise _connection_error(error, url) from None
    finally:
        engine.dispose()


def latest_backup(config: OpsConfig) -> Path:
    directory = config.backup_dir
    if directory is None:
        raise OpsError("No se configuró BACKUP_DIR: no hay de dónde tomar la última copia.")
    if not directory.is_dir():
        raise OpsError("El disco de copias no está conectado.")
    found = list_backup_files(directory)
    if not found:
        raise OpsError("No hay ninguna copia de seguridad para probar.")
    return found[0]


def verify_backup(config: OpsConfig, file: Path | None = None) -> VerifyResult:
    """Restaura la copia (la última si no se indica) en una base temporal y la comprueba."""
    backup = file or latest_backup(config)
    result = VerifyResult(backup)
    verify_checksum(backup)
    local = local_sha_matches(config, backup)
    if local is False:
        result.checks.append(
            Check("SHA-256 contra el estado local", False, SHA_MISMATCH.format(name=backup.name))
        )
    elif local is True:
        result.checks.append(
            Check("SHA-256 contra el estado local", True, "Coincide con el registrado al copiar.")
        )
    kind = "postgresql" if backup.suffix == ".dump" else "sqlite"
    source_url = config.backup_url if opsconfig.dialect_of(config.backup_url) == kind else None

    if kind == "sqlite":
        directory = Path(tempfile.mkdtemp(prefix="flowner-restoretest-"))
        try:
            url = f"sqlite:///{(directory / 'restoretest.sqlite').as_posix()}"
            restore_backup(config, backup, url, check_local_sha=False)
            result.checks.append(Check("Restauración", True, "La copia se restauró."))
            result.checks.extend(check_restored_database(url, source_url))
        finally:
            shutil.rmtree(directory, ignore_errors=True)
        return result

    name = f"{TEMP_DB_PREFIX}{clock.now():%Y%m%d%H%M%S}"
    admin_url = config.restore_url
    url = opsconfig.with_database(admin_url, name)
    try:
        restore_backup(config, backup, url, check_local_sha=False)
        result.checks.append(Check("Restauración", True, "La copia se restauró."))
        result.checks.extend(check_restored_database(url, source_url))
    finally:
        drop_temp_database(admin_url, name)
    return result


def drop_temp_database(admin_url: str, name: str) -> None:
    """Borra la base temporal de la prueba. Solo borra bases con el prefijo de las pruebas."""
    if not name.startswith(TEMP_DB_PREFIX) or not _IDENTIFIER.match(name):
        raise OpsError("Solo se pueden borrar las bases temporales de la prueba de restauración.")
    engine = _engine(opsconfig.with_database(admin_url, "postgres"), autocommit=True)
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    except DBAPIError:
        pass  # si no se pudo borrar, se avisa por el estado; no tapa el resultado de la prueba
    finally:
        engine.dispose()


# --- Línea de comandos -----------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="app.ops.restore", description="Restaura o prueba las copias de seguridad de Flowner"
    )
    parser.add_argument("--file", help="Copia a restaurar (.dump o .sqlite)")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--target-url", help="URL de la base destino (nueva o vacía)")
    target.add_argument(
        "--target-url-env", metavar="NOMBRE", help="Variable de entorno que tiene la URL destino"
    )
    parser.add_argument(
        "--replace-empty-schema",
        action="store_true",
        help="Acepta una base destino con tablas pero sin datos y la reemplaza",
    )
    parser.add_argument("--role", help="Rol que queda como dueño de lo restaurado (PostgreSQL)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--verify", action="store_true", help="Prueba de restauración")
    modes.add_argument(
        "--test-latest", action="store_true", help="Prueba de restauración de la última copia"
    )
    return parser


def _run_verify(config: OpsConfig, file: Path | None) -> int:
    def record(**changes: object) -> None:
        try:
            update_status_file(config.status_file, **changes)
        except OSError as problem:
            print(
                f"No se pudo guardar el estado de las copias: {problem.strerror}", file=sys.stderr
            )

    try:
        result = verify_backup(config, file)
    except OpsError as error:
        print(error.message, file=sys.stderr)
        record(
            last_restore_test_at=clock.now().isoformat(),
            last_restore_test_ok=False,
            last_restore_test_error=error.message,
        )
        return error.exit_code
    except Exception as error:  # noqa: BLE001
        message = (
            f"La prueba de restauración falló por un error inesperado ({type(error).__name__})."
        )
        print(message, file=sys.stderr)
        record(
            last_restore_test_at=clock.now().isoformat(),
            last_restore_test_ok=False,
            last_restore_test_error=message,
        )
        return EXIT_FAILED

    print(f"Prueba de restauración de {result.backup.name}:")
    for check in result.checks:
        print(f"  {'OK   ' if check.ok else 'FALLA'} {check.name}: {check.detail}")
    failures = [f"{c.name}: {c.detail}" for c in result.checks if not c.ok]
    record(
        last_restore_test_at=clock.now().isoformat(),
        last_restore_test_ok=result.ok,
        last_restore_test_error="; ".join(failures) if failures else None,
    )
    return EXIT_OK if result.ok else EXIT_FAILED


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        config = opsconfig.load_config()
        if args.verify or args.test_latest:
            if args.test_latest and args.file:
                parser.error("--test-latest no se combina con --file")
            file = _locate(config, args.file) if args.file else None
            return _run_verify(config, file)

        target_url = args.target_url
        if args.target_url_env:
            target_url = os.environ.get(args.target_url_env)
            if not target_url:
                raise OpsError(f"La variable {args.target_url_env} no existe o está vacía.")
        if not args.file or not target_url:
            parser.error("para restaurar hacen falta --file y --target-url (o --target-url-env)")
        restore_backup(
            config,
            _locate(config, args.file),
            target_url,
            replace_empty_schema=args.replace_empty_schema,
            role=args.role,
        )
    except OpsError as error:
        print(error.message, file=sys.stderr)
        return error.exit_code
    print(f"Restauración lista en {opsconfig.redact_url(target_url)}.")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
