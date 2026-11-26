"""Estado operativo para el líder: avisos de las copias de seguridad."""

from fastapi import APIRouter, Depends

from app.models import User
from app.ops import opsconfig, status
from app.schemas.ops import OpsStatusOut
from app.security.deps import require_admin

router = APIRouter(prefix="/ops", tags=["ops"])


@router.get("/status", response_model=OpsStatusOut)
def ops_status(_: User = Depends(require_admin)) -> dict:
    """Estado de las copias y de la prueba de restauración, con los avisos en español.

    Solo lee el archivo de estado local y comprueba si la carpeta de copias existe; no toca el
    disco externo ni devuelve rutas ni secretos. Se arma en cada llamada con la configuración
    vigente.
    """
    try:
        config = opsconfig.load_config()
    except opsconfig.OpsError as error:
        # Una variable mal escrita no debe romper la interfaz del líder: se avisa y ya.
        empty = {"last_at": None, "ok": False, "stale": True}
        return {
            "backup": {**empty, "age_hours": None, "message": error.message},
            "restore_test": {**empty, "age_days": None, "message": error.message},
            "warnings": [error.message],
        }
    return status.compute_status(config)
