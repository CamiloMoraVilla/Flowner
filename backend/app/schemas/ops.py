from datetime import datetime

from app.schemas.common import OutModel


class BackupStatusOut(OutModel):
    last_at: datetime | None
    age_hours: float | None
    ok: bool
    stale: bool
    message: str


class RestoreTestStatusOut(OutModel):
    last_at: datetime | None
    age_days: float | None
    ok: bool
    stale: bool
    message: str


class OpsStatusOut(OutModel):
    backup: BackupStatusOut
    restore_test: RestoreTestStatusOut
    warnings: list[str]
