from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.schemas.testing import TestingItemOut
from app.security.deps import current_user
from app.services import tasks

# Cualquier usuario con sesión ve el tablero; solo el responsable registra el resultado.
router = APIRouter(prefix="/testing", tags=["testing"])


@router.get("", response_model=list[TestingItemOut])
def list_testing(
    _: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    """Tareas En pruebas, de la que más espera a la que menos."""
    return tasks.list_testing(db)
