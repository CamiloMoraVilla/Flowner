"""Contrato H7: copias de seguridad y restauración (`python -m app.ops.backup` / `app.ops.restore`).

Escritas desde `h7-contract.md`, sin mirar la implementación: solo se usan las líneas de comandos y
las variables de entorno del contrato, en procesos aparte.

Unidad externa: en esta máquina solo existe la unidad del sistema, así que las pruebas que necesitan
una copia correcta fijan `SystemDrive=Z:` en el entorno del proceso hijo (el contrato define la
unidad del sistema como `%SystemDrive%`). La prueba de rechazo usa el entorno real.

PostgreSQL: solo si existe `FLOWNER_TEST_DATABASE_URL` (superusuario de pruebas) y `pg_dump` en
`tools\\postgres\\bin`. La contraseña no se imprime ni se escribe en ningún archivo.
"""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db import make_engine
from app.models import Client, User
from app.services import audit
from tests.conftest import BACKEND_DIR, alembic_config


def _alembic_head() -> str:
    """Revisión head de las migraciones, leída del script (no se fija a mano)."""
    return str(ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head())


PG_BIN = BACKEND_DIR.parent / "tools" / "postgres" / "bin"
CLEAN_PREFIXES = ("DATABASE_URL", "BACKUP_", "PG", "STATUS_FILE", "RESTORE_TEST", "FLOWNER_TEST")


# --- Ejecución de los comandos ------------------------------------------------------------------


class Run:
    def __init__(self, completed: subprocess.CompletedProcess, secret: str | None = None) -> None:
        self.returncode = completed.returncode
        out = (completed.stdout or "") + (completed.stderr or "")
        self.out = out.replace(secret, "***") if secret else out
        self.secret_leaked = bool(secret) and secret in out


def child_env(external_drive: bool = True, **extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(CLEAN_PREFIXES) and k.upper() != "SYSTEMDRIVE"
    }
    env.update(
        {
            "APP_ENV": "development",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "SystemDrive": "Z:" if external_drive else os.environ.get("SystemDrive", "C:"),
        }
    )
    env.update(extra)
    return env


def run_module(module: str, *args: str, env: dict[str, str], secret: str | None = None) -> Run:
    completed = subprocess.run(  # noqa: S603
        [sys.executable, "-m", module, *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    return Run(completed, secret)


# --- Base de origen SQLite ----------------------------------------------------------------------


@pytest.fixture(scope="session")
def migrated_sqlite(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("h7src") / "migrated.db"
    command.upgrade(alembic_config(f"sqlite:///{path.as_posix()}"), "head")
    return path


def populate(url: str) -> dict[str, int]:
    """Datos de la base de origen: 2 usuarios, 1 cliente y 2 filas de auditoría."""
    engine = make_engine(url)
    try:
        with Session(engine) as db:
            for n in (1, 2):
                db.add(
                    User(
                        name=f"Persona {n}",
                        email=f"persona{n}@empresa.co",
                        password_hash="no-es-un-hash-real",
                        is_admin=n == 1,
                        is_developer=True,
                    )
                )
            db.add(Client(name="Cliente de copia"))
            db.flush()
            for n in (1, 2):
                audit.record(db, "demo.copia", entity_type="client", entity_id=n, detail={"n": n})
            db.commit()
    finally:
        engine.dispose()
    return {"users": 2, "clients": 1, "audit_log": 2}


@pytest.fixture
def source(migrated_sqlite: Path, tmp_path: Path) -> dict:
    db_path = tmp_path / "origen" / "flowner.db"
    db_path.parent.mkdir()
    db_path.write_bytes(migrated_sqlite.read_bytes())
    url = f"sqlite:///{db_path.as_posix()}"
    counts = populate(url)
    return {"url": url, "path": db_path, "counts": counts}


@pytest.fixture
def backup_dir(tmp_path: Path) -> Path:
    path = tmp_path / "disco-externo"
    path.mkdir()
    return path


@pytest.fixture
def status_file(tmp_path: Path) -> Path:
    return tmp_path / "estado" / "backup-status.json"


@pytest.fixture
def env(source, backup_dir, status_file) -> dict[str, str]:
    return child_env(
        DATABASE_URL=source["url"], BACKUP_DIR=str(backup_dir), STATUS_FILE=str(status_file)
    )


def sqlite_counts(path: Path) -> dict[str, int]:
    connection = sqlite3.connect(path)
    try:
        return {
            table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
            for table in ("users", "clients", "audit_log")
        }
    finally:
        connection.close()


def copies(folder: Path, suffix: str = ".sqlite") -> list[Path]:
    return sorted(p for p in folder.glob(f"flowner-*{suffix}"))


def read_status(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- Copia en SQLite ----------------------------------------------------------------------------


def test_backup_creates_a_verified_copy_with_checksum_and_status(
    env, backup_dir, status_file, source
):
    result = run_module("app.ops.backup", env=env)
    assert result.returncode == 0, result.out

    made = copies(backup_dir)
    assert len(made) == 1
    copy = made[0]
    parts = copy.stem.split("-")  # flowner-AAAAMMDD-HHMMSS
    assert parts[0] == "flowner" and len(parts[1]) == 8 and len(parts[2]) == 6
    assert parts[1].isdigit() and parts[2].isdigit()
    assert sqlite_counts(copy) == source["counts"]
    assert not list(backup_dir.glob("*.partial")), "la escritura atómica no deja .partial"

    sidecar = copy.with_name(copy.name + ".sha256")
    if not sidecar.exists():
        sidecar = copy.with_suffix(".sha256")
    assert sidecar.exists(), sorted(p.name for p in backup_dir.iterdir())
    assert sha256_of(copy) in sidecar.read_text(encoding="utf-8").lower()

    status = read_status(status_file)
    assert status["last_backup_ok"] is True
    assert status["last_backup_at"]
    assert status["last_backup_file"].endswith(copy.name)
    assert status["last_backup_size"] == copy.stat().st_size
    assert not status.get("last_error")


def test_backup_of_a_live_database_is_consistent(env, backup_dir, source):
    """La copia en línea ve lo que otra conexión dejó confirmado."""
    connection = sqlite3.connect(source["path"])
    connection.execute("INSERT INTO clients (name, is_active) VALUES ('Extra', 1)")
    connection.commit()
    result = run_module("app.ops.backup", env=env)
    connection.close()
    assert result.returncode == 0, result.out
    assert sqlite_counts(copies(backup_dir)[0])["clients"] == source["counts"]["clients"] + 1


def test_backup_never_writes_credentials_to_output_or_status(env, status_file):
    secret_env = dict(env, PGPASSWORD="ClaveDeCopias-5521", BACKUP_PG_URL="")
    result = run_module("app.ops.backup", env=secret_env, secret="ClaveDeCopias-5521")
    assert result.returncode == 0, result.out
    assert not result.secret_leaked
    assert "ClaveDeCopias-5521" not in status_file.read_text(encoding="utf-8")


# --- Rechazo de BACKUP_DIR ----------------------------------------------------------------------


def test_backup_dir_on_the_system_drive_is_refused(source, tmp_path, status_file):
    system_drive = os.environ.get("SystemDrive", "C:").upper()
    if tmp_path.drive.upper() != system_drive:
        pytest.skip("tmp_path no está en la unidad del sistema")
    folder = tmp_path / "en-el-sistema"
    folder.mkdir()
    env = child_env(
        external_drive=False,
        DATABASE_URL=source["url"],
        BACKUP_DIR=str(folder),
        STATUS_FILE=str(status_file),
    )
    result = run_module("app.ops.backup", env=env)
    assert result.returncode == 2, result.out
    assert result.out.strip(), "debe explicar el motivo"
    assert "Traceback" not in result.out
    assert list(folder.iterdir()) == [], "no escribe nada en la unidad del sistema"


def test_backup_dir_that_does_not_exist_is_refused_and_not_created(env, tmp_path):
    missing = tmp_path / "no-existe" / "copias"
    result = run_module("app.ops.backup", env=dict(env, BACKUP_DIR=str(missing)))
    assert result.returncode == 2, result.out
    assert "Traceback" not in result.out
    assert not missing.exists()
    assert not missing.parent.exists()


def test_backup_without_backup_dir_is_refused(env):
    env = {k: v for k, v in env.items() if k != "BACKUP_DIR"}
    result = run_module("app.ops.backup", env=env)
    assert result.returncode != 0
    assert "Traceback" not in result.out


def test_a_refused_backup_never_falls_back_to_another_folder(source, tmp_path, status_file):
    system_drive = os.environ.get("SystemDrive", "C:").upper()
    if tmp_path.drive.upper() != system_drive:
        pytest.skip("tmp_path no está en la unidad del sistema")
    folder = tmp_path / "en-el-sistema"
    folder.mkdir()
    before = {p for p in BACKEND_DIR.rglob("flowner-*.sqlite")}
    env = child_env(
        external_drive=False,
        DATABASE_URL=source["url"],
        BACKUP_DIR=str(folder),
        STATUS_FILE=str(status_file),
    )
    assert run_module("app.ops.backup", env=env).returncode == 2
    assert {p for p in BACKEND_DIR.rglob("flowner-*.sqlite")} == before
    assert not list(tmp_path.rglob("flowner-*.sqlite"))


# --- Retención 14 / 8 / 12 ----------------------------------------------------------------------


def month_back(today: date, months: int, day: int = 15) -> date:
    index = today.year * 12 + (today.month - 1) - months
    return date(index // 12, index % 12 + 1, day)


def make_copy(folder: Path, day: date, ext: str = "sqlite") -> Path:
    path = folder / f"flowner-{day:%Y%m%d}-030000.{ext}"
    path.write_bytes(b"copia de prueba")
    path.with_name(path.name + ".sha256").write_text(
        "0" * 64 + f"  {path.name}\n", encoding="utf-8"
    )
    return path


def exists(folder: Path, day: date) -> bool:
    return (folder / f"flowner-{day:%Y%m%d}-030000.sqlite").exists()


def sidecar_exists(folder: Path, day: date) -> bool:
    return any(folder.glob(f"flowner-{day:%Y%m%d}-030000*.sha256"))


def is_month_end(day: date) -> bool:
    return (day + timedelta(days=1)).month != day.month


def test_retention_keeps_14_daily_8_weekly_and_12_monthly(env, backup_dir):
    today = date.today()

    dense = {today - timedelta(days=n): n for n in range(1, 131)}  # una por día, 130 días
    for day in dense:
        make_copy(backup_dir, day)

    # Una sola copia en su mes.
    singles = {k: month_back(today, k) for k in (6, 7, 9, 10, 11, 12, 13, 14)}
    for day in singles.values():
        make_copy(backup_dir, day)

    anchor = month_back(today, 8, day=8)  # el miércoles 8-14 de un mes; el martes anterior sobra
    wednesday = next(
        anchor + timedelta(days=n) for n in range(7) if (anchor + timedelta(days=n)).weekday() == 2
    )
    tuesday = wednesday - timedelta(days=1)
    make_copy(backup_dir, wednesday)
    make_copy(backup_dir, tuesday)

    ancient = [today - timedelta(days=800), today - timedelta(days=799)]
    for day in ancient:
        make_copy(backup_dir, day)

    foreign = [
        backup_dir / "notas.txt",
        backup_dir / "flowner-notas.txt",
        backup_dir / "flowner-20200101-000000.txt",
        backup_dir / "otra-20200101-000000.sqlite",
        backup_dir / "otra-20200101-000000.dump",
    ]
    for path in foreign:
        path.write_bytes(b"ajeno")

    result = run_module("app.ops.backup", env=env)
    assert result.returncode == 0, result.out

    # Hoy hay una copia nueva.
    assert any(p.name.startswith(f"flowner-{date.today():%Y%m%d}") for p in copies(backup_dir))

    problems = []
    for day, age in dense.items():
        if age <= 12:
            expected = True  # las 14 diarias
        elif 16 <= age <= 49:
            expected = day.isoweekday() == 7 or is_month_end(day)  # semanal (domingo) o mensual
        elif age >= 75:
            expected = is_month_end(day)  # ya fuera de las 8 semanales
        else:
            continue  # zona gris entre las 8 semanas: el contrato no fija el borde exacto
        if exists(backup_dir, day) != expected:
            problems.append(
                (day.isoformat(), age, "debía existir" if expected else "debía borrarse")
            )
        if exists(backup_dir, day) != sidecar_exists(backup_dir, day):
            problems.append((day.isoformat(), age, "la copia y su .sha256 deben ir juntas"))
    assert not problems, problems

    for months, day in singles.items():
        if months <= 10:
            assert exists(backup_dir, day), f"la más reciente del mes (hace {months} meses)"
        elif months >= 13:
            assert not exists(backup_dir, day), f"fuera de los 12 meses (hace {months} meses)"
            assert not sidecar_exists(backup_dir, day)

    assert exists(backup_dir, wednesday), "la más reciente de su mes y de su semana se queda"
    assert not exists(backup_dir, tuesday), "ni la última de su semana ni de su mes: se borra"
    assert not sidecar_exists(backup_dir, tuesday)

    for day in ancient:
        assert not exists(backup_dir, day)
        assert not sidecar_exists(backup_dir, day)

    for path in foreign:
        assert path.exists(), f"{path.name} no sigue el patrón flowner-*.dump|sqlite|sha256"


def test_retention_runs_only_after_a_successful_copy(env, backup_dir):
    """Si la copia falla (origen inexistente) no se borra nada."""
    old = date.today() - timedelta(days=800)
    make_copy(backup_dir, old)
    broken = dict(env, DATABASE_URL="sqlite:///" + (backup_dir / "no-existe" / "x.db").as_posix())
    result = run_module("app.ops.backup", env=broken)
    assert result.returncode != 0
    assert "Traceback" not in result.out
    assert exists(backup_dir, old), "una copia fallida no debe disparar la limpieza"


# --- Restauración en SQLite ---------------------------------------------------------------------


@pytest.fixture
def made_copy(env, backup_dir) -> Path:
    assert run_module("app.ops.backup", env=env).returncode == 0
    return copies(backup_dir)[0]


def test_restore_round_trip_into_a_new_database(env, made_copy, source, tmp_path):
    target = tmp_path / "restaurada" / "flowner.db"
    target.parent.mkdir()
    result = run_module(
        "app.ops.restore",
        "--file",
        str(made_copy),
        "--target-url",
        f"sqlite:///{target.as_posix()}",
        env=env,
    )
    assert result.returncode == 0, result.out
    assert sqlite_counts(target) == source["counts"]
    connection = sqlite3.connect(target)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            == _alembic_head()
        )
        triggers = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_log'"
        ).fetchall()
        assert triggers, "las protecciones de audit_log deben viajar en la copia"
    finally:
        connection.close()


def test_restore_refuses_a_target_that_already_has_tables(env, made_copy, source, tmp_path):
    target = tmp_path / "ocupada.db"
    target.write_bytes(source["path"].read_bytes())
    before = sha256_of(target)
    result = run_module(
        "app.ops.restore",
        "--file",
        str(made_copy),
        "--target-url",
        f"sqlite:///{target.as_posix()}",
        env=env,
    )
    assert result.returncode != 0
    assert "Traceback" not in result.out
    assert sha256_of(target) == before, "no debe tocar una base con datos"


def test_restore_checks_the_sha256_before_touching_the_target(env, made_copy, tmp_path):
    with made_copy.open("ab") as handle:
        handle.write(b"corrupcion")
    target = tmp_path / "no-debe-existir" / "flowner.db"
    target.parent.mkdir()
    result = run_module(
        "app.ops.restore",
        "--file",
        str(made_copy),
        "--target-url",
        f"sqlite:///{target.as_posix()}",
        env=env,
    )
    assert result.returncode != 0
    assert "Traceback" not in result.out
    assert not target.exists() or target.stat().st_size == 0


@pytest.mark.parametrize("flag", ["--test-latest", "--verify"])
def test_restore_test_of_the_latest_copy_updates_the_status(env, made_copy, status_file, flag):
    result = run_module("app.ops.restore", flag, env=env)
    assert result.returncode == 0, result.out
    status = read_status(status_file)
    assert status["last_restore_test_ok"] is True
    assert status["last_restore_test_at"]
    assert status["last_backup_ok"] is True, "la prueba no pisa los datos de la copia"
    assert "Traceback" not in result.out


@pytest.mark.parametrize("flag", ["--test-latest", "--verify"])
def test_restore_test_fails_on_a_corrupted_copy_and_says_so(env, made_copy, status_file, flag):
    with made_copy.open("ab") as handle:
        handle.write(b"corrupcion")
    result = run_module("app.ops.restore", flag, env=env)
    assert result.returncode != 0
    assert "Traceback" not in result.out
    assert read_status(status_file)["last_restore_test_ok"] is False


def test_restore_test_uses_the_latest_copy(env, backup_dir, made_copy, status_file):
    """Con una copia más reciente corrupta, la prueba falla aunque la anterior esté sana."""
    newer = backup_dir / "flowner-29990101-000000.sqlite"
    newer.write_bytes(b"no es una base de datos")
    newer.with_name(newer.name + ".sha256").write_text(
        hashlib.sha256(b"no es una base de datos").hexdigest() + f"  {newer.name}\n",
        encoding="utf-8",
    )
    result = run_module("app.ops.restore", "--test-latest", env=env)
    assert result.returncode != 0
    assert read_status(status_file)["last_restore_test_ok"] is False


def test_restore_test_without_any_copy_fails_readably(env, backup_dir):
    result = run_module("app.ops.restore", "--test-latest", env=env)
    assert result.returncode != 0
    assert "Traceback" not in result.out


# --- Ida y vuelta en PostgreSQL -----------------------------------------------------------------

PG_URL = os.environ.get("FLOWNER_TEST_DATABASE_URL")
needs_pg = pytest.mark.skipif(
    not PG_URL or not (PG_BIN / "pg_dump.exe").exists(),
    reason="Sin FLOWNER_TEST_DATABASE_URL o sin tools\\postgres\\bin",
)


def pg_counts(url) -> dict[str, int]:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            counts = {
                table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
                for table in ("users", "clients", "audit_log")
            }
            counts["revision"] = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            return counts
    finally:
        engine.dispose()


@needs_pg
def test_postgres_backup_restore_round_trip(tmp_path, backup_dir, status_file):
    admin_url = make_url(PG_URL)
    password = admin_url.password or ""
    suffix = uuid.uuid4().hex[:8]
    source_db, target_db = f"flowner_h7_src_{suffix}", f"flowner_h7_dst_{suffix}"
    admin_engine = create_engine(admin_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    created = []
    try:
        with admin_engine.connect() as connection:
            for name in (source_db, target_db):
                connection.execute(text(f'CREATE DATABASE "{name}"'))
                created.append(name)

        source_url = admin_url.set(database=source_db)
        command.upgrade(alembic_config(source_url.render_as_string(hide_password=False)), "head")
        engine = make_engine(source_url.render_as_string(hide_password=False))
        try:
            with Session(engine) as db:
                for n in (1, 2):
                    db.add(
                        User(
                            name=f"Persona {n}",
                            email=f"persona{n}@empresa.co",
                            password_hash="no-es-un-hash-real",
                            is_admin=n == 1,
                            is_developer=True,
                        )
                    )
                db.add(Client(name="Cliente de copia"))
                db.flush()
                audit.record(db, "demo.copia", entity_type="client", entity_id=1, detail={})
                db.commit()
        finally:
            engine.dispose()
        expected = pg_counts(source_url)

        env = child_env(
            DATABASE_URL=source_url.render_as_string(hide_password=False),
            BACKUP_DIR=str(backup_dir),
            STATUS_FILE=str(status_file),
            PG_BIN_DIR=str(PG_BIN),
            PGPASSWORD=password,
        )
        result = run_module("app.ops.backup", env=env, secret=password)
        assert result.returncode == 0, result.out
        assert not result.secret_leaked, "la contraseña no puede salir en el registro"
        dumps = copies(backup_dir, ".dump")
        assert len(dumps) == 1
        assert sha256_of(dumps[0]) in (backup_dir / (dumps[0].name + ".sha256")).read_text().lower()
        status = read_status(status_file)
        assert status["last_backup_ok"] is True
        assert password not in json.dumps(status)

        target_url = admin_url.set(database=target_db)
        restore_args = (
            "--file",
            str(dumps[0]),
            "--target-url",
            target_url.set(password=None).render_as_string(hide_password=False),
        )
        result = run_module("app.ops.restore", *restore_args, env=env, secret=password)
        assert result.returncode == 0, result.out
        assert not result.secret_leaked
        assert pg_counts(target_url) == expected

        again = run_module("app.ops.restore", *restore_args, env=env, secret=password)
        assert again.returncode != 0, "una base con tablas no se pisa"
        assert pg_counts(target_url) == expected

        verify = run_module("app.ops.restore", "--test-latest", env=env, secret=password)
        assert verify.returncode == 0, verify.out
        assert not verify.secret_leaked
        assert read_status(status_file)["last_restore_test_ok"] is True
        with admin_engine.connect() as connection:
            leftovers = (
                connection.execute(
                    text(
                        "SELECT datname FROM pg_database WHERE datname LIKE 'flowner_restoretest_%'"
                    )
                )
                .scalars()
                .all()
            )
            for name in leftovers:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        assert not leftovers, "la base temporal de la prueba debe borrarse"
    finally:
        with admin_engine.connect() as connection:
            for name in created:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin_engine.dispose()
