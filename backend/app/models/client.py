from sqlalchemy import Index, String, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Client(Base):
    """Cliente al que pertenece una tarea."""

    __tablename__ = "clients"
    # Nombre único sin importar mayúsculas: la base lo garantiza aunque dos altas lleguen a la vez.
    # (La aplicación además compara con `lower()` de Python, que sí entiende las tildes.)
    __table_args__ = (Index("uq_clients_name_lower", text("lower(name)"), unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(server_default=true())
