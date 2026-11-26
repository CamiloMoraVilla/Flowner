from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.common import IdPath, client_ip
from app.db import get_db
from app.models import Client, User
from app.schemas.client import ClientCreate, ClientOut, ClientUpdate
from app.security.deps import current_user, require_admin
from app.services import accounts

# Cualquier usuario con sesión ve los clientes (los necesita para crear tareas); solo el
# administrador los crea y edita.
router = APIRouter(prefix="/clients", tags=["clients"])


@router.get("", response_model=list[ClientOut])
def list_clients(_: User = Depends(current_user), db: Session = Depends(get_db)) -> list[Client]:
    return accounts.list_clients(db)


@router.post("", response_model=ClientOut, status_code=status.HTTP_201_CREATED)
def create_client(
    body: ClientCreate,
    request: Request,
    actor: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Client:
    return accounts.create_client(db, actor.id, body.name, client_ip(request))


@router.patch("/{client_id}", response_model=ClientOut)
def update_client(
    client_id: IdPath,
    body: ClientUpdate,
    request: Request,
    actor: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Client:
    return accounts.update_client(
        db, actor.id, client_id, body.model_dump(exclude_unset=True), client_ip(request)
    )
