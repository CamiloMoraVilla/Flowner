"""Ayudantes de las pruebas de PostgreSQL (`tests/pg/`): URLs, roles, hilos simultáneos."""

import os
import secrets
import shutil
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url

from tests.conftest import BACKEND_DIR, PG_ADMIN_URL

ROLES_SQL = BACKEND_DIR / "sql" / "roles.sql"


def url_for(database: str, user: str | None = None, password: str | None = None) -> str:
    """URL del clúster de pruebas para otra base y, opcionalmente, otro rol."""
    assert PG_ADMIN_URL is not None
    url = make_url(PG_ADMIN_URL).set(database=database)
    if user is not None:
        url = url.set(username=user, password=password)
    return url.render_as_string(hide_password=False)


def find_psql() -> str | None:
    found = shutil.which("psql")
    if found:
        return found
    local = BACKEND_DIR.parent / "tools" / "postgres" / "bin" / "psql.exe"
    return str(local) if local.exists() else None


@dataclass(frozen=True)
class RoleSet:
    """Roles de prueba (nombres propios de esta ejecución) y sus contraseñas al azar."""

    owner: str
    app: str
    backup: str
    owner_password: str
    app_password: str
    backup_password: str

    @classmethod
    def new(cls) -> RoleSet:
        tag = f"{os.getpid()}_{secrets.token_hex(3)}"
        return cls(
            owner=f"flowner_h7fix_t{tag}_owner",
            app=f"flowner_h7fix_t{tag}_app",
            backup=f"flowner_h7fix_t{tag}_backup",
            owner_password=secrets.token_urlsafe(24),
            app_password=secrets.token_urlsafe(24),
            backup_password=secrets.token_urlsafe(24),
        )


def run_roles_sql(database: str, roles: RoleSet) -> subprocess.CompletedProcess[str]:
    """Corre `backend/sql/roles.sql` con psql como superusuario; las claves van por entorno."""
    psql = find_psql()
    assert psql is not None
    admin = make_url(PG_ADMIN_URL)
    env = {
        **os.environ,
        "PGPASSWORD": str(admin.password),
        "FLOWNER_OWNER_PASSWORD": roles.owner_password,
        "FLOWNER_APP_PASSWORD": roles.app_password,
        "FLOWNER_BACKUP_PASSWORD": roles.backup_password,
    }
    return subprocess.run(  # noqa: S603  (ruta y argumentos fijos, todo de las pruebas)
        [
            psql,
            "-h",
            str(admin.host),
            "-p",
            str(admin.port),
            "-U",
            str(admin.username),
            "-d",
            database,
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            f"dbname={database}",
            "-v",
            f"owner_role={roles.owner}",
            "-v",
            f"app_role={roles.app}",
            "-v",
            f"backup_role={roles.backup}",
            "-f",
            str(ROLES_SQL),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def role_url(database: str, roles: RoleSet, which: str) -> str:
    if which == "owner":
        return url_for(database, roles.owner, roles.owner_password)
    if which == "backup":
        return url_for(database, roles.backup, roles.backup_password)
    return url_for(database, roles.app, roles.app_password)


def find_pg_tool(name: str) -> str | None:
    """Ruta de un programa de PostgreSQL (pg_dump, pg_restore) en el PATH o junto a psql."""
    found = shutil.which(name)
    if found:
        return found
    psql = find_psql()
    if psql is None:
        return None
    candidate = Path(psql).with_name(name + Path(psql).suffix)
    return str(candidate) if candidate.exists() else None


def plain_engine(url: str, **kwargs: Any) -> Engine:
    return create_engine(url, **kwargs)


def run_simultaneously(calls: Sequence[Callable[[], Any]], timeout: float = 120) -> list[Any]:
    """Ejecuta cada llamada en su hilo, todas a la vez (barrera); devuelve su resultado o la
    excepción tal cual (no se silencia ni se reintenta).
    """
    barrier = threading.Barrier(len(calls))
    results: list[Any] = [None] * len(calls)
    finished = [False] * len(calls)

    def worker(index: int, call: Callable[[], Any]) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = call()
        except Exception as exc:
            results[index] = exc
        finished[index] = True

    threads = [threading.Thread(target=worker, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=timeout)
    assert all(finished), f"hilos sin terminar (posible bloqueo): {finished}"
    return results
