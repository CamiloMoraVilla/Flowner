from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.schemas.gantt import GanttOut
from app.schemas.task import PauseDate
from app.security.deps import current_user
from app.services import gantt

# Cualquier usuario con sesión ve el Gantt; es solo lectura.
router = APIRouter(prefix="/gantt", tags=["gantt"])


@router.get(
    "", response_model=GanttOut, responses={422: {"description": "Fecha o semanas no válidas."}}
)
def get_gantt(
    from_: Annotated[
        PauseDate | None,
        Query(
            alias="from",
            description=(
                "Opcional, AAAA-MM-DD entre 2000-01-01 y 2100-12-31. Se ajusta al lunes de su "
                "semana; por defecto, la semana de hoy en Bogotá."
            ),
        ),
    ] = None,
    weeks: Annotated[int, Query(description="Semanas a mostrar: 2, 4 u 8.")] = gantt.DEFAULT_WEEKS,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Gantt por desarrollador: días, tareas con sus tramos y carriles, y la navegación."""
    start: date | None = from_
    return gantt.get_gantt(db, start, weeks)
