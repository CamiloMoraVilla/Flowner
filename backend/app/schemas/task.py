import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BeforeValidator, Field, StringConstraints, model_validator

from app.api.common import MAX_ID
from app.errors import FullMessageError
from app.models.task import CATEGORY_TYPES, MAX_FIX_DAYS
from app.schemas.common import (
    OutModel,
    StrictModel,
    checked_text,
    has_control_chars,
    has_invisible_chars,
    has_visible_char,
)

TaskType = Literal["bot", "migration", "fix"]
TaskStatus = Literal["scheduled", "in_progress", "paused", "testing", "closed"]
TaskPriority = Literal["low", "medium", "high"]
ClosedOutcome = Literal["delivered", "cancelled"]

MIN_START_DATE = date(2000, 1, 1)
MAX_START_DATE = date(2100, 12, 31)
START_DATE_FORMAT_ERROR = "Fecha no válida; usa el formato AAAA-MM-DD."
START_DATE_RANGE_ERROR = (
    f"La fecha de inicio debe estar entre {MIN_START_DATE.isoformat()} "
    f"y {MAX_START_DATE.isoformat()}."
)
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_ALLOWED_IN_TEXT = ("\n", "\r", "\t")


def _check_description(value: str) -> str:
    # Se conservan los saltos de línea y tabuladores; no se admiten NUL, otros controles,
    # caracteres de formato (marcas bidireccionales, ancho cero), separadores de línea o párrafo
    # ni rellenos invisibles.
    if has_control_chars(value, allowed=_ALLOWED_IN_TEXT) or has_invisible_chars(value):
        raise FullMessageError("La descripción no puede tener caracteres de control ni invisibles.")
    return value


def _date_parser(range_message: str) -> Callable[[Any], Any]:
    """Solo cadenas «AAAA-MM-DD»: ni fechas con hora ni números (marcas de tiempo)."""

    def parse(value: Any) -> Any:
        if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
            raise ValueError(START_DATE_FORMAT_ERROR)
        try:
            parsed = date.fromisoformat(value)
        except ValueError as error:
            raise ValueError(START_DATE_FORMAT_ERROR) from error
        if not MIN_START_DATE <= parsed <= MAX_START_DATE:
            raise FullMessageError(range_message)
        return parsed

    return parse


Title = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    checked_text("título"),
]
Description = Annotated[str, Field(max_length=5000), AfterValidator(_check_description)]
Category = Annotated[int, Field(ge=1, le=4, strict=True)]
FixDays = Annotated[int, Field(ge=1, le=MAX_FIX_DAYS, strict=True)]
EntityId = Annotated[int, Field(ge=1, le=MAX_ID, strict=True)]
# Rango razonable para el inicio: evita fechas absurdas que desbordarían el cálculo del calendario.
StartDate = Annotated[date, BeforeValidator(_date_parser(START_DATE_RANGE_ERROR))]
# Fecha de una pausa o de una retoma: mismo rango, con su propio mensaje.
PauseDate = Annotated[
    date,
    BeforeValidator(
        _date_parser(
            f"La fecha debe estar entre {MIN_START_DATE.isoformat()} "
            f"y {MAX_START_DATE.isoformat()}."
        )
    ),
]


def _check_reason(value: str) -> str:
    # Como la descripción: se conservan saltos de línea y tabuladores (el motivo se escribe en un
    # textarea); no se admiten otros controles, marcas bidireccionales ni invisibles, y debe haber
    # al menos un carácter visible.
    if has_control_chars(value, allowed=_ALLOWED_IN_TEXT) or has_invisible_chars(value):
        raise FullMessageError("El motivo no puede tener caracteres de control ni invisibles.")
    if not has_visible_char(value):
        raise FullMessageError("El motivo no puede quedar vacío.")
    return value


# Motivo de un cambio manual de estado: 5 a 500 caracteres tras recortar los extremos.
StatusReason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=5, max_length=500),
    AfterValidator(_check_reason),
]

OUTCOME_ONLY_WHEN_CLOSING = "El resultado solo se indica al cerrar una tarea."
TASK_SHAPE_ERROR = "Un Bot o una Migración necesita una categoría de 1 a 4 y no lleva días de Fix."
FIX_SHAPE_ERROR = "Un Fix necesita sus días hábiles y no lleva categoría."


class _TaskShape(StrictModel):
    """Tipo, categoría y días de Fix: un Bot o una Migración llevan categoría y un Fix sus días."""

    type: TaskType
    category: Category | None = None
    fix_days: FixDays | None = None

    @model_validator(mode="after")
    def _check_shape(self) -> Self:
        if self.type in CATEGORY_TYPES and (self.category is None or self.fix_days is not None):
            raise ValueError(TASK_SHAPE_ERROR)
        if self.type == "fix" and (self.fix_days is None or self.category is not None):
            raise ValueError(FIX_SHAPE_ERROR)
        return self


class TaskCreate(_TaskShape):
    title: Title
    description: Description = ""
    client_id: EntityId
    assignee_id: EntityId | None = None
    priority: TaskPriority = "medium"
    start_date: StartDate


class PreviewEndIn(_TaskShape):
    start_date: StartDate
    assignee_id: EntityId | None = None
    task_id: EntityId | None = Field(
        default=None,
        description=(
            "Opcional: tarea que se está editando. Usa sus pausas y no la cuenta contra el límite."
        ),
    )


class TaskUpdate(StrictModel):
    """Solo cambian los campos presentes; un `null` explícito se ignora. El tipo no se cambia."""

    title: Title | None = None
    description: Description | None = None
    client_id: EntityId | None = None
    priority: TaskPriority | None = None
    assignee_id: EntityId | None = None
    start_date: StartDate | None = None
    category: Category | None = None
    fix_days: FixDays | None = None


class ClientRef(OutModel):
    id: int
    name: str


class AssigneeRef(OutModel):
    id: int
    name: str


class PauseIn(StrictModel):
    """Fecha de la pausa o de la retoma: sin ella (o `null`) es hoy; nunca futura."""

    date: PauseDate | None = Field(
        default=None,
        description="Opcional. Por defecto, hoy en Bogotá. No puede ser futura.",
        examples=["2026-11-17"],
    )


class PauseOut(OutModel):
    id: int
    paused_on: date
    resumed_on: date | None
    business_days: int


class PreviousCycleOut(OutModel):
    """Resumen de la vuelta de trabajo que terminó en una prueba fallida (sin sus pausas)."""

    type: TaskType
    category: int | None
    fix_days: int | None
    start_date: date
    end_date: date | None
    paused_business_days: int


class TestRunOut(OutModel):
    __test__ = False  # pytest no debe tomar esta clase como una clase de pruebas

    id: int
    entered_on: date
    resolved_on: date | None
    result: Literal["passed", "failed", "cancelled"] | None
    correction_days: int | None
    previous_cycle: PreviousCycleOut | None
    business_days: int


class SendToTestingIn(StrictModel):
    """Fecha de ingreso a pruebas: sin ella (o `null`) es hoy; nunca futura."""

    date: PauseDate | None = Field(
        default=None,
        description="Opcional. Por defecto, hoy en Bogotá. No puede ser futura.",
        examples=["2026-11-17"],
    )


class TestResultIn(StrictModel):
    __test__ = False  # pytest no debe tomar esta clase como una clase de pruebas

    result: Literal["passed", "failed"]
    date: PauseDate | None = Field(
        default=None,
        description="Opcional. Por defecto, hoy en Bogotá. No puede ser futura.",
        examples=["2026-11-17"],
    )
    correction_days: FixDays | None = Field(
        default=None,
        description="Obligatorio si la prueba falla (1 a 3650 días hábiles); no va si se aprueba.",
    )


class SetStatusIn(StrictModel):
    """Cambio manual de estado (solo el líder): destino, motivo, fecha de efecto y, al reabrir una
    tarea cerrada, los días del Fix.
    """

    to: Literal["in_progress", "testing", "closed"]
    reason: StatusReason
    date: PauseDate | None = Field(
        default=None,
        description="Opcional. Por defecto, hoy en Bogotá. No puede ser futura.",
        examples=["2026-11-17"],
    )
    days: FixDays | None = Field(
        default=None,
        description="Solo al reabrir una tarea cerrada (obligatorio): 1 a 3650 días hábiles.",
    )
    outcome: ClosedOutcome | None = Field(
        default=None,
        description=(
            "Solo al cerrar: `delivered` (entregada sin pruebas, por omisión) o `cancelled` "
            "(cancelada: no cuenta como entregada)."
        ),
    )

    @model_validator(mode="after")
    def _outcome_only_when_closing(self) -> Self:
        if self.outcome is not None and self.to != "closed":
            raise FullMessageError(OUTCOME_ONLY_WHEN_CLOSING)
        return self


class TaskOut(OutModel):
    id: int
    title: str
    description: str
    type: TaskType
    category: int | None
    fix_days: int | None
    development_days: int
    priority: TaskPriority
    status: TaskStatus
    start_date: date
    end_date: date | None
    is_overdue: bool
    created_at: datetime
    client: ClientRef
    assignee: AssigneeRef
    pauses: list[PauseOut]
    paused_business_days: int
    tests: list[TestRunOut]
    # Solo en tareas Cerradas (`null` en las demás): día del cierre y cómo terminó.
    closed_on: date | None
    closed_outcome: ClosedOutcome | None


class PreviewEndOut(OutModel):
    start_date: date
    end_date: date | None
    development_days: int
    conflict_day: date | None


class ClosedFacet(OutModel):
    """Cliente o responsable que aparece entre las tareas cerradas (sin otros datos)."""

    id: int
    name: str


class ClosedFacets(OutModel):
    clients: list[ClosedFacet]
    assignees: list[ClosedFacet]


class ClosedPageOut(OutModel):
    """Página de tareas cerradas, de la más reciente a la más antigua. `total` es el de la consulta
    ya filtrada; `facets` abarca todas las cerradas (sin filtrar).
    """

    items: list[TaskOut]
    total: int
    limit: int
    offset: int
    facets: ClosedFacets
