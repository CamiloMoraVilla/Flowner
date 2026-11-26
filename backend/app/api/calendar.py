from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.models import User
from app.schemas.gantt import HolidayOut
from app.security.deps import current_user
from app.services import workdays

router = APIRouter(prefix="/calendar", tags=["calendar"])


@router.get("/holidays", response_model=list[HolidayOut])
def list_holidays(
    year: Annotated[int, Query(ge=2000, le=2100, description="Año entre 2000 y 2100.")],
    _: User = Depends(current_user),
) -> list[dict[str, object]]:
    """Festivos de Colombia del año, por fecha, con el nombre que da la librería."""
    return [{"date": day, "name": name} for day, name in workdays.holidays_with_names(year)]
