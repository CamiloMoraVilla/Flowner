from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.common import IdPath, client_ip
from app.db import get_db
from app.models import User
from app.schemas.user import UserCreate, UserOut, UserUpdate
from app.security.deps import require_admin
from app.services import accounts

# Solo el administrador gestiona usuarios y roles.
router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> list[User]:
    return accounts.list_users(db)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreate,
    request: Request,
    actor: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> User:
    return accounts.create_user(
        db,
        actor.id,
        name=body.name,
        email=body.email,
        password=body.password,
        is_admin=body.is_admin,
        is_developer=body.is_developer,
        ip=client_ip(request),
    )


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: IdPath,
    body: UserUpdate,
    request: Request,
    actor: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> User:
    return accounts.update_user(
        db, actor.id, user_id, body.model_dump(exclude_unset=True), client_ip(request)
    )
