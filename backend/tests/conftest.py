"""Fixtures comunes. La base de pruebas se construye con las migraciones reales de Alembic,
no con `create_all`, para que las pruebas vean también los disparadores y los índices parciales.
"""

import os

# La configuración por defecto es la de producción; las pruebas corren como desarrollo. Debe
# fijarse antes de importar la app, que lee la configuración al cargarse.
os.environ.setdefault("APP_ENV", "development")

import itertools
import shutil
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from app import clock
from app.db import get_db, make_engine
from app.main import app
from app.models import User
from app.security.passwords import hash_password

BACKEND_DIR = Path(__file__).resolve().parent.parent

PASSWORD = "clave-de-prueba-123"
ADMIN_EMAIL = "lider@empresa.co"
DEV_EMAIL = "dev1@empresa.co"
DEV2_EMAIL = "dev2@empresa.co"


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


# Con `FLOWNER_TEST_DATABASE_URL` (superusuario de un PostgreSQL de pruebas, por ejemplo
# `postgresql+psycopg://flowner_pg:...@127.0.0.1:54329/postgres`) la suite corre sobre PostgreSQL:
# una base plantilla migrada una vez por sesión y una copia por prueba. Sin ella, todo corre en
# SQLite como siempre.
PG_ADMIN_URL = os.environ.get("FLOWNER_TEST_DATABASE_URL") or None
_db_counter = itertools.count(1)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Con la base de PostgreSQL activa se omiten las pruebas hechas para SQLite.

    Son las de un módulo cuyo nombre lleva `_sqlite` o las marcadas con `@pytest.mark.sqlite_only`:
    usan la base como un archivo (`db_url` de SQLite, `template_db`). Siguen corriendo en la suite
    normal de SQLite.
    """
    if PG_ADMIN_URL is None:
        return
    skip = pytest.mark.skip(reason="Prueba exclusiva de SQLite (archivo de base de datos)")
    for item in items:
        if "_sqlite" in item.path.stem or item.get_closest_marker("sqlite_only"):
            item.add_marker(skip)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "sqlite_only: usa la base como archivo SQLite; se omite en PostgreSQL"
    )


def _pg_url(database: str) -> str:
    assert PG_ADMIN_URL is not None
    return make_url(PG_ADMIN_URL).set(database=database).render_as_string(hide_password=False)


def _pg_admin_engine() -> Engine:
    # AUTOCOMMIT: CREATE/DROP DATABASE no pueden ir dentro de una transacción.
    return create_engine(PG_ADMIN_URL, isolation_level="AUTOCOMMIT")


def pg_create_database(name: str, template: str | None = None) -> None:
    admin = _pg_admin_engine()
    try:
        with admin.connect() as conn:
            suffix = f' TEMPLATE "{template}"' if template else ""
            conn.execute(text(f'CREATE DATABASE "{name}"{suffix}'))
    finally:
        admin.dispose()


def pg_drop_database(name: str) -> None:
    admin = _pg_admin_engine()
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def pg_admin_url() -> str:
    """URL del superusuario de pruebas; las pruebas de PostgreSQL se omiten si no existe."""
    if PG_ADMIN_URL is None:
        pytest.skip("Falta FLOWNER_TEST_DATABASE_URL: no hay PostgreSQL de pruebas")
    return PG_ADMIN_URL


@pytest.fixture(scope="session")
def pg_template() -> Iterator[str | None]:
    """Base plantilla de PostgreSQL migrada una sola vez (None si se corre en SQLite)."""
    if PG_ADMIN_URL is None:
        yield None
        return
    name = f"flowner_test_tpl_{os.getpid()}"
    pg_drop_database(name)
    pg_create_database(name)
    try:
        command.upgrade(alembic_config(_pg_url(name)), "head")
        yield name
    finally:
        pg_drop_database(name)


@pytest.fixture
def db_url(
    request: pytest.FixtureRequest, tmp_path: Path, pg_template: str | None
) -> Iterator[str]:
    """URL de la base de la prueba.

    Si la prueba pide `engine` (directa o indirectamente) la base ya viene migrada (copia de la
    plantilla); si solo pide `db_url` queda vacía, para probar las migraciones desde cero.
    """
    if pg_template is None:
        yield f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
        return
    name = f"flowner_test_{os.getpid()}_{next(_db_counter)}"
    pg_create_database(name, template=pg_template if "engine" in request.fixturenames else None)
    try:
        yield _pg_url(name)
    finally:
        pg_drop_database(name)


@pytest.fixture(scope="session")
def template_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Base creada una sola vez con las migraciones reales; cada prueba recibe una copia."""
    path = tmp_path_factory.mktemp("template") / "template.db"
    command.upgrade(alembic_config(f"sqlite:///{path.as_posix()}"), "head")
    return path


@pytest.fixture
def engine(
    request: pytest.FixtureRequest, db_url: str, pg_template: str | None, tmp_path: Path
) -> Iterator[Engine]:
    if pg_template is None:
        # La plantilla de SQLite solo se crea si de verdad se usa SQLite.
        shutil.copy(request.getfixturevalue("template_db"), tmp_path / "test.db")
    eng = make_engine(db_url)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as db:
        yield db


class FakeClock:
    """Reloj controlable para probar vencimientos de sesión y ventanas de intentos."""

    def __init__(self) -> None:
        self.current = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> None:
        self.current += timedelta(**kwargs)


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Todas las pruebas corren con un reloj fijo: así no dependen de la fecha real."""
    fake = FakeClock()
    monkeypatch.setattr(clock, "now", fake.now)
    return fake


@pytest.fixture(scope="session")
def password_hash() -> str:
    """Argon2 es lento a propósito: el hash de la contraseña de prueba se calcula una sola vez."""
    return hash_password(PASSWORD)


@pytest.fixture
def users(engine: Engine, password_hash: str) -> dict[str, int]:
    """Un líder (administrador y desarrollador) y dos desarrolladores."""
    created = {}
    with Session(engine, expire_on_commit=False) as db:
        for name, email, admin in (
            ("Líder", ADMIN_EMAIL, True),
            ("Desarrollador 1", DEV_EMAIL, False),
            ("Desarrollador 2", DEV2_EMAIL, False),
        ):
            user = User(
                name=name,
                email=email,
                password_hash=password_hash,
                is_admin=admin,
                is_developer=True,
            )
            db.add(user)
            db.flush()
            created[email] = user.id
        db.commit()
    return created


@pytest.fixture
def new_client(engine: Engine) -> Iterator[Callable[[], TestClient]]:
    """Fábrica de clientes HTTP, cada uno con sus propias cookies, sobre la base de pruebas."""

    def override_get_db() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    created: list[TestClient] = []

    def factory() -> TestClient:
        client = TestClient(app)
        created.append(client)
        return client

    yield factory
    for client in created:
        client.close()
    app.dependency_overrides.clear()


@pytest.fixture
def anonymous(new_client: Callable[[], TestClient]) -> TestClient:
    return new_client()


@pytest.fixture
def login(new_client: Callable[[], TestClient], users: dict[str, int]) -> Callable[..., TestClient]:
    """Devuelve un cliente con la sesión abierta y el token CSRF puesto en sus cabeceras."""

    def do_login(email: str = ADMIN_EMAIL, password: str = PASSWORD) -> TestClient:
        client = new_client()
        response = client.post("/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        return client

    return do_login


@pytest.fixture
def admin(login: Callable[..., TestClient]) -> TestClient:
    return login(ADMIN_EMAIL)


@pytest.fixture
def dev(login: Callable[..., TestClient]) -> TestClient:
    return login(DEV_EMAIL)
