"""Reglas de negocio de las tareas. La API solo valida y delega aquí.

Las fechas no se calculan aquí: se delegan en `scheduling.py` y `workdays.py`.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import clock
from app.errors import ServiceError
from app.models import Client, User
from app.models.task import CATEGORY_TYPES, Pause, Task, TestRun
from app.services import audit, scheduling, workdays
from app.services.dates_es import format_date_es
from app.services.sorting import name_key

ACTIVE_STATUSES = ("scheduled", "in_progress")
CALENDAR_FIELDS = ("start_date", "category", "fix_days", "assignee_id")
OTHER_FIELDS = ("title", "description", "client_id", "priority")

NOT_A_DEVELOPER = "El responsable debe ser un desarrollador activo."
START_BEFORE_LAST_RESULT = (
    "La fecha de inicio no puede ser anterior al resultado de la última prueba."
)
BAD_CLIENT = "El cliente no existe o está inactivo."
CANNOT_ASSIGN = "No tienes permiso para asignar tareas a otra persona."
CANNOT_EDIT = "Solo el responsable o el administrador pueden editar esta tarea."
TASK_CLOSED = "No se puede editar una tarea cerrada."
CALENDAR_LOCKED = "No se puede cambiar el calendario de una tarea en pruebas o cerrada."
PAUSE_BEFORE_START = "La fecha de inicio no puede ser posterior a una pausa registrada."
OUT_OF_RANGE = "La fecha de inicio está fuera del rango permitido."

# Texto de forma de cada tipo, para `category` en un Fix o `fix_days` en un Bot o una Migración.
_TASK_SHAPE_ERROR = "Un Bot o una Migración necesita una categoría de 1 a 4 y no lleva días de Fix."
_FIX_SHAPE_ERROR = "Un Fix necesita sus días hábiles y no lleva categoría."


# --- Lectura de datos y presentación -----------------------------------------------------------


def _pause_view(pause: Pause, today: date) -> dict[str, Any]:
    return {
        "id": pause.id,
        "paused_on": pause.paused_on,
        "resumed_on": pause.resumed_on,
        "business_days": scheduling.paused_business_days(pause.paused_on, pause.resumed_on, today),
    }


def _cycle_summary(cycle: dict[str, Any] | None) -> dict[str, Any] | None:
    """Resumen de la instantánea de una prueba fallida, sin la lista de pausas. Las filas
    heredadas de la migración 0002 (instantánea vacía) no tienen resumen.
    """
    if not cycle or "type" not in cycle:
        return None
    keys = ("type", "category", "fix_days", "start_date", "end_date", "paused_business_days")
    return {key: cycle.get(key) for key in keys}


def _test_view(run: TestRun, today: date) -> dict[str, Any]:
    return {
        "id": run.id,
        "entered_on": run.entered_on,
        "resolved_on": run.resolved_on,
        "result": run.result,
        "correction_days": run.correction_days,
        "previous_cycle": _cycle_summary(run.previous_cycle),
        "business_days": scheduling.testing_business_days(run.entered_on, run.resolved_on or today),
    }


def _view(
    task: Task,
    client: Client,
    assignee: User,
    pauses: Sequence[Pause],
    tests: Sequence[TestRun],
    today: date,
) -> dict[str, Any]:
    """Datos de `TaskOut`. `is_overdue`, `development_days`, las pausas y las pruebas no están en
    la tarea.
    """
    pause_views = [_pause_view(pause, today) for pause in pauses]
    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "type": task.type,
        "category": task.category,
        "fix_days": task.fix_days,
        "development_days": scheduling.development_days(task.type, task.category, task.fix_days),
        "priority": task.priority,
        "status": task.status,
        "start_date": task.start_date,
        "end_date": task.end_date,
        "is_overdue": (
            task.status == "in_progress" and task.end_date is not None and task.end_date < today
        ),
        "created_at": task.created_at,
        "client": client,
        "assignee": assignee,
        "pauses": pause_views,
        "tests": [_test_view(run, today) for run in tests],
        "paused_business_days": sum(view["business_days"] for view in pause_views),
        "closed_on": task.closed_on,
        "closed_outcome": task.closed_outcome,
    }


def _view_of(db: Session, task: Task) -> dict[str, Any]:
    client = db.get(Client, task.client_id)
    assignee = db.get(User, task.assignee_id)
    if client is None or assignee is None:  # no ocurre: las claves foráneas son RESTRICT
        raise RuntimeError(f"La tarea {task.id} perdió su cliente o su responsable.")
    pauses = _pause_rows(db, [task.id])[task.id]
    tests = _test_rows(db, [task.id])[task.id]
    return _view(task, client, assignee, pauses, tests, clock.today())


def _get_task(db: Session, task_id: int) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise ServiceError(404, "Tarea no encontrada.")
    return task


def _test_rows(db: Session, task_ids: Iterable[int]) -> dict[int, list[TestRun]]:
    """Pruebas de varias tareas con UNA consulta, ordenadas por ingreso (luego por id)."""
    result: dict[int, list[TestRun]] = defaultdict(list)
    ids = list(task_ids)
    if ids:
        rows = db.scalars(
            select(TestRun)
            .where(TestRun.task_id.in_(ids))
            .order_by(TestRun.entered_on, TestRun.id)
            .execution_options(populate_existing=True)
        )
        for run in rows:
            result[run.task_id].append(run)
    return result


def _pause_rows(db: Session, task_ids: Iterable[int]) -> dict[int, list[Pause]]:
    """Pausas de varias tareas con UNA consulta, ordenadas por inicio (luego por id)."""
    result: dict[int, list[Pause]] = defaultdict(list)
    ids = list(task_ids)
    if ids:
        rows = db.scalars(
            select(Pause)
            .where(Pause.task_id.in_(ids))
            .order_by(Pause.paused_on, Pause.id)
            .execution_options(populate_existing=True)
        )
        for pause in rows:
            result[pause.task_id].append(pause)
    return result


def _pauses_of(db: Session, task_ids: Iterable[int]) -> dict[int, list[scheduling.Pause]]:
    result: dict[int, list[scheduling.Pause]] = defaultdict(list)
    ids = list(task_ids)
    if not ids:
        return result
    rows = db.execute(
        select(Pause.task_id, Pause.paused_on, Pause.resumed_on)
        .where(Pause.task_id.in_(ids))
        .order_by(Pause.paused_on, Pause.id)
    )
    for task_id, paused_on, resumed_on in rows:
        result[task_id].append((paused_on, resumed_on))
    return result


# --- Responsable, cliente y fechas -------------------------------------------------------------


def _lock_user(db: Session, user_id: int) -> User | None:
    """Bloquea al responsable hasta el commit y devuelve sus datos al día.

    Un UPDATE sin efecto (`id = id`) funciona en los dos motores: PostgreSQL bloquea la fila y
    SQLite toma el bloqueo de escritura de la base. (`FOR UPDATE` no sirve: SQLite lo ignora.)
    Dos peticiones que le asignen tareas a la vez se turnan, y la segunda lee las tareas de la
    primera ya guardadas: así no pueden superar el límite de tareas activas entre las dos.
    Debe llamarse ANTES de leer las tareas del responsable.
    """
    db.execute(
        update(User)
        .where(User.id == user_id)
        .values(id=User.id)
        .execution_options(synchronize_session=False)
    )
    return db.scalar(
        select(User).where(User.id == user_id).execution_options(populate_existing=True)
    )


def _lock_developer(db: Session, user_id: int) -> User:
    """Bloquea al responsable y exige que sea un desarrollador activo."""
    user = _lock_user(db, user_id)
    if user is None or not user.is_active or not user.is_developer:
        raise ServiceError(422, NOT_A_DEVELOPER)
    return user


def _check_client(db: Session, client_id: int) -> Client:
    client = db.get(Client, client_id)
    if client is None or not client.is_active:
        raise ServiceError(422, BAD_CLIENT)
    return client


def _schedule(
    start_date: date,
    task_type: str,
    category: int | None,
    fix_days: int | None,
    pauses: Sequence[scheduling.Pause] = (),
) -> tuple[date, date | None, int]:
    """Inicio ajustado, fin y días de desarrollo. Los errores de rango salen como 422."""
    try:
        days = scheduling.development_days(task_type, category, fix_days)
        start = workdays.next_business_day(start_date)
        end = scheduling.compute_end_date(start, days, pauses)
    except OverflowError as error:
        raise ServiceError(422, OUT_OF_RANGE) from error
    except ValueError as error:
        raise ServiceError(422, str(error)) from error
    return start, end, days


def _effective_occupied_days(
    start: date,
    end: date,
    status: str,
    pauses: Sequence[scheduling.Pause],
    today: date,
    first: date,
    horizon: date,
) -> list[date]:
    """Días de cupo que ocupa una tarea, de `first` en adelante (el resto no se revisa).

    Una tarea En desarrollo que ya pasó su fecha de fin (atrasada) sigue ocupando cupo hasta
    que pase a pruebas: cuenta cada día hábil, sin sus pausas, hasta el último día que se está
    evaluando (el mayor entre hoy y `horizon`). Se parte de `first` y no del inicio para no
    recorrer años de calendario de una tarea muy antigua.

    El estado es el efectivo: una Programada cuyo inicio ya llegó cuenta como En desarrollo aunque
    nadie haya llamado todavía a `GET /tasks` (que es lo que la promueve).
    """
    if status == "scheduled" and start <= today:
        status = "in_progress"
    last = end
    if status == "in_progress" and end < today:
        last = max(today, horizon)
    lower = max(start, first)
    if last < lower:
        return []
    return scheduling.occupied_days(lower, last, pauses)


def _candidate_days(
    db: Session,
    assignee_id: int,
    start: date,
    end: date,
    pauses: Sequence[scheduling.Pause],
    today: date,
    status: str | None = None,
    exclude_task_id: int | None = None,
) -> list[date]:
    """Días de cupo de la tarea candidata que se revisan: de hoy en adelante (los días pasados
    ya se vivieron y no se pueden cambiar).

    Una candidata atrasada seguirá ocupando cupo después de guardarse, así que se revisan los
    días hábiles desde hoy hasta el último fin de las otras tareas activas del responsable.
    Ese horizonte se limita a `MAX_SPAN_DAYS` días desde el primer día, que es lo que admite
    `scheduling`. El primer día evaluado es hoy si es hábil y, si no (fin de semana o festivo), el
    siguiente día hábil: así el límite también se revisa cuando se opera en un día no hábil.
    """
    status = status or _status_for(start, today)
    first_day = workdays.next_business_day(today)
    horizon = first_day
    if status == "in_progress" and end < today:
        stmt = select(func.max(Task.end_date)).where(
            Task.assignee_id == assignee_id, Task.status.in_(ACTIVE_STATUSES)
        )
        if exclude_task_id is not None:
            stmt = stmt.where(Task.id != exclude_task_id)
        last_end = db.scalar(stmt)
        if last_end is not None:
            horizon = min(
                max(first_day, last_end), first_day + timedelta(days=workdays.MAX_SPAN_DAYS)
            )
    return _effective_occupied_days(
        start, end, status, pauses, today, first=first_day, horizon=horizon
    )


def _conflict_day(
    db: Session,
    assignee_id: int,
    candidate_days: Sequence[date],
    today: date,
    exclude_task_id: int | None = None,
) -> date | None:
    """Primer día en que el responsable ya tiene el máximo de tareas activas, o `None`."""
    if not candidate_days:
        return None
    first, horizon = candidate_days[0], max(today, candidate_days[-1])
    stmt = select(Task).where(
        Task.assignee_id == assignee_id,
        Task.status.in_(ACTIVE_STATUSES),
        Task.end_date.is_not(None),
    )
    if exclude_task_id is not None:
        stmt = stmt.where(Task.id != exclude_task_id)
    tasks = list(db.scalars(stmt))
    pauses = _pauses_of(db, [t.id for t in tasks])
    # Cada tarea ajena se recorta a la ventana que se evalúa (`first` a `horizon`) antes de
    # contar sus días: una tarea de décadas no puede pasar el tope de `scheduling`. `horizon` no
    # es anterior a hoy, así que el recorte no cambia si una tarea está atrasada.
    others = [
        _effective_occupied_days(
            t.start_date,
            min(t.end_date, horizon),
            t.status,
            pauses[t.id],
            today,
            first,
            horizon,
        )
        for t in tasks
        if t.end_date is not None
    ]
    return scheduling.first_conflict_day(candidate_days, others)


def _check_limit(
    db: Session,
    assignee: User,
    candidate_days: Sequence[date],
    today: date,
    exclude_task_id: int | None = None,
) -> None:
    day = _conflict_day(db, assignee.id, candidate_days, today, exclude_task_id)
    if day is not None:
        raise ServiceError(
            409,
            f"{assignee.name} ya tiene {scheduling.MAX_ACTIVE_TASKS} tareas activas "
            f"el {format_date_es(day)}.",
            extra={"conflict_day": day.isoformat()},
        )


def _status_for(start: date, today: date) -> str:
    return "scheduled" if start > today else "in_progress"


# --- Crear, previsualizar y listar -------------------------------------------------------------


def create_task(db: Session, actor: User, data: dict[str, Any], ip: str | None) -> dict[str, Any]:
    assignee_id = data.get("assignee_id") or actor.id
    if assignee_id != actor.id and not actor.is_admin:
        raise ServiceError(403, CANNOT_ASSIGN)
    assignee = _lock_developer(db, assignee_id)
    client = _check_client(db, data["client_id"])

    start, end, _ = _schedule(
        data["start_date"], data["type"], data.get("category"), data.get("fix_days")
    )
    today = clock.today()
    if end is not None:
        days = _candidate_days(db, assignee.id, start, end, (), today)
        _check_limit(db, assignee, days, today)

    task = Task(
        title=data["title"],
        description=data.get("description", ""),
        client_id=client.id,
        assignee_id=assignee.id,
        created_by_id=actor.id,
        type=data["type"],
        category=data.get("category"),
        fix_days=data.get("fix_days"),
        priority=data.get("priority", "medium"),
        status=_status_for(start, today),
        start_date=start,
        end_date=end,
    )
    db.add(task)
    db.flush()
    audit.record(
        db,
        "task.created",
        user_id=actor.id,
        entity_type="task",
        entity_id=task.id,
        detail={
            "title": task.title,
            "type": task.type,
            "client_id": task.client_id,
            "assignee_id": task.assignee_id,
            "start_date": start.isoformat(),
            "end_date": end.isoformat() if end else None,
        },
        ip=ip,
    )
    view = _view_of(db, task)  # antes del commit: nada puede fallar después de guardar
    db.commit()
    return view


def preview_end(db: Session, actor: User, data: dict[str, Any]) -> dict[str, Any]:
    """Calcula inicio y fin sin guardar nada ni bloquear al responsable.

    Con `task_id` (se está editando esa tarea) usa sus pausas registradas y la excluye al revisar
    el límite; con una pausa abierta el fin y el conflicto son `None`, igual que al guardar.
    """
    task = None
    pauses: list[scheduling.Pause] = []
    if data.get("task_id") is not None:
        task = _get_task(db, data["task_id"])
        _check_can_edit(actor, task)
    requested = data.get("assignee_id")
    if requested is not None and requested != actor.id and not actor.is_admin:
        raise ServiceError(403, CANNOT_ASSIGN)

    if task is not None:
        # Mismas reglas que el PATCH: cerrada y en pruebas no se pueden planificar, y el tipo de
        # la tarea no cambia.
        if task.status == "closed":
            raise ServiceError(409, TASK_CLOSED)
        if task.type != data["type"]:
            raise ServiceError(422, _FIX_SHAPE_ERROR if task.type == "fix" else _TASK_SHAPE_ERROR)
        if task.status == "testing":
            raise ServiceError(409, CALENDAR_LOCKED)
        pauses = _pauses_of(db, [task.id])[task.id]

    if task is not None and (requested is None or requested == task.assignee_id):
        # El responsable actual no se revalida (como el PATCH): solo al reasignar.
        assignee = db.get(User, task.assignee_id)
    else:
        assignee = db.get(User, requested or actor.id)
        if assignee is None or not assignee.is_active or not assignee.is_developer:
            raise ServiceError(422, NOT_A_DEVELOPER)
    if assignee is None:  # no ocurre: la clave foránea es RESTRICT
        raise ServiceError(422, NOT_A_DEVELOPER)

    has_open_pause = any(resumed_on is None for _, resumed_on in pauses)
    start, end, days = _schedule(
        data["start_date"],
        data["type"],
        data.get("category"),
        data.get("fix_days"),
        () if has_open_pause else pauses,
    )
    if any(paused_on < start for paused_on, _ in pauses):
        raise ServiceError(422, PAUSE_BEFORE_START)
    conflict = None
    if has_open_pause:
        end = None
    elif end is not None:
        today = clock.today()
        exclude = task.id if task else None
        candidates = _candidate_days(
            db, assignee.id, start, end, pauses, today, exclude_task_id=exclude
        )
        conflict = _conflict_day(db, assignee.id, candidates, today, exclude)
    return {
        "start_date": start,
        "end_date": end,
        "development_days": days,
        "conflict_day": conflict,
    }


def promote_due_tasks(db: Session, today: date) -> int:
    """Pasa a En desarrollo las tareas Programadas cuyo inicio ya llegó. Hace commit."""
    result = db.execute(
        update(Task)
        .where(Task.status == "scheduled", Task.start_date <= today)
        .values(status="in_progress")
    )
    db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


def list_tasks(
    db: Session,
    *,
    developer_id: int | None,
    client_id: int | None,
    statuses: Sequence[str] | None,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    today = clock.today()
    promote_due_tasks(db, today)

    stmt = (
        select(Task, Client, User)
        .join(Client, Client.id == Task.client_id)
        .join(User, User.id == Task.assignee_id)
    )
    if developer_id is not None:
        stmt = stmt.where(Task.assignee_id == developer_id)
    if client_id is not None:
        stmt = stmt.where(Task.client_id == client_id)
    if statuses:
        stmt = stmt.where(Task.status.in_(statuses))
    else:
        # Sin filtro de estado no se listan las cerradas: son historial y solo crecen.
        stmt = stmt.where(Task.status != "closed")
    stmt = stmt.order_by(Task.start_date, Task.id).limit(limit).offset(offset)
    rows = db.execute(stmt).all()
    ids = [task.id for task, _, _ in rows]
    pauses = _pause_rows(db, ids)
    tests = _test_rows(db, ids)
    return [
        _view(task, client, assignee, pauses[task.id], tests[task.id], today)
        for task, client, assignee in rows
    ]


CLOSED_RANGE_INVERTED = "La fecha «desde» no puede ser posterior a la fecha «hasta»."


def _escape_like(value: str) -> str:
    """Escapa la barra invertida, `%` y `_` para usar el texto en un LIKE como texto literal."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_closed(
    db: Session,
    *,
    q: str | None,
    client_id: int | None,
    developer_id: int | None,
    task_type: str | None,
    outcome: str | None,
    closed_from: date | None,
    closed_to: date | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    """Página de tareas cerradas (la más reciente primero) con su total filtrado y las facetas.

    Cinco consultas, sin importar cuántas filas haya: tareas con cliente y responsable, pausas,
    pruebas, el total y las facetas. No promueve ni cambia nada.

    La búsqueda `q` no distingue mayúsculas: en SQLite solo las de letras ASCII; en PostgreSQL
    según la colación de la base (la que crea `setup-db.ps1` usa la integrada C.UTF-8, que cubre
    Unicode). Sí distingue acentos.
    """
    if closed_from is not None and closed_to is not None and closed_from > closed_to:
        raise ServiceError(422, CLOSED_RANGE_INVERTED)
    today = clock.today()
    conditions: list[Any] = [Task.status == "closed"]
    if q:
        conditions.append(Task.title.ilike(f"%{_escape_like(q)}%", escape="\\"))
    if client_id is not None:
        conditions.append(Task.client_id == client_id)
    if developer_id is not None:
        conditions.append(Task.assignee_id == developer_id)
    if task_type is not None:
        conditions.append(Task.type == task_type)
    if outcome is not None:
        conditions.append(Task.closed_outcome == outcome)
    if closed_from is not None:
        conditions.append(Task.closed_on >= closed_from)
    if closed_to is not None:
        conditions.append(Task.closed_on <= closed_to)

    rows = db.execute(
        select(Task, Client, User)
        .join(Client, Client.id == Task.client_id)
        .join(User, User.id == Task.assignee_id)
        .where(*conditions)
        .order_by(Task.closed_on.desc(), Task.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    ids = [task.id for task, _, _ in rows]
    pauses = _pause_rows(db, ids)
    tests = _test_rows(db, ids)
    total = db.scalar(select(func.count()).select_from(Task).where(*conditions)) or 0

    # Facetas: clientes y responsables de TODAS las cerradas (sin filtrar), por nombre.
    facet_rows = db.execute(
        select(Client.id, Client.name, User.id, User.name)
        .select_from(Task)
        .join(Client, Client.id == Task.client_id)
        .join(User, User.id == Task.assignee_id)
        .where(Task.status == "closed")
        .distinct()
    ).all()
    clients = {client_key: name for client_key, name, _, _ in facet_rows}
    assignees = {user_key: name for _, _, user_key, name in facet_rows}

    def by_name(found: dict[int, str]) -> list[dict[str, Any]]:
        ordered = sorted(found.items(), key=lambda item: (*name_key(item[1]), item[0]))
        return [{"id": item_id, "name": name} for item_id, name in ordered]

    return {
        "items": [
            _view(task, client, assignee, pauses[task.id], tests[task.id], today)
            for task, client, assignee in rows
        ],
        "total": int(total),
        "limit": limit,
        "offset": offset,
        "facets": {"clients": by_name(clients), "assignees": by_name(assignees)},
    }


# --- Editar ------------------------------------------------------------------------------------


def _check_can_edit(actor: User, task: Task) -> None:
    if not (actor.is_admin or actor.id == task.assignee_id):
        raise ServiceError(403, CANNOT_EDIT)


def _get_locked_task(
    db: Session,
    actor: User,
    task_id: int,
    also_lock: int | None = None,
    authorize: Callable[[User, Task], None] = _check_can_edit,
) -> Task:
    """Lee la tarea, autoriza, bloquea a su responsable y la vuelve a leer ya autorizada.

    Otra petición pudo cambiarla (de estado o de responsable) mientras esperábamos el bloqueo,
    así que se autoriza otra vez y quien llama decide con los datos frescos. `also_lock` es un
    segundo responsable (el nuevo, al reasignar): si hay dos filas se bloquean siempre por id
    ascendente, para que dos reasignaciones cruzadas (A a B y B a A) no se interbloqueen.

    Una tarea Programada cuyo inicio ya llegó pasa a En desarrollo aquí (sin esperar un
    `GET /tasks`), para que quien llama vea el estado real de hoy. `authorize` decide quién puede
    (por omisión, el responsable o el administrador).
    """
    task = _get_task(db, task_id)
    authorize(actor, task)
    locked = {task.assignee_id, *([also_lock] if also_lock else [])}
    for _ in range(3):
        for user_id in sorted(locked):
            _lock_user(db, user_id)
        db.refresh(task)
        if task.assignee_id in locked:
            break
        # La tarea cambió de responsable mientras esperábamos: se sueltan los bloqueos y se
        # vuelven a tomar todos juntos, siempre por id ascendente (retener uno mientras se pide
        # otro de menor id podría interbloquear dos peticiones cruzadas en PostgreSQL).
        db.rollback()
        locked.add(task.assignee_id)
    authorize(actor, task)
    if task.status == "scheduled" and task.start_date <= clock.today():
        task.status = "in_progress"
    return task


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def update_task(
    db: Session, actor: User, task_id: int, changes: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    also_lock = changes.get("assignee_id") if actor.is_admin else None
    task = _get_locked_task(db, actor, task_id, also_lock)
    if task.status == "closed":
        raise ServiceError(409, TASK_CLOSED)

    # Un `null` explícito se ignora; un valor igual al actual tampoco cambia nada.
    given = {k: v for k, v in changes.items() if v is not None}
    if task.type == "fix" and "category" in given:
        raise ServiceError(422, _FIX_SHAPE_ERROR)
    if task.type in CATEGORY_TYPES and "fix_days" in given:
        raise ServiceError(422, _TASK_SHAPE_ERROR)
    given = {k: v for k, v in given.items() if v != getattr(task, k)}

    new_assignee_id = given.get("assignee_id")
    if new_assignee_id is not None and not actor.is_admin:
        raise ServiceError(403, CANNOT_ASSIGN)
    # En pruebas solo se puede reasignar (el líder, si el responsable ya no está); el resto del
    # calendario queda bloqueado.
    if task.status == "testing" and any(
        field in given for field in CALENDAR_FIELDS if field != "assignee_id"
    ):
        raise ServiceError(409, CALENDAR_LOCKED)

    before = {
        field: getattr(task, field)
        for field in (*OTHER_FIELDS, *CALENDAR_FIELDS, "end_date", "status")
    }

    if "client_id" in given:
        _check_client(db, given["client_id"])
    assignee = _lock_developer(db, new_assignee_id) if new_assignee_id is not None else None
    if assignee is not None and task.status == "paused":
        _check_paused_cap(db, assignee)  # la tarea aún figura con su responsable anterior

    for field in OTHER_FIELDS:
        if field in given:
            setattr(task, field, given[field])

    if task.status == "testing":
        # No ocupa cupo: no se recalcula nada ni se revisa el límite.
        if assignee is not None:
            task.assignee_id = assignee.id
    elif any(field in given for field in CALENDAR_FIELDS):
        if assignee is None and task.status != "paused":
            assignee = db.get(User, task.assignee_id)  # ya bloqueado arriba
        _apply_calendar_changes(db, task, given, assignee)

    after = {field: getattr(task, field) for field in before}
    changed = {k: [_iso(before[k]), _iso(after[k])] for k in before if before[k] != after[k]}
    if not changed:
        # Sin cambios del usuario no hay auditoría, pero se guarda la promoción de Programada a
        # En desarrollo (un hecho del calendario) y se libera el bloqueo del responsable.
        view = _view_of(db, task)
        db.commit()
        return view

    audit.record(
        db,
        "task.updated",
        user_id=actor.id,
        entity_type="task",
        entity_id=task.id,
        # La descripción puede ser larga y reservada: la auditoría solo anota que cambió.
        detail={
            "fields": list(changed),
            "changes": {k: v for k, v in changed.items() if k != "description"},
        },
        ip=ip,
    )
    view = _view_of(db, task)
    db.commit()
    return view


def _apply_calendar_changes(
    db: Session, task: Task, given: dict[str, Any], assignee: User | None
) -> None:
    """Aplica inicio, categoría, días de Fix y responsable. Recalcula el fin y revisa el límite
    salvo que la tarea esté Pausada (su fin queda vacío hasta que se retome). `assignee` es el
    responsable (nuevo o actual) ya bloqueado; en una tarea Pausada solo puede venir el nuevo.
    """
    if "category" in given:
        task.category = given["category"]
    if "fix_days" in given:
        task.fix_days = given["fix_days"]
    if assignee is not None and "assignee_id" in given:
        task.assignee_id = assignee.id

    pauses = _pauses_of(db, [task.id])[task.id]
    try:
        # Valida de nuevo la combinación de tipo, categoría y días.
        scheduling.development_days(task.type, task.category, task.fix_days)
    except ValueError as error:
        raise ServiceError(422, str(error)) from error

    start = task.start_date
    if "start_date" in given:
        try:
            start = workdays.next_business_day(given["start_date"])
        except OverflowError as error:
            raise ServiceError(422, OUT_OF_RANGE) from error
        if any(paused_on < start for paused_on, _ in pauses):
            raise ServiceError(422, PAUSE_BEFORE_START)
        last_result = db.scalar(
            select(func.max(TestRun.resolved_on)).where(TestRun.task_id == task.id)
        )
        if last_result is not None and start < last_result:
            raise ServiceError(422, START_BEFORE_LAST_RESULT)
        task.start_date = start

    if task.status == "paused":
        task.end_date = None
        return

    _, end, _ = _schedule(start, task.type, task.category, task.fix_days, pauses)
    task.end_date = end
    task.status = _status_for(start, clock.today())
    if end is not None and assignee is not None:
        today = clock.today()
        days = _candidate_days(
            db, assignee.id, start, end, pauses, today, task.status, exclude_task_id=task.id
        )
        _check_limit(db, assignee, days, today, exclude_task_id=task.id)


# --- Pausar y retomar --------------------------------------------------------------------------

NOT_IN_PROGRESS = "Solo se puede pausar una tarea En desarrollo."
ALREADY_PAUSED = "La tarea ya está pausada."
NOT_PAUSED = "La tarea no está pausada."
PAUSE_IN_FUTURE = "La fecha de pausa no puede ser futura."
PAUSE_BEFORE_TASK_START = "La fecha de pausa no puede ser anterior al inicio de la tarea."
PAUSE_BEFORE_LAST_RESUME = "La fecha de pausa debe ser posterior a la última retoma."
RESUME_IN_FUTURE = "La fecha de retoma no puede ser futura."
MAX_PAUSES = 100  # por tarea: una respuesta con miles de pausas pesaría cientos de KB
TOO_MANY_PAUSES = f"La tarea ya tiene el máximo de {MAX_PAUSES} pausas."
MAX_PAUSED_TASKS = 30  # por desarrollador: acota el trabajo parado que se acumula sin revisar


def _check_paused_cap(db: Session, assignee: User) -> None:
    """409 si el desarrollador (ya bloqueado) tiene el máximo de tareas Pausadas."""
    count = db.scalar(
        select(func.count())
        .select_from(Task)
        .where(Task.assignee_id == assignee.id, Task.status == "paused")
    )
    if (count or 0) >= MAX_PAUSED_TASKS:
        raise ServiceError(409, f"{assignee.name} ya tiene {MAX_PAUSED_TASKS} tareas pausadas.")


RESUME_TOO_EARLY = "La retoma debe ser al menos un día después de la pausa."


def pause_task(
    db: Session, actor: User, task_id: int, on: date | None, ip: str | None
) -> dict[str, Any]:
    """Pausa una tarea En desarrollo en `on` (hoy por defecto; puede ser pasada, nunca futura).

    Un día de pausa no consume días de desarrollo; el fin queda vacío hasta la retoma.
    """
    task = _get_locked_task(db, actor, task_id)
    if task.status != "in_progress":
        raise ServiceError(409, NOT_IN_PROGRESS)

    today = clock.today()
    day = on or today
    if day > today:
        raise ServiceError(422, PAUSE_IN_FUTURE)
    if day < task.start_date:
        raise ServiceError(422, PAUSE_BEFORE_TASK_START)
    last_resume = db.scalar(select(func.max(Pause.resumed_on)).where(Pause.task_id == task.id))
    if last_resume is not None and day <= last_resume:
        raise ServiceError(422, PAUSE_BEFORE_LAST_RESUME)

    count = db.scalar(select(func.count()).select_from(Pause).where(Pause.task_id == task.id))
    if (count or 0) >= MAX_PAUSES:
        raise ServiceError(409, TOO_MANY_PAUSES)
    owner = db.get(User, task.assignee_id)  # ya bloqueado en `_get_locked_task`
    if owner is not None:
        _check_paused_cap(db, owner)

    previous_end = task.end_date
    db.add(Pause(task_id=task.id, paused_on=day, resumed_on=None))
    task.status = "paused"
    task.end_date = None
    try:
        db.flush()  # la base solo admite una pausa abierta por tarea
    except IntegrityError as error:
        db.rollback()
        raise ServiceError(409, ALREADY_PAUSED) from error
    audit.record(
        db,
        "task.paused",
        user_id=actor.id,
        entity_type="task",
        entity_id=task.id,
        detail={"date": day.isoformat(), "previous_end_date": _iso(previous_end)},
        ip=ip,
    )
    view = _view_of(db, task)
    db.commit()
    return view


def resume_task(
    db: Session, actor: User, task_id: int, on: date | None, ip: str | None
) -> dict[str, Any]:
    """Retoma una tarea Pausada en `on` (hoy por defecto): recalcula el fin y revalida el límite.

    Si el responsable ya no tiene cupo, responde 409 y la tarea sigue Pausada, sin cambios.
    """
    task = _get_locked_task(db, actor, task_id)
    if task.status != "paused":
        raise ServiceError(409, NOT_PAUSED)
    assignee = db.get(User, task.assignee_id)  # ya bloqueado en `_get_locked_task`
    if assignee is None or not assignee.is_active or not assignee.is_developer:
        raise ServiceError(422, NOT_A_DEVELOPER)

    today = clock.today()
    day = on or today
    if day > today:
        raise ServiceError(422, RESUME_IN_FUTURE)
    rows = _pause_rows(db, [task.id])[task.id]
    open_pause = next((p for p in rows if p.resumed_on is None), None)
    if open_pause is None:  # no debería ocurrir: Pausada implica una pausa abierta
        raise ServiceError(409, NOT_PAUSED)
    if day <= open_pause.paused_on:
        raise ServiceError(422, RESUME_TOO_EARLY)

    pauses: list[scheduling.Pause] = [
        (p.paused_on, day if p is open_pause else p.resumed_on) for p in rows
    ]
    start, end, _ = _schedule(task.start_date, task.type, task.category, task.fix_days, pauses)
    if end is not None:
        days = _candidate_days(
            db, assignee.id, start, end, pauses, today, "in_progress", exclude_task_id=task.id
        )
        _check_limit(db, assignee, days, today, exclude_task_id=task.id)

    open_pause.resumed_on = day
    task.end_date = end
    task.status = "in_progress"
    total = sum(scheduling.paused_business_days(p.paused_on, p.resumed_on, today) for p in rows)
    audit.record(
        db,
        "task.resumed",
        user_id=actor.id,
        entity_type="task",
        entity_id=task.id,
        detail={"date": day.isoformat(), "end_date": _iso(end), "paused_business_days": total},
        ip=ip,
    )
    view = _view_of(db, task)
    db.commit()
    return view


# --- Pruebas -----------------------------------------------------------------------------------

ONLY_ASSIGNEE_SENDS = "Solo el responsable puede pasar la tarea a pruebas."
ONLY_ASSIGNEE_REGISTERS = "Solo el responsable puede registrar el resultado de la prueba."
NOT_IN_PROGRESS_FOR_TESTING = "Solo se puede pasar a pruebas una tarea En desarrollo."
ALREADY_IN_TESTING = "La tarea ya está en pruebas."
NOT_IN_TESTING = "La tarea no está en pruebas."
TESTING_IN_FUTURE = "La fecha de ingreso a pruebas no puede ser futura."
TESTING_BEFORE_START = "La fecha de ingreso a pruebas no puede ser anterior al inicio de la tarea."
TESTING_BEFORE_RESUME = "La fecha de ingreso a pruebas no puede ser anterior a la última retoma."
TESTING_BEFORE_PREVIOUS_RESULT = (
    "La fecha de ingreso a pruebas no puede ser anterior al resultado de la prueba anterior."
)
MAX_TESTS = 50  # por tarea: el historial viaja en cada respuesta de la tarea
TOO_MANY_TESTS = f"La tarea ya tiene el máximo de {MAX_TESTS} pruebas."
CORRECTION_REQUIRED = "Los días de corrección son obligatorios cuando la prueba falla."
CORRECTION_ONLY_WHEN_FAILED = "Los días de corrección solo se indican cuando la prueba falla."
RESULT_IN_FUTURE = "La fecha del resultado no puede ser futura."
RESULT_BEFORE_ENTRY = "La fecha del resultado no puede ser anterior al ingreso a pruebas."


def _only_assignee(message: str) -> Callable[[User, Task], None]:
    def check(actor: User, task: Task) -> None:
        # Solo el responsable: ni siquiera el líder, salvo que sea el responsable.
        if actor.id != task.assignee_id:
            raise ServiceError(403, message)

    return check


def _enter_testing(db: Session, task: Task, day: date) -> TestRun:
    """Valida la fecha de ingreso (no antes del inicio, de la última retoma ni del resultado
    anterior), el máximo de pruebas y la prueba pendiente única, y abre la prueba. La tarea debe
    estar En desarrollo y `day` no puede ser futura (quien llama lo comprueba).
    """
    if day < task.start_date:
        raise ServiceError(422, TESTING_BEFORE_START)
    last_resume = db.scalar(select(func.max(Pause.resumed_on)).where(Pause.task_id == task.id))
    if last_resume is not None and day < last_resume:
        raise ServiceError(422, TESTING_BEFORE_RESUME)
    last_result = db.scalar(select(func.max(TestRun.resolved_on)).where(TestRun.task_id == task.id))
    if last_result is not None and day < last_result:
        raise ServiceError(422, TESTING_BEFORE_PREVIOUS_RESULT)
    count = db.scalar(select(func.count()).select_from(TestRun).where(TestRun.task_id == task.id))
    if (count or 0) >= MAX_TESTS:
        raise ServiceError(409, TOO_MANY_TESTS)

    run = TestRun(task_id=task.id, entered_on=day)
    db.add(run)
    task.status = "testing"
    try:
        db.flush()  # la base solo admite una prueba pendiente por tarea
    except IntegrityError as error:
        db.rollback()
        raise ServiceError(409, ALREADY_IN_TESTING) from error
    return run


def _resolve_run(run: TestRun, actor: User, result: str, day: date) -> None:
    """Cierra la prueba abierta con su resultado, quién lo registró, cuándo y la fecha efectiva."""
    run.result = result
    run.resolved_on = day
    run.registered_by_id = actor.id
    run.registered_at = clock.now()


def _open_run(db: Session, task: Task) -> TestRun:
    """La prueba abierta de una tarea En pruebas, o 409 si no la hay."""
    run = db.scalar(
        select(TestRun)
        .where(TestRun.task_id == task.id, TestRun.result.is_(None))
        .execution_options(populate_existing=True)
    )
    if task.status != "testing" or run is None:
        raise ServiceError(409, NOT_IN_TESTING)
    return run


def _require_developer(db: Session, task: Task) -> User:
    """El responsable (ya bloqueado) debe poder trabajar la tarea al volver al Gantt."""
    assignee = db.get(User, task.assignee_id)
    if assignee is None or not assignee.is_active or not assignee.is_developer:
        raise ServiceError(422, NOT_A_DEVELOPER)
    return assignee


def _mark_closed(task: Task, day: date, outcome: str) -> None:
    """Cierra la tarea con su fecha y su resultado a la vez: una tarea Cerrada siempre los lleva
    (la base lo exige).
    """
    task.status = "closed"
    task.closed_on = day
    task.closed_outcome = outcome


def send_to_testing(
    db: Session, actor: User, task_id: int, on: date | None, ip: str | None
) -> dict[str, Any]:
    """Pasa una tarea En desarrollo a pruebas en `on` (hoy por defecto; pasada sí, futura no).

    La tarea sale del Gantt y deja de contar para el límite; su fin no cambia.
    """
    task = _get_locked_task(db, actor, task_id, authorize=_only_assignee(ONLY_ASSIGNEE_SENDS))
    if task.status != "in_progress":
        raise ServiceError(409, NOT_IN_PROGRESS_FOR_TESTING)

    today = clock.today()
    day = on or today
    if day > today:
        raise ServiceError(422, TESTING_IN_FUTURE)
    _enter_testing(db, task, day)
    audit.record(
        db,
        "task.sent_to_testing",
        user_id=actor.id,
        entity_type="task",
        entity_id=task.id,
        detail={"date": day.isoformat()},
        ip=ip,
    )
    view = _view_of(db, task)  # antes del commit: nada puede fallar después de guardar
    db.commit()
    return view


def _cycle_snapshot(task: Task, pauses: Sequence[Pause], today: date) -> dict[str, Any]:
    """Instantánea de la vuelta que termina con una prueba fallida (fechas ISO)."""
    return {
        "type": task.type,
        "category": task.category,
        "fix_days": task.fix_days,
        "start_date": _iso(task.start_date),
        "end_date": _iso(task.end_date),
        "paused_business_days": sum(
            scheduling.paused_business_days(p.paused_on, p.resumed_on, today) for p in pauses
        ),
        "pauses": [
            {"paused_on": _iso(p.paused_on), "resumed_on": _iso(p.resumed_on)} for p in pauses
        ],
    }


def _restart_as_fix(
    db: Session, task: Task, day: date, fix_days: int, today: date
) -> tuple[dict[str, Any], date, date | None]:
    """Nueva vuelta de la tarea como Fix de `fix_days` días hábiles, desde el siguiente día hábil a
    `day`: sin categoría ni pausas (quedan en la instantánea que devuelve). La usan la prueba
    fallida y la reapertura de una tarea cerrada. El responsable (ya bloqueado) debe ser un
    desarrollador activo y tener cupo; si no, 422 o 409 y no cambia nada. Devuelve la instantánea
    de la vuelta anterior, el inicio y el fin nuevos.
    """
    assignee = _require_developer(db, task)
    pauses = _pause_rows(db, [task.id])[task.id]
    snapshot = _cycle_snapshot(task, pauses, today)
    start, end, _ = _schedule(day, "fix", None, fix_days)
    new_status = _status_for(start, today)
    if end is not None:
        days = _candidate_days(
            db, assignee.id, start, end, (), today, new_status, exclude_task_id=task.id
        )
        _check_limit(db, assignee, days, today, exclude_task_id=task.id)

    db.execute(delete(Pause).where(Pause.task_id == task.id))
    task.type = "fix"
    task.category = None
    task.fix_days = fix_days
    task.start_date = start
    task.end_date = end
    task.status = new_status
    return snapshot, start, end


def register_test_result(
    db: Session, actor: User, task_id: int, data: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Registra el resultado de la prueba abierta.

    Aprobada: la tarea se cierra. Fallida: vuelve al Gantt como Fix de corrección con los días
    indicados, desde el siguiente día hábil a la fecha del resultado; sus pausas y su categoría
    quedan en `previous_cycle`. Si al volver el responsable no tiene cupo, 409 y no cambia nada.
    """
    task = _get_locked_task(db, actor, task_id, authorize=_only_assignee(ONLY_ASSIGNEE_REGISTERS))
    run = _open_run(db, task)

    result = data["result"]
    correction_days = data.get("correction_days")
    if result == "failed" and correction_days is None:
        raise ServiceError(422, CORRECTION_REQUIRED)
    if result == "passed" and correction_days is not None:
        raise ServiceError(422, CORRECTION_ONLY_WHEN_FAILED)
    today = clock.today()
    day = data.get("date") or today
    if day > today:
        raise ServiceError(422, RESULT_IN_FUTURE)
    if day < run.entered_on:
        raise ServiceError(422, RESULT_BEFORE_ENTRY)

    if result == "passed":
        _resolve_run(run, actor, "passed", day)
        _mark_closed(task, day, "delivered")
        action = "task.test_passed"
        detail: dict[str, Any] = {
            "date": day.isoformat(),
            "business_days": scheduling.testing_business_days(run.entered_on, day),
            "outcome": "delivered",
            "closed_on": day.isoformat(),
        }
    else:
        # La tarea vuelve al Gantt como un Fix con los días de corrección, desde el siguiente día
        # hábil; su responsable debe poder trabajarla (aprobar no lo exige).
        snapshot, start, end = _restart_as_fix(db, task, day, correction_days, today)
        _resolve_run(run, actor, "failed", day)
        run.correction_days = correction_days
        run.previous_cycle = snapshot
        action = "task.test_failed"
        detail = {
            "date": day.isoformat(),
            "correction_days": correction_days,
            "start_date": start.isoformat(),
            "end_date": _iso(end),
            "previous_cycle": snapshot,
        }

    audit.record(
        db,
        action,
        user_id=actor.id,
        entity_type="task",
        entity_id=task.id,
        detail=detail,
        ip=ip,
    )
    db.flush()
    view = _view_of(db, task)  # antes del commit: nada puede fallar después de guardar
    db.commit()
    return view


# --- Cambio manual de estado (solo el líder) ---------------------------------------------------

ONLY_ADMIN_SETS_STATUS = "Solo el líder puede cambiar el estado a mano."
STATUS_DATE_IN_FUTURE = "La fecha no puede ser futura."
DAYS_REQUIRED_TO_REOPEN = "Los días son obligatorios al reabrir una tarea cerrada."
DAYS_ONLY_TO_REOPEN = "Los días solo se indican al reabrir una tarea cerrada."
STATUS_BEFORE_ENTRY = "La fecha no puede ser anterior al ingreso a pruebas."
REOPEN_BEFORE_LAST_RESULT = (
    "La fecha de reapertura no puede ser anterior al último resultado de prueba."
)
REOPEN_BEFORE_START = "La fecha de reapertura no puede ser anterior al inicio de la tarea."
BEFORE_CREATION = "La fecha no puede ser anterior a la creación de la tarea."
CLOSE_BEFORE_START = "La fecha de cierre no puede ser anterior al inicio de la tarea."
CLOSE_BEFORE_CREATION = "La fecha de cierre no puede ser anterior a la creación de la tarea."

STATUS_NAMES = {
    "scheduled": "Programada",
    "in_progress": "En desarrollo",
    "paused": "Pausada",
    "testing": "En pruebas",
    "closed": "Cerrada",
}
# (estado actual, estado nuevo) que existen. Pausar y retomar tienen sus propias rutas.
STATUS_CHANGES = frozenset(
    {
        ("scheduled", "in_progress"),
        ("scheduled", "closed"),
        ("in_progress", "closed"),
        ("paused", "closed"),
        ("in_progress", "testing"),
        ("testing", "in_progress"),
        ("testing", "closed"),
        ("closed", "in_progress"),
    }
)
# Campos de la tarea que un cambio de estado puede tocar, para el registro de auditoría.
_STATUS_AUDIT_FIELDS = ("status", "start_date", "end_date", "type", "category", "fix_days")
# Al reabrir una tarea Cerrada también se borran su fecha y su resultado de cierre: se registran.
_REOPEN_AUDIT_FIELDS = (*_STATUS_AUDIT_FIELDS, "closed_on", "closed_outcome")


def _only_admin(message: str) -> Callable[[User, Task], None]:
    def check(actor: User, task: Task) -> None:
        if not actor.is_admin:
            raise ServiceError(403, message)

    return check


def _created_on(task: Task) -> date:
    """Día calendario (Bogotá) en que se creó la tarea."""
    return task.created_at.astimezone(clock.BUSINESS_TZ).date()


def _start_now(db: Session, task: Task, day: date, today: date) -> dict[str, Any]:
    """Programada a En desarrollo: el inicio pasa a `day` (no antes de la creación de la tarea) y
    se recalcula el fin y el límite. El responsable debe ser un desarrollador activo.
    """
    if day < _created_on(task):
        raise ServiceError(422, BEFORE_CREATION)
    assignee = _require_developer(db, task)  # ya bloqueado en `_get_locked_task`
    start = workdays.next_business_day(day)
    if start > today:
        raise ServiceError(
            422,
            f"Hoy no es día hábil: la tarea empezaría el {format_date_es(start)}. "
            "Usa Editar para cambiar el inicio.",
        )
    _apply_calendar_changes(db, task, {"start_date": day}, assignee)
    return {}


def _close(db: Session, task: Task, day: date, outcome: str) -> dict[str, Any]:
    """Programada, En desarrollo o Pausada a Cerrada. Una pausa abierta se cierra en `day` (si
    habría durado cero días, se borra) y el fin queda como `day` (nunca vacío). Desde Programada
    o En desarrollo la fecha no puede ser anterior al inicio (ni, si la Programada aún no
    empieza, a la creación de la tarea).
    """
    extra: dict[str, Any] = {}
    if task.status == "scheduled" and day < _created_on(task):
        raise ServiceError(422, CLOSE_BEFORE_CREATION)  # su inicio es futuro: no hay otro piso
    if task.status == "in_progress" and day < task.start_date:
        raise ServiceError(422, CLOSE_BEFORE_START)
    if task.status == "paused":
        pause = next((p for p in _pause_rows(db, [task.id])[task.id] if p.resumed_on is None), None)
        if pause is not None:  # Pausada implica una pausa abierta
            deleted = day <= pause.paused_on
            extra["pause"] = {
                "paused_on": pause.paused_on.isoformat(),
                "resumed_on": None if deleted else day.isoformat(),
                "deleted": deleted,
            }
            if deleted:
                db.delete(pause)
            else:
                pause.resumed_on = day
        task.end_date = max(day, task.start_date)
    _mark_closed(task, day, outcome)
    return extra


def _to_testing(db: Session, task: Task, day: date) -> dict[str, Any]:
    """En desarrollo a En pruebas, como lo haría el responsable."""
    run = _enter_testing(db, task, day)
    return {"test_id": run.id}


def _leave_testing(
    db: Session, actor: User, task: Task, target: str, day: date, today: date, outcome: str
) -> dict[str, Any]:
    """En pruebas a En desarrollo o a Cerrada: la prueba abierta queda cancelada."""
    run = _open_run(db, task)
    if day < run.entered_on:
        raise ServiceError(422, STATUS_BEFORE_ENTRY)
    if target == "in_progress":
        assignee = _require_developer(db, task)
        if task.end_date is not None:
            pauses = _pauses_of(db, [task.id])[task.id]
            days = _candidate_days(
                db,
                assignee.id,
                task.start_date,
                task.end_date,
                pauses,
                today,
                "in_progress",
                exclude_task_id=task.id,
            )
            _check_limit(db, assignee, days, today, exclude_task_id=task.id)
    _resolve_run(run, actor, "cancelled", day)
    if target == "closed":
        _mark_closed(task, day, outcome)
    else:
        task.status = target
    return {"test_id": run.id}


def _reopen(db: Session, task: Task, day: date, days: int, today: date) -> dict[str, Any]:
    """Cerrada a En desarrollo (o Programada): vuelve como Fix de reapertura con `days` días."""
    last_result = db.scalar(select(func.max(TestRun.resolved_on)).where(TestRun.task_id == task.id))
    if last_result is not None and day < last_result:
        raise ServiceError(422, REOPEN_BEFORE_LAST_RESULT)
    # Piso: el inicio de la vuelta anterior o, si fue posterior a la creación (una Programada que
    # se cerró antes de empezar), el día de creación.
    if day < min(task.start_date, _created_on(task)):
        raise ServiceError(422, REOPEN_BEFORE_START)
    snapshot, _, _ = _restart_as_fix(db, task, day, days, today)
    # Sale de Cerrada: ya no tiene fecha ni resultado de cierre (la base lo exige).
    task.closed_on = None
    task.closed_outcome = None
    return {"previous_cycle": snapshot}


def set_status(
    db: Session, actor: User, task_id: int, data: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Cambia el estado de una tarea a mano (solo el líder). `data` trae `to`, `reason`, `date`
    (hoy por defecto; pasada sí, futura no) y, al reabrir una tarea cerrada, `days`.

    Si el responsable no tiene cupo, o falla cualquier regla, responde con el error y no cambia
    nada ni escribe auditoría.
    """
    task = _get_locked_task(db, actor, task_id, authorize=_only_admin(ONLY_ADMIN_SETS_STATUS))
    current, target = task.status, data["to"]
    if current == target:
        raise ServiceError(409, f"La tarea ya está {STATUS_NAMES[current].lower()}.")
    if (current, target) not in STATUS_CHANGES:
        raise ServiceError(
            409, f"No se puede pasar de {STATUS_NAMES[current]} a {STATUS_NAMES[target]}."
        )

    days = data.get("days")
    if current == "closed" and days is None:
        raise ServiceError(422, DAYS_REQUIRED_TO_REOPEN)
    if current != "closed" and days is not None:
        raise ServiceError(422, DAYS_ONLY_TO_REOPEN)
    today = clock.today()
    day = data.get("date") or today
    if day > today:
        raise ServiceError(422, STATUS_DATE_IN_FUTURE)

    # Al cerrar, sin resultado indicado la tarea queda entregada (sin pruebas).
    outcome = data.get("outcome") or "delivered"
    audit_fields = _REOPEN_AUDIT_FIELDS if current == "closed" else _STATUS_AUDIT_FIELDS
    before = {field: getattr(task, field) for field in audit_fields}
    if current == "scheduled" and target == "in_progress":
        extra = _start_now(db, task, day, today)
    elif target == "closed" and current in ("scheduled", "in_progress", "paused"):
        extra = _close(db, task, day, outcome)
    elif current == "in_progress" and target == "testing":
        extra = _to_testing(db, task, day)
    elif current == "testing":
        extra = _leave_testing(db, actor, task, target, day, today, outcome)
    else:  # Cerrada a En desarrollo
        extra = _reopen(db, task, day, days or 0, today)
    if target == "closed":
        extra = {**extra, "outcome": outcome, "closed_on": day.isoformat()}

    changes = {
        field: [_iso(before[field]), _iso(getattr(task, field))]
        for field in audit_fields
        if before[field] != getattr(task, field)
    }
    audit.record(
        db,
        "task.status_changed",
        user_id=actor.id,
        entity_type="task",
        entity_id=task.id,
        detail={
            "from": current,
            "to": target,
            "reason": data["reason"],
            "date": day.isoformat(),
            "changes": changes,
            **extra,
        },
        ip=ip,
    )
    db.flush()
    view = _view_of(db, task)  # antes del commit: nada puede fallar después de guardar
    db.commit()
    return view


def list_testing(db: Session) -> list[dict[str, Any]]:
    """Tareas En pruebas, de la que más espera a la que menos."""
    today = clock.today()
    rows = db.execute(
        select(Task, Client, User)
        .join(Client, Client.id == Task.client_id)
        .join(User, User.id == Task.assignee_id)
        .where(Task.status == "testing")
    ).all()
    ids = [task.id for task, _, _ in rows]
    pauses = _pause_rows(db, ids)
    tests = _test_rows(db, ids)

    items = []
    for task, client, assignee in rows:
        open_run = next((run for run in tests[task.id] if run.result is None), None)
        if open_run is None:  # no debería ocurrir: En pruebas implica una prueba abierta
            continue
        items.append(
            {
                "task": _view(task, client, assignee, pauses[task.id], tests[task.id], today),
                "entered_on": open_run.entered_on,
                "business_days_in_testing": scheduling.testing_business_days(
                    open_run.entered_on, today
                ),
                "_sort": (open_run.entered_on, task.id),
            }
        )
    items.sort(key=lambda item: item["_sort"])
    for item in items:
        del item["_sort"]
    return items
