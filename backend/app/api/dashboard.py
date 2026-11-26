from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import clock
from app.api.common import MAX_ID
from app.db import get_db
from app.models import User
from app.schemas.dashboard import DashboardOut, DashboardRange, DueSoonOut
from app.security.deps import current_user
from app.services import dashboard

# Cualquier usuario con sesión ve el dashboard; es solo lectura.
router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get(
    "",
    response_model=DashboardOut,
    responses={422: {"description": "El periodo o el desarrollador no son válidos."}},
)
def get_dashboard(
    range_: Annotated[
        DashboardRange,
        Query(
            alias="range",
            description="Periodo: `30d`, `90d` (por omisión), `year` (este año) o `all` (todo).",
        ),
    ] = "90d",
    developer_id: Annotated[
        int | None,
        Query(
            ge=1, le=MAX_ID, description="Opcional: limita todo a las tareas de ese responsable."
        ),
    ] = None,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cifras del dashboard: totales actuales, entregas por periodo, reparto por cliente y por
    responsable, calidad, carga del equipo y listas de vencimientos. Solo lectura.
    """
    return dashboard.get_dashboard(db, range_, developer_id)


@router.get("/due-soon", response_model=DueSoonOut)
def get_due_soon(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Tareas En desarrollo atrasadas o que vencen hoy o en a lo sumo 2 días hábiles. El líder ve
    las de todos y cada desarrollador solo las suyas (lo decide el servicio). Solo lectura.
    """
    return dashboard.get_due_soon(db, user, clock.today())
