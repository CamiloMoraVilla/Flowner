"""Fixtures de las pruebas propias de PostgreSQL. Sin `FLOWNER_TEST_DATABASE_URL` se omiten."""

import os
import secrets
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.conftest import (
    PG_ADMIN_URL,
    _db_counter,
    _pg_admin_engine,
    pg_create_database,
    pg_drop_database,
)
from tests.pgutil import RoleSet, find_psql, plain_engine, role_url, run_roles_sql


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    skip = pytest.mark.skipif(
        PG_ADMIN_URL is None, reason="Falta FLOWNER_TEST_DATABASE_URL: no hay PostgreSQL de pruebas"
    )
    for item in items:
        if item.path.parent.name == "pg":
            item.add_marker(skip)


@dataclass
class RoleDb:
    """Una base migrada con los roles de `roles.sql` aplicados."""

    database: str
    roles: RoleSet

    @property
    def superuser_url(self) -> str:
        from tests.pgutil import url_for

        return url_for(self.database)

    @property
    def owner_url(self) -> str:
        return role_url(self.database, self.roles, "owner")

    @property
    def backup_url(self) -> str:
        return role_url(self.database, self.roles, "backup")

    @property
    def app_url(self) -> str:
        return role_url(self.database, self.roles, "app")


def _drop_roles(roles: RoleSet) -> None:
    admin = _pg_admin_engine()
    try:
        with admin.connect() as conn:
            for name in (roles.backup, roles.app, roles.owner):
                conn.execute(text(f'DROP ROLE IF EXISTS "{name}"'))
    finally:
        admin.dispose()


def _new_role_db(pg_template: str, *, migrated: bool = True) -> Iterator[RoleDb]:
    if find_psql() is None:
        pytest.skip("No se encontró psql")
    name = f"flowner_test_roles_{os.getpid()}_{next(_db_counter)}_{secrets.token_hex(2)}"
    roles = RoleSet.new()
    pg_create_database(name, template=pg_template if migrated else None)
    try:
        done = run_roles_sql(name, roles)
        assert done.returncode == 0, done.stderr
        yield RoleDb(name, roles)
    finally:
        pg_drop_database(name)
        _drop_roles(roles)


@pytest.fixture(scope="module")
def role_db(pg_admin_url: str, pg_template: str) -> Iterator[RoleDb]:
    """Base migrada con roles, compartida por el módulo: para pruebas que no la dejan cambiada."""
    yield from _new_role_db(pg_template)


@pytest.fixture
def fresh_role_db(pg_admin_url: str, pg_template: str) -> Iterator[RoleDb]:
    """Igual que `role_db`, pero propia de cada prueba."""
    yield from _new_role_db(pg_template)


@pytest.fixture
def empty_role_db(pg_admin_url: str, pg_template: str) -> Iterator[RoleDb]:
    """Base vacía (sin migrar) con los roles ya aplicados: para migrar como dueño."""
    yield from _new_role_db(pg_template, migrated=False)


@pytest.fixture
def superuser_engine(engine: Engine) -> Engine:
    """La base de la prueba, con el superusuario de pruebas (alias legible de `engine`)."""
    return engine


@pytest.fixture
def role_engines(role_db: RoleDb) -> Iterator[tuple[Engine, Engine]]:
    owner = plain_engine(role_db.owner_url)
    app = plain_engine(role_db.app_url)
    yield owner, app
    owner.dispose()
    app.dispose()
