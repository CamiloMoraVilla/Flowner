from app.schemas.common import Name, OutModel, StrictModel


class ClientOut(OutModel):
    id: int
    name: str
    is_active: bool


class ClientCreate(StrictModel):
    name: Name


class ClientUpdate(StrictModel):
    name: Name | None = None
    is_active: bool | None = None
