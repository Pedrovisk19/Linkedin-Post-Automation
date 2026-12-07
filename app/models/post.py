"""Modelo de dados do post (SQLAlchemy 2).

Cada linha representa um post gerado e seu ciclo de aprovação:
`pending` → `approved`/`rejected` (com publicação simulada no mock).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, Float, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
FINAL_STATUSES: tuple[str, ...] = (STATUS_APPROVED, STATUS_REJECTED)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _load_list(value: str) -> list[str]:
    """Desserializa uma coluna JSON de lista; retorno seguro em caso de erro."""
    try:
        data = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return [str(item) for item in data] if isinstance(data, list) else []


class Base(DeclarativeBase):
    """Base declarativa do projeto."""


class Post(Base):
    """Post gerado, estado de aprovação e metadados do Discord."""

    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(100))
    topic: Mapped[str] = mapped_column(String(300))
    justification: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    hook: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    conclusion: Mapped[str] = mapped_column(Text)
    discussion_question: Mapped[str] = mapped_column(Text)
    hashtags: Mapped[str] = mapped_column(Text, default="[]")
    sources: Mapped[str] = mapped_column(Text, default="[]")
    relevance_score: Mapped[float | None] = mapped_column(Float, default=None)
    is_timeless: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default=STATUS_PENDING, index=True)
    approved_by: Mapped[int | None] = mapped_column(BigInteger, default=None)
    discord_message_id: Mapped[str | None] = mapped_column(String(64), default=None, index=True)
    linkedin_urn: Mapped[str | None] = mapped_column(String(100), default=None)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc, onupdate=_now_utc
    )

    @property
    def hashtag_list(self) -> list[str]:
        """Hashtags desserializadas."""
        return _load_list(self.hashtags)

    @property
    def source_list(self) -> list[str]:
        """Fontes desserializadas."""
        return _load_list(self.sources)

    @property
    def full_text(self) -> str:
        """Texto do post exatamente como será publicado."""
        return "\n\n".join(
            (self.hook, self.body, self.conclusion, self.discussion_question)
        )
