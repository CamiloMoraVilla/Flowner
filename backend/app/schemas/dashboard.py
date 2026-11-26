from datetime import date
from typing import Literal

from pydantic import ConfigDict, Field

from app.schemas.common import OutModel
from app.schemas.task import ClosedOutcome, TaskStatus

DashboardRange = Literal["30d", "90d", "year", "all"]


class _AliasedOut(OutModel):
    """`from` es una palabra reservada de Python: el campo se llama `from_` y sale como `from`."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class DashboardRangeOut(_AliasedOut):
    key: DashboardRange
    from_: date | None = Field(alias="from")
    to: date
    granularity: Literal["week", "month"]


class DashboardTotalsOut(OutModel):
    all: int
    scheduled: int
    in_progress: int
    paused: int
    testing: int
    delivered: int
    cancelled: int
    overdue: int
    active_today: int


class DashboardByTypeOut(OutModel):
    bot: int
    migration: int
    fix: int


class DashboardRangeTotalsOut(OutModel):
    delivered: int
    cancelled: int
    created: int


class DashboardGroupOut(OutModel):
    id: int
    name: str
    total: int
    delivered: int
    scheduled: int
    in_progress: int
    paused: int
    testing: int
    overdue: int
    share_pct: float


class DashboardPeriodOut(OutModel):
    start: date
    end: date
    label: str
    delivered: int
    created: int


class DashboardQualityOut(OutModel):
    avg_cycle_business_days: float | None
    avg_testing_business_days: float | None
    tests_passed: int
    tests_failed: int
    first_pass_pct: float | None


class DashboardWorkloadOut(OutModel):
    id: int
    name: str
    active_today: int
    limit: int


class DashboardUpcomingOut(OutModel):
    id: int
    title: str
    client: str
    assignee: str
    end_date: date
    status: TaskStatus


class DashboardOverdueOut(OutModel):
    id: int
    title: str
    client: str
    assignee: str
    end_date: date
    overdue_business_days: int


class DashboardRecentOut(OutModel):
    id: int
    title: str
    client: str
    assignee: str
    closed_on: date
    outcome: ClosedOutcome


class DueSoonItemOut(OutModel):
    id: int
    title: str
    client: str
    assignee: str
    end_date: date
    state: Literal["overdue", "due"]
    business_days_left: int | None
    overdue_business_days: int | None


class DueSoonOut(OutModel):
    today: date
    window_business_days: int
    total: int
    items: list[DueSoonItemOut]


class DashboardOut(OutModel):
    range: DashboardRangeOut
    generated_on: date
    totals: DashboardTotalsOut
    by_type: DashboardByTypeOut
    range_totals: DashboardRangeTotalsOut
    by_client: list[DashboardGroupOut]
    by_user: list[DashboardGroupOut]
    series: list[DashboardPeriodOut]
    quality: DashboardQualityOut
    workload: list[DashboardWorkloadOut]
    upcoming: list[DashboardUpcomingOut]
    overdue: list[DashboardOverdueOut]
    recent: list[DashboardRecentOut]
