"""Comprobaciones previas al arranque de producción.

    python -m app.ops.preflight

Imprime una línea por comprobación (OK o FALLA) y sale con 0 solo si todas pasan. Nunca imprime
contraseñas, URL de conexión completas ni el contenido de las claves. `app.ops.serve` la corre
antes de levantar uvicorn y se niega a arrancar si algo falla.
"""

import ipaddress
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import ArgumentError

from app import clock
from app.config import Settings, settings
from app.ops.certs import CA_KEY_FILE

BACKEND_DIR = Path(__file__).resolve().parents[2]
CERT_MIN_DAYS = 30


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    message: str


def _ok(name: str, message: str) -> Check:
    return Check(name, True, message)


def _fail(name: str, message: str) -> Check:
    return Check(name, False, message)


# --- Entorno y dirección de escucha --------------------------------------------------------------


def check_environment(cfg: Settings) -> Check:
    name = "Entorno"
    if cfg.is_production:
        return _ok(name, "APP_ENV=production.")
    return _fail(name, f"APP_ENV debe ser production (es «{cfg.app_env}»).")


def check_bind_host(cfg: Settings) -> Check:
    name = "Dirección de escucha"
    try:
        address = ipaddress.ip_address(cfg.bind_host)
    except ValueError:
        return _fail(name, f"BIND_HOST «{cfg.bind_host}» no es una dirección IP concreta.")
    if address.is_unspecified:
        return _fail(
            name,
            "BIND_HOST no puede ser 0.0.0.0 ni «::»; usa la IP de la interfaz de la VPN.",
        )
    if not (address.is_private or address.is_loopback):
        return _fail(
            name,
            f"BIND_HOST {address} no es una IP privada ni de loopback: el servidor solo se "
            "expone dentro de la VPN (p. ej. 10.8.0.1).",
        )
    return _ok(name, f"Escucha solo en {address}:{cfg.port}.")


# --- Certificado ---------------------------------------------------------------------------------


def _read_certificate(path: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate(path.read_bytes())


def check_certificate(cfg: Settings) -> list[Check]:
    """Certificado y clave: existen, se leen, hacen pareja y el certificado no vence pronto."""
    cert_path, key_path = Path(cfg.tls_cert_file), Path(cfg.tls_key_file)
    name = "Certificado TLS"
    for label, path in (("El certificado", cert_path), ("La clave", key_path)):
        if not path.is_file():
            return [_fail(name, f"{label} no existe: {path}. Se crea con python -m app.ops.certs.")]
    try:
        certificate = _read_certificate(cert_path)
    except (OSError, ValueError) as error:
        return [_fail(name, f"No se pudo leer el certificado ({type(error).__name__}).")]
    try:
        private_key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as error:
        return [_fail(name, f"No se pudo leer la clave privada ({type(error).__name__}).")]

    def public_der(key: object) -> bytes:
        return key.public_bytes(  # type: ignore[attr-defined, no-any-return]
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )

    if public_der(certificate.public_key()) != public_der(private_key.public_key()):
        return [_fail(name, "La clave privada no corresponde al certificado.")]

    remaining = certificate.not_valid_after_utc - clock.now()
    if remaining < timedelta(0):
        return [_fail(name, "El certificado está vencido. Emite uno nuevo.")]
    if remaining < timedelta(days=CERT_MIN_DAYS):
        return [
            _fail(
                name,
                f"El certificado vence en {remaining.days} días (mínimo {CERT_MIN_DAYS}). "
                "Emite uno nuevo.",
            )
        ]
    return [_ok(name, f"Certificado y clave válidos; vence en {remaining.days} días.")]


def check_ca_key_not_on_server(cfg: Settings) -> Check:
    """La clave de la autoridad no debe estar junto al certificado del servidor: con ella se
    emitirían certificados que los PC del equipo aceptan. El servicio no la necesita.
    """
    name = "Clave de la autoridad"
    key = Path(cfg.tls_cert_file).parent / CA_KEY_FILE
    if key.exists():
        return _fail(
            name,
            f"Existe {key}: saca la clave de la autoridad del servidor (a un disco externo o a "
            "otro equipo). Solo sirve para emitir certificados; el servicio no la usa.",
        )
    return _ok(name, "La clave de la autoridad no está en el servidor.")


# --- Interfaz compilada --------------------------------------------------------------------------


def check_web_dir(cfg: Settings) -> Check:
    name = "Interfaz compilada"
    index = Path(cfg.web_dir) / "index.html"
    if index.is_file():
        return _ok(name, f"Existe {index}.")
    return _fail(name, f"Falta {index}. Compílala con npm run build en frontend/.")


# --- Base de datos -------------------------------------------------------------------------------


def alembic_head() -> str | None:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(config).get_current_head()


def check_database(cfg: Settings) -> list[Check]:
    """Es PostgreSQL, conecta, el rol no es superusuario ni dueño de las tablas y el esquema está
    en la última migración. Los errores muestran solo la clase de la excepción: el texto de un
    error de conexión puede traer datos de la URL.
    """
    name = "Base de datos"
    try:
        url = make_url(cfg.database_url)
    except ArgumentError:
        return [_fail(name, "DATABASE_URL no es una URL válida.")]
    if url.get_backend_name() != "postgresql":
        return [
            _fail(
                name,
                f"DATABASE_URL debe ser PostgreSQL (es {url.get_backend_name()}): "
                "SQLite solo sirve en desarrollo.",
            )
        ]
    target = f"{url.host or 'local'}:{url.port or 5432}/{url.database}"
    engine = create_engine(url, connect_args={"connect_timeout": 5}, pool_pre_ping=False)
    try:
        with engine.connect() as connection:
            return [
                _ok(name, f"Conecta a {target} como {url.username}."),
                *_role_checks(connection, url.username or ""),
                _audit_privileges_check(connection, url.username or ""),
                _migration_check(connection),
            ]
    except Exception as error:  # noqa: BLE001 - cualquier fallo de conexión es una falla
        return [_fail(name, f"No se pudo conectar a {target} ({type(error).__name__}).")]
    finally:
        engine.dispose()


def _role_checks(connection: Connection, username: str) -> list[Check]:
    attributes = connection.execute(
        text(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls "
            "FROM pg_roles WHERE rolname = current_user"
        )
    ).one()
    owned = connection.scalar(
        text(
            "SELECT count(*) FROM pg_tables "
            "WHERE schemaname = current_schema() AND tableowner = current_user"
        )
    )
    # Roles de los que el conectado es miembro y que son (o suelen ser) el dueño: con ellos haría
    # `SET ROLE` y migraría o desactivaría los disparadores.
    owner_roles = [
        row[0]
        for row in connection.execute(
            text(
                "SELECT r.rolname FROM pg_roles r "
                "WHERE r.rolname <> current_user AND pg_has_role(current_user, r.oid, 'MEMBER') "
                "AND (r.rolname = :owner OR r.rolname IN "
                "(SELECT tableowner FROM pg_tables WHERE schemaname = current_schema())) "
                "ORDER BY r.rolname"
            ),
            {"owner": OWNER_ROLE},
        )
    ]
    name = "Rol de la base"
    if attributes.rolsuper:
        return [_fail(name, f"El rol {username} es superusuario: usa el rol flowner_app.")]
    if owned:
        return [
            _fail(
                name,
                f"El rol {username} es dueño de {owned} tablas: la app debe usar un rol sin "
                "propiedad (flowner_app); el dueño solo migra.",
            )
        ]
    if owner_roles:
        return [
            _fail(
                name,
                f"El rol {username} es miembro de {', '.join(owner_roles)} (el dueño del "
                "esquema): podría actuar como dueño. La app usa un rol aparte (flowner_app).",
            )
        ]
    extra = [
        label
        for label, held in (
            ("CREATEROLE", attributes.rolcreaterole),
            ("CREATEDB", attributes.rolcreatedb),
            ("BYPASSRLS", attributes.rolbypassrls),
        )
        if held
    ]
    if extra:
        return [
            _fail(
                name,
                f"El rol {username} tiene {', '.join(extra)}: la app no debe poder crear roles "
                "ni bases ni saltarse la seguridad por filas. Usa flowner_app (roles.sql).",
            )
        ]
    return [
        _ok(
            name,
            f"El rol {username} no es superusuario, dueño ni miembro del dueño, y no puede crear "
            "roles ni bases.",
        )
    ]


AUDIT_FORBIDDEN_PRIVILEGES = ("UPDATE", "DELETE", "TRUNCATE", "TRIGGER")
OWNER_ROLE = "flowner_owner"


def _audit_privileges_check(connection: Connection, username: str) -> Check:
    """El registro de auditoría solo se inserta: el rol de la app no puede editarlo, borrarlo,
    vaciarlo ni tocar sus disparadores (aunque la base los tenga, no debe poder desactivarlos).
    """
    name = "Permisos de audit_log"
    if connection.scalar(text("SELECT to_regclass('audit_log')")) is None:
        return _fail(name, "No existe la tabla audit_log: faltan las migraciones.")
    held = [
        privilege
        for privilege in AUDIT_FORBIDDEN_PRIVILEGES
        if connection.scalar(
            text("SELECT has_table_privilege(current_user, 'audit_log', :privilege)"),
            {"privilege": privilege},
        )
    ]
    # Un permiso de UPDATE solo sobre columnas (GRANT UPDATE (col)) no lo ve `has_table_privilege`.
    if "UPDATE" not in held and connection.scalar(
        text("SELECT has_any_column_privilege(current_user, 'audit_log', 'UPDATE')")
    ):
        held.append("UPDATE (por columnas)")
    if held:
        return _fail(
            name,
            f"El rol {username} tiene {', '.join(held)} sobre audit_log: la auditoría solo "
            "se inserta. Corre backend/sql/roles.sql para revocarlos.",
        )
    return _ok(name, f"El rol {username} solo puede leer e insertar en audit_log.")


def _migration_check(connection: Connection) -> Check:
    name = "Migraciones"
    current = MigrationContext.configure(connection).get_current_revision()
    head = alembic_head()
    if current != head:
        return _fail(
            name,
            f"La base está en la revisión {current or 'ninguna'} y la última es {head}. "
            "Corre alembic upgrade head con el rol dueño.",
        )
    return _ok(name, f"La base está en la última revisión ({head}).")


# --- Conjunto ------------------------------------------------------------------------------------


def run_preflight(cfg: Settings | None = None) -> list[Check]:
    """Todas las comprobaciones, en orden. Cada una es independiente: se informan todas."""
    cfg = cfg or settings
    steps: list[Callable[[Settings], Check | list[Check]]] = [
        check_environment,
        check_database,
        check_bind_host,
        check_certificate,
        check_ca_key_not_on_server,
        check_web_dir,
    ]
    results: list[Check] = []
    for step in steps:
        outcome = step(cfg)
        results.extend(outcome if isinstance(outcome, list) else [outcome])
    return results


def report(checks: Sequence[Check], stream: object = None) -> None:
    out = stream or sys.stdout
    for check in checks:
        print(f"{'OK   ' if check.ok else 'FALLA'} {check.name}: {check.message}", file=out)  # type: ignore[call-overload]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    checks = run_preflight()
    report(checks)
    failed = [c for c in checks if not c.ok]
    if failed:
        print(f"\nNo se puede arrancar: {len(failed)} comprobación(es) fallaron.", file=sys.stderr)
        return 1
    print("\nTodo listo para arrancar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
