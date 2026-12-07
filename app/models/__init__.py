"""Modelos de dados (SQLAlchemy).

Exporta a base declarativa e as tabelas do projeto.
"""

from app.models.post import (
    FINAL_STATUSES,
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    Base,
    Post,
)

__all__ = [
    "Base",
    "Post",
    "FINAL_STATUSES",
    "STATUS_PENDING",
    "STATUS_APPROVED",
    "STATUS_REJECTED",
]
