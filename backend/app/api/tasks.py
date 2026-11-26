from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from app.api.common import MAX_ID, IdPath, client_ip
from app.db import get_db
from app.models import User
from app.schemas.task import (
    ClosedOutcome,
    ClosedPageOut,
    PauseDate,
    PauseIn,
    PreviewEndIn,
    PreviewEndOut,
    SendToTestingIn,
    SetStatusIn,
    TaskCreate,
    TaskOut,
    TaskStatus,
    TaskType,
    TaskUpdate,
    TestResultIn,
)
from app.security.deps import current_user
from app.services import tasks

# Cualquier usuario con sesión usa estas rutas; el servicio decide quién puede cambiar qué.
router = APIRouter(prefix="/tasks", tags=["tasks"])


_FORBIDDEN = {"description": "Solo el responsable o el administrador pueden editar la tarea."}
_NOT_FOUND = {"description": "La tarea no existe."}

PAUSE_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: _FORBIDDEN,
    404: _NOT_FOUND,
    409: {"description": "La tarea no está En desarrollo, ya está pausada o ya tiene 100 pausas."},
    422: {
        "description": (
            "Fecha no válida, futura, anterior al inicio de la tarea o no posterior a la última "
            "retoma."
        )
    },
}
RESUME_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: _FORBIDDEN,
    404: _NOT_FOUND,
    409: {
        "description": (
            "La tarea no está pausada, o el responsable ya tiene 3 tareas activas en algún día "
            "del nuevo calendario (`conflict_day`); la pausa sigue abierta."
        )
    },
    422: {
        "description": (
            "Fecha no válida, futura o no posterior a la pausa, o el responsable ya no es un "
            "desarrollador activo."
        )
    },
}


@router.get("", response_model=list[TaskOut])
def list_tasks(
    developer_id: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    client_id: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    status_filter: Annotated[list[TaskStatus] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=MAX_ID)] = 0,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Lista tareas por fecha de inicio. Sin `status` no incluye las cerradas; con `status`
    (repetible) devuelve exactamente los estados pedidos, `closed` incluido.
    """
    return tasks.list_tasks(
        db,
        developer_id=developer_id,
        client_id=client_id,
        statuses=status_filter,
        limit=limit,
        offset=offset,
    )


# Texto de búsqueda: se recortan los extremos y no puede pasar de 100 caracteres.
SearchText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]


@router.get(
    "/closed",
    response_model=ClosedPageOut,
    responses={422: {"description": "Algún filtro no es válido, o `closed_from` > `closed_to`."}},
)
def list_closed_tasks(
    q: Annotated[
        SearchText | None, Query(description="El título contiene este texto (máx. 100).")
    ] = None,
    client_id: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    developer_id: Annotated[
        int | None, Query(ge=1, le=MAX_ID, description="Responsable de la tarea.")
    ] = None,
    type_filter: Annotated[TaskType | None, Query(alias="type")] = None,
    outcome: Annotated[ClosedOutcome | None, Query()] = None,
    closed_from: Annotated[
        PauseDate | None, Query(description="Cerrada desde (AAAA-MM-DD, incluida).")
    ] = None,
    closed_to: Annotated[
        PauseDate | None, Query(description="Cerrada hasta (AAAA-MM-DD, incluida).")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=MAX_ID)] = 0,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Tareas cerradas, de la más reciente a la más antigua, con filtros, total y facetas.

    Es historial de solo lectura: no promueve ni cambia nada. Se registra antes que
    `/tasks/{task_id}`.

    `q` no distingue mayúsculas: en SQLite solo las de letras ASCII; en PostgreSQL según la
    colación de la base (la de `setup-db.ps1`, C.UTF-8, cubre Unicode). Sí distingue acentos.
    """
    closed_date_from: date | None = closed_from
    closed_date_to: date | None = closed_to
    return tasks.list_closed(
        db,
        q=q or None,
        client_id=client_id,
        developer_id=developer_id,
        task_type=type_filter,
        outcome=outcome,
        closed_from=closed_date_from,
        closed_to=closed_date_to,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_task(
    body: TaskCreate,
    request: Request,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return tasks.create_task(db, actor, body.model_dump(), client_ip(request))


@router.post("/preview-end", response_model=PreviewEndOut)
def preview_end(
    body: PreviewEndIn,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return tasks.preview_end(db, actor, body.model_dump())


@router.patch("/{task_id}", response_model=TaskOut)
def update_task(
    task_id: IdPath,
    body: TaskUpdate,
    request: Request,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return tasks.update_task(
        db, actor, task_id, body.model_dump(exclude_unset=True), client_ip(request)
    )


@router.post("/{task_id}/pause", response_model=TaskOut, responses=PAUSE_RESPONSES)
def pause_task(
    task_id: IdPath,
    request: Request,
    body: PauseIn | None = None,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Pausa la tarea en la fecha indicada (hoy si no se manda); nunca futura."""
    on = body.date if body else None
    return tasks.pause_task(db, actor, task_id, on, client_ip(request))


@router.post("/{task_id}/resume", response_model=TaskOut, responses=RESUME_RESPONSES)
def resume_task(
    task_id: IdPath,
    request: Request,
    body: PauseIn | None = None,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Retoma la tarea en la fecha indicada (hoy si no se manda); nunca futura."""
    on = body.date if body else None
    return tasks.resume_task(db, actor, task_id, on, client_ip(request))


_ONLY_ASSIGNEE = {"description": "Solo el responsable de la tarea puede hacerlo."}

SEND_TO_TESTING_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: _ONLY_ASSIGNEE,
    404: _NOT_FOUND,
    409: {"description": "La tarea no está En desarrollo, o ya está en pruebas."},
    422: {
        "description": (
            "Fecha no válida, futura, anterior al inicio de la tarea o anterior a la última retoma."
        )
    },
}
TEST_RESULT_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: _ONLY_ASSIGNEE,
    404: _NOT_FOUND,
    409: {
        "description": (
            "La tarea no está en pruebas, o al volver como Fix el responsable ya tiene 3 tareas "
            "activas en algún día (`conflict_day`); no cambia nada."
        )
    },
    422: {
        "description": (
            "Días de corrección obligatorios si falla y no permitidos si se aprueba, o fecha no "
            "válida, futura o anterior al ingreso a pruebas."
        )
    },
}


SET_STATUS_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Solo el líder puede cambiar el estado a mano."},
    404: _NOT_FOUND,
    409: {
        "description": (
            "El cambio no existe desde el estado actual, la tarea ya tiene ese estado, o el "
            "responsable ya tiene 3 tareas activas en algún día (`conflict_day`); no cambia nada."
        )
    },
    422: {
        "description": (
            "Motivo no válido, fecha no válida, futura o anterior a lo ya registrado, días "
            "faltantes al reabrir o sobrantes en otro cambio, o el responsable ya no es un "
            "desarrollador activo."
        )
    },
}


@router.post("/{task_id}/set-status", response_model=TaskOut, responses=SET_STATUS_RESPONSES)
def set_status(
    task_id: IdPath,
    body: SetStatusIn,
    request: Request,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cambia el estado a mano (solo el líder): iniciar ya, pasar a pruebas, sacar de pruebas,
    cerrar sin pruebas o reabrir como Fix. Exige un motivo, que queda en la auditoría.
    """
    return tasks.set_status(db, actor, task_id, body.model_dump(), client_ip(request))


@router.post(
    "/{task_id}/send-to-testing", response_model=TaskOut, responses=SEND_TO_TESTING_RESPONSES
)
def send_to_testing(
    task_id: IdPath,
    request: Request,
    body: SendToTestingIn | None = None,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Pasa la tarea a pruebas (solo su responsable); sale del Gantt y deja de contar cupo."""
    on = body.date if body else None
    return tasks.send_to_testing(db, actor, task_id, on, client_ip(request))


@router.post("/{task_id}/test-result", response_model=TaskOut, responses=TEST_RESULT_RESPONSES)
def register_test_result(
    task_id: IdPath,
    body: TestResultIn,
    request: Request,
    actor: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Registra la prueba (solo el responsable): aprobada cierra la tarea; fallida la devuelve al
    Gantt como Fix de corrección con los días indicados.
    """
    return tasks.register_test_result(db, actor, task_id, body.model_dump(), client_ip(request))
