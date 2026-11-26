"""Comandos de administración. Crear el primer líder:

    python -m app.cli create-admin --name "Camilo" --email correo@empresa.co

Se corre desde la carpeta `backend`, con el entorno virtual de `backend\\.venv`.

La contraseña se pide por la terminal sin mostrarla; no se pasa por argumentos ni queda en el
historial del sistema.
"""

import argparse
import getpass
import sys
from datetime import date, datetime, time, timedelta

from pydantic import ValidationError
from sqlalchemy import func, select

from app import clock
from app.config import settings
from app.db import SessionLocal
from app.errors import ServiceError, validation_errors
from app.models import Task, User
from app.schemas.user import UserCreate
from app.services import accounts, tasks, workdays

# Contraseña de los usuarios de demostración. Solo sirve para `seed-demo`, que se niega a correr
# en producción y en una base que ya tiene usuarios.
DEMO_PASSWORD = "demo-flowner-2026"  # noqa: S105  # nosec B105
DEMO_USERS = [
    ("Líder Demo", "lider@demo.co", True),
    ("Ana Desarrolladora", "ana@demo.co", False),
    ("Bruno Desarrollador", "bruno@demo.co", False),
    ("Carla Desarrolladora", "carla@demo.co", False),
]
DEMO_CLIENTS = ["Cliente Alfa", "Cliente Beta", "Cliente Gamma"]


def create_admin(name: str, email: str, password: str) -> None:
    """Crea un usuario con los dos roles (administrador y desarrollador), como el líder."""
    # Se validan los datos con el mismo esquema que usa la API: correo con formato válido,
    # nombre de hasta 120 caracteres y la política de contraseñas.
    try:
        data = UserCreate(
            name=name, email=email, password=password, is_admin=True, is_developer=True
        )
    except ValidationError as error:
        errors = validation_errors(
            [{k: v for k, v in e.items() if k != "input"} for e in error.errors()]
        )
        raise ServiceError(422, errors[0]["message"]) from error

    with SessionLocal() as db:
        accounts.create_user(
            db,
            None,
            name=data.name,
            email=data.email,
            password=data.password,
            is_admin=True,
            is_developer=True,
            ip=None,
            via="cli",
        )


def create_user(
    name: str, email: str, password: str, *, is_admin: bool, is_developer: bool
) -> None:
    """Crea un usuario con los roles indicados. Los datos pasan por el mismo esquema de la API."""
    try:
        data = UserCreate(
            name=name,
            email=email,
            password=password,
            is_admin=is_admin,
            is_developer=is_developer,
        )
    except ValidationError as error:
        errors = validation_errors(
            [{k: v for k, v in e.items() if k != "input"} for e in error.errors()]
        )
        raise ServiceError(422, errors[0]["message"]) from error

    with SessionLocal() as db:
        accounts.create_user(
            db,
            None,
            name=data.name,
            email=data.email,
            password=data.password,
            is_admin=data.is_admin,
            is_developer=data.is_developer,
            ip=None,
            via="cli",
        )


def _find_user(db, email: str) -> User:
    user = db.scalar(select(User).where(User.email == accounts.normalize_email(email)))
    if user is None:
        raise ServiceError(404, "No existe un usuario con ese correo.")
    return user


def reset_password(email: str, password: str) -> None:
    """Fija una contraseña nueva (cierra las sesiones abiertas de esa persona)."""
    with SessionLocal() as db:
        user = _find_user(db, email)
        accounts.update_user(db, None, user.id, {"password": password}, None)  # type: ignore[arg-type]


def set_active(email: str, active: bool) -> None:
    """Activa o desactiva un usuario (desactivarlo cierra sus sesiones; nunca se borra)."""
    with SessionLocal() as db:
        user = _find_user(db, email)
        accounts.update_user(db, None, user.id, {"is_active": active}, None)  # type: ignore[arg-type]


def _ask_new_password() -> str | None:
    password = getpass.getpass("Contraseña (mínimo 12 caracteres): ")
    if password != getpass.getpass("Repite la contraseña: "):
        print("Las contraseñas no coinciden.", file=sys.stderr)
        return None
    return password


def _business_days_ago(count: int, today):
    """Día hábil en que ingresó a pruebas una tarea que hoy lleva `count` días hábiles en ellas.

    Se parte de hoy (o del día hábil anterior más cercano si hoy no es hábil) y se retrocede
    `count` días hábiles: así el ingreso cae siempre en un día hábil y los días hábiles
    posteriores a él hasta hoy son exactamente `count`.
    """
    day = today
    while not workdays.is_business_day(day):
        day -= timedelta(days=1)
    for _ in range(count):
        day -= timedelta(days=1)
        while not workdays.is_business_day(day):
            day -= timedelta(days=1)
    return day


# Historial cerrado de demostración: (responsable, título, cliente, tipo, categoría, días del Fix,
# semanas atrás en que empezó, desenlace, días hábiles en pruebas). El desenlace es «pass»
# (aprobada a la primera), «fail» (falla una vez, vuelve como Fix de corrección y luego aprueba)
# o «cancel» (cancelada por el líder). Tareas cortas y recientes: todo queda en el pasado.
_HISTORY = [
    ("ana", "Bot de altas de proveedores", 0, "bot", 1, None, 9, "pass", 1),
    ("bruno", "Bot de extractos bancarios", 1, "bot", 2, None, 9, "pass", 2),
    ("carla", "Bot de órdenes de compra", 2, "bot", 1, None, 8, "pass", 1),
    ("lider", "Fix de reporte mensual", 0, "fix", None, 2, 8, "pass", 1),
    ("ana", "Bot de cartera", 1, "bot", 2, None, 7, "fail", 1),
    ("bruno", "Bot de conciliación de pagos", 2, "bot", 1, None, 6, "pass", 2),
    ("carla", "Bot de facturas electrónicas", 0, "bot", 3, None, 6, "pass", 1),
    ("lider", "Bot de seguimiento de tickets", 1, "bot", 1, None, 5, "cancel", 0),
    ("ana", "Bot de recaudos", 2, "bot", 2, None, 5, "pass", 2),
    ("bruno", "Fix de homologación", 0, "fix", None, 3, 4, "pass", 1),
    ("carla", "Bot de novedades de nómina", 1, "bot", 1, None, 4, "fail", 1),
    ("ana", "Bot de arqueos", 0, "bot", 1, None, 3, "pass", 1),
    ("bruno", "Bot de pagos masivos", 2, "bot", 2, None, 3, "cancel", 0),
    ("carla", "Bot de activos fijos", 2, "bot", 1, None, 2, "pass", 1),
    ("lider", "Bot de reclamaciones", 1, "bot", 1, None, 2, "pass", 1),
    ("bruno", "Migración de histórico contable", 1, "migration", 2, None, 6, "pass", 1),
]


def _business_days_after(day: date, count: int) -> date:
    """Día hábil que queda `count` días hábiles después de `day`."""
    for _ in range(count):
        day = workdays.next_business_day(day + timedelta(days=1))
    return day


def _seed_closed_history(db, leader: User, people: dict[str, User], client_ids: list[int]) -> None:
    """Agrega unas 16 tareas Cerradas de las últimas ~10 semanas, para que el dashboard tenga vida.

    Todo pasa por los servicios de la API con fechas explícitas (nunca futuras): las pruebas
    aprobadas, una fallida con su Fix de corrección y las cancelaciones del líder. Solo aquí se
    ajusta `created_at` al día de inicio de cada tarea, para que la serie de «creadas» tenga forma.
    Va antes que las tareas de hoy: cada una se cierra apenas se crea, así nunca estorba al límite
    de 3 tareas activas.
    """
    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    by_key = {email.split("@")[0]: person for email, person in people.items()}
    for key, title, client_index, kind, category, fix_days, weeks_ago, outcome, wait in _HISTORY:
        assignee = by_key[key]
        view = tasks.create_task(
            db,
            leader,
            {
                "title": title,
                "description": "",
                "client_id": client_ids[client_index],
                "assignee_id": assignee.id,
                "type": kind,
                "category": category,
                "fix_days": fix_days,
                "priority": "medium",
                "start_date": monday - timedelta(weeks=weeks_ago),
            },
            None,
        )
        task_id, start, end = view["id"], view["start_date"], view["end_date"]
        created = db.get(Task, task_id)
        if created is not None:
            created.created_at = datetime.combine(start, time(9, 0), tzinfo=clock.BUSINESS_TZ)
            db.commit()

        if outcome == "cancel":
            when = min(start + timedelta(days=3), today)
            tasks.set_status(
                db,
                leader,
                task_id,
                {
                    "to": "closed",
                    "reason": "Cancelada por el cliente antes de entregarse",
                    "date": when,
                    "outcome": "cancelled",
                },
                None,
            )
            continue

        entered = min(end, today)
        tasks.send_to_testing(db, assignee, task_id, entered, None)
        resolved = min(_business_days_after(entered, wait), today)
        if outcome == "fail":
            fixed = tasks.register_test_result(
                db,
                assignee,
                task_id,
                {"result": "failed", "date": resolved, "correction_days": 2},
                None,
            )
            entered = min(fixed["end_date"], today)
            tasks.send_to_testing(db, assignee, task_id, entered, None)
            resolved = min(_business_days_after(entered, 1), today)
        tasks.register_test_result(
            db, assignee, task_id, {"result": "passed", "date": resolved}, None
        )


def seed_demo() -> list[str]:
    """Llena una base NUEVA con un líder, tres desarrolladores, clientes y tareas de ejemplo.

    Las tareas se programan alrededor de la fecha de hoy (Bogotá) y pasan por la misma lógica de la
    API, así que el cálculo de fechas y el límite de 3 son los reales. Devuelve los correos creados.
    """
    if settings.is_production:
        raise ServiceError(409, "Los datos de demostración no se cargan en producción.")

    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(User)):
            raise ServiceError(
                409, "La base ya tiene usuarios. Los datos de demostración van en una base nueva."
            )

        people = {}
        for name, email, is_admin in DEMO_USERS:
            people[email] = accounts.create_user(
                db,
                None,
                name=name,
                email=email,
                password=DEMO_PASSWORD,
                is_admin=is_admin,
                is_developer=True,
                ip=None,
                via="seed-demo",
            )
        leader = people["lider@demo.co"]
        client_ids = {
            name: accounts.create_client(db, leader.id, name, None).id for name in DEMO_CLIENTS
        }

        alfa, beta, gamma = (client_ids[name] for name in DEMO_CLIENTS)

        # Historial cerrado de las últimas semanas (no se lista en el Gantt ni en `GET /tasks`).
        _seed_closed_history(
            db,
            leader,
            people,
            [client_ids[name] for name in DEMO_CLIENTS],
        )

        # Tres Bots en pruebas, de tres responsables y distinta antigüedad (4, 2 y 0 días hábiles).
        # Se crean primero y pasan a pruebas enseguida: en pruebas no cuentan para el límite de 3,
        # así que no estorban a las demás tareas.
        for email, title, client_id, waiting in (
            ("ana@demo.co", "Bot G", alfa, 4),
            ("bruno@demo.co", "Bot H", beta, 2),
            ("carla@demo.co", "Bot I", gamma, 0),
        ):
            entered = _business_days_ago(waiting, clock.today())
            created_id = tasks.create_task(
                db,
                leader,
                {
                    "title": title,
                    "description": "",
                    "client_id": client_id,
                    "assignee_id": people[email].id,
                    "type": "bot",
                    "category": 1,
                    "fix_days": None,
                    "priority": "medium",
                    "start_date": entered - timedelta(days=7),
                },
                None,
            )["id"]
            tasks.send_to_testing(db, people[email], created_id, entered, None)

        monday = clock.today() - timedelta(days=clock.today().weekday())
        day = timedelta(days=1)
        week = timedelta(days=7)
        last_monday = monday - week
        # (responsable, título, cliente, tipo, categoría, días del Fix, inicio)
        demo_tasks = [
            ("ana@demo.co", "Bot de facturación", alfa, "bot", 2, None, monday),
            ("ana@demo.co", "Bot de conciliación", beta, "bot", 3, None, monday + day),
            ("ana@demo.co", "Fix cierre contable", alfa, "fix", None, 4, monday + 2 * day),
            ("bruno@demo.co", "Bot de inventario", gamma, "bot", 1, None, monday),
            ("bruno@demo.co", "Bot de reportes", beta, "bot", 4, None, last_monday),
            ("carla@demo.co", "Bot de nómina", gamma, "bot", 3, None, last_monday),
            ("carla@demo.co", "Bot de pedidos", alfa, "bot", 3, None, monday + week),
            # Atrasada: empezó la semana pasada, su fin ya pasó y sigue En desarrollo. El Gantt
            # empieza esa semana, así que se ve su trabajo y luego el tramo atrasado.
            ("carla@demo.co", "Bot de cobranzas", gamma, "bot", 1, None, last_monday),
            ("lider@demo.co", "Fix de permisos", beta, "fix", None, 2, monday + 3 * day),
            ("lider@demo.co", "Migración de plataforma", alfa, "migration", 2, None, monday + day),
        ]
        created = {}
        for email, title, client_id, kind, category, fix_days, start in demo_tasks:
            created[title] = tasks.create_task(
                db,
                leader,
                {
                    "title": title,
                    "description": "",
                    "client_id": client_id,
                    "assignee_id": people[email].id,
                    "type": kind,
                    "category": category,
                    "fix_days": fix_days,
                    "priority": "medium",
                    "start_date": start,
                },
                None,
            )["id"]

        # Pausas de ejemplo con fechas explícitas, por el mismo servicio que usa la API: Carla
        # pausó el jueves de la semana pasada y retomó el lunes; Bruno pausó el miércoles y sigue
        # pausado.
        tasks.pause_task(db, leader, created["Bot de nómina"], last_monday + 3 * day, None)
        tasks.resume_task(db, leader, created["Bot de nómina"], monday, None)
        tasks.pause_task(db, leader, created["Bot de reportes"], last_monday + 2 * day, None)
        return [email for _, email, _ in DEMO_USERS]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description="Administración de Flowner")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="Crea un administrador (el líder)")
    admin.add_argument("--name", required=True)
    admin.add_argument("--email", required=True)
    commands.add_parser(
        "seed-demo", help="Carga usuarios, clientes y tareas de ejemplo (solo en desarrollo)"
    )
    new_user = commands.add_parser("create-user", help="Crea un usuario (desarrollador o líder)")
    new_user.add_argument("--name", required=True)
    new_user.add_argument("--email", required=True)
    new_user.add_argument("--admin", action="store_true", help="También es administrador (líder)")
    new_user.add_argument(
        "--no-developer", action="store_true", help="No es desarrollador (solo administrador)"
    )
    reset = commands.add_parser("reset-password", help="Fija una contraseña nueva a un usuario")
    reset.add_argument("--email", required=True)
    active = commands.add_parser("set-active", help="Activa o desactiva un usuario")
    active.add_argument("--email", required=True)
    state = active.add_mutually_exclusive_group(required=True)
    state.add_argument("--active", action="store_true")
    state.add_argument("--inactive", action="store_true")
    args = parser.parse_args(argv)

    if args.command in {"create-user", "reset-password", "set-active"}:
        try:
            if args.command == "set-active":
                set_active(args.email, args.active)
                print("Usuario activado." if args.active else "Usuario desactivado.")
                return 0
            password = _ask_new_password()
            if password is None:
                return 1
            if args.command == "create-user":
                create_user(
                    args.name,
                    args.email,
                    password,
                    is_admin=args.admin,
                    is_developer=not args.no_developer,
                )
                print("Usuario creado.")
            else:
                reset_password(args.email, password)
                print("Contraseña actualizada; se cerraron las sesiones abiertas de esa persona.")
        except ServiceError as error:
            print(error.message, file=sys.stderr)
            return 1
        return 0

    if args.command == "seed-demo":
        try:
            emails = seed_demo()
        except ServiceError as error:
            print(error.message, file=sys.stderr)
            return 1
        print("Datos de demostración cargados. Usuarios (todos con la misma contraseña):")
        for email in emails:
            print(f"  {email}")
        print(f"Contraseña: {DEMO_PASSWORD}")
        return 0

    password = getpass.getpass("Contraseña (mínimo 12 caracteres): ")
    if password != getpass.getpass("Repite la contraseña: "):
        print("Las contraseñas no coinciden.", file=sys.stderr)
        return 1
    try:
        create_admin(args.name, args.email, password)
    except ServiceError as error:
        print(error.message, file=sys.stderr)
        return 1
    print("Administrador creado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
