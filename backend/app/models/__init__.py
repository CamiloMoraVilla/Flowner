"""Modelos de la base de datos. Importarlos aquí registra todas las tablas en `Base.metadata`."""

from app.models.audit import AuditLog
from app.models.client import Client
from app.models.task import Comment, Pause, Task, TestRun
from app.models.user import LoginAttempt, User, UserSession

__all__ = [
    "AuditLog",
    "Client",
    "Comment",
    "LoginAttempt",
    "Pause",
    "Task",
    "TestRun",
    "User",
    "UserSession",
]
