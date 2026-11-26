from datetime import date

from app.schemas.common import OutModel
from app.schemas.task import TaskOut


class TestingItemOut(OutModel):
    """Una fila del tablero de pruebas."""

    __test__ = False  # pytest no debe tomar esta clase como una clase de pruebas

    task: TaskOut
    entered_on: date
    business_days_in_testing: int
