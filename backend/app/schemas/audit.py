from datetime import datetime
from typing import Any

from app.schemas.common import OutModel


class AuditOut(OutModel):
    id: int
    user_id: int | None
    action: str
    entity_type: str | None
    entity_id: int | None
    detail: dict[str, Any]
    ip: str | None
    created_at: datetime
