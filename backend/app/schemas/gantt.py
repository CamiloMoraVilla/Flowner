from datetime import date
from typing import Literal

from pydantic import ConfigDict, Field

from app.schemas.common import OutModel
from app.schemas.task import TaskOut


class _AliasedOut(OutModel):
    """`from` es una palabra reservada de Python: el campo se llama `from_` y sale como `from`."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class SegmentOut(_AliasedOut):
    kind: Literal["work", "pause", "overdue"]
    from_: date = Field(alias="from")
    to: date


class GanttTaskOut(TaskOut):
    lane: int
    segments: list[SegmentOut]


class GanttDeveloperOut(OutModel):
    id: int
    name: str
    is_admin: bool


class GanttRowOut(OutModel):
    developer: GanttDeveloperOut
    lanes: int
    tasks: list[GanttTaskOut]


class GanttRangeOut(_AliasedOut):
    from_: date = Field(alias="from")
    to: date
    weeks: Literal[2, 4, 8]


class GanttNavigationOut(OutModel):
    previous: date
    next: date
    today: date


class GanttDayOut(OutModel):
    date: date
    weekday: int
    business: bool
    holiday: str | None


class GanttOut(OutModel):
    range: GanttRangeOut
    today: date
    navigation: GanttNavigationOut
    days: list[GanttDayOut]
    rows: list[GanttRowOut]


class HolidayOut(OutModel):
    date: date
    name: str
