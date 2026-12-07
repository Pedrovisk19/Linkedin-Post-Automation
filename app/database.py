"""Persistência (SQLAlchemy 2 + SQLite).

Cria o engine e as sessões a partir de `DATABASE_URL` e concentra as
operações do domínio: salvar posts gerados, consultar por id/mensagem do
Discord e aplicar as transições de status do ciclo de aprovação e
publicação.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import Engine, create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.content import GeneratedPost
from app.models import (
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    Base,
    Post,
)

# Colunas adicionadas depois do lançamento: migração mínima para bancos antigos.
_POST_ADDED_COLUMNS: dict[str, str] = {
    "approved_by": "BIGINT",
    "linkedin_urn": "VARCHAR(100)",
}


def create_db_engine(database_url: str) -> Engine:
    """Cria o engine; bancos em memória compartilham a mesma conexão."""
    if database_url.startswith("sqlite") and ":memory:" in database_url:
        return create_engine(
            database_url,
            future=True,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    return create_engine(database_url, future=True)


def init_db(engine: Engine) -> None:
    """Cria as tabelas e aplica migrações mínimas (colunas novas)."""
    Base.metadata.create_all(engine)
    _ensure_new_columns(engine)


def _ensure_new_columns(engine: Engine) -> None:
    """Adiciona colunas novas em bancos criados antes da coluna existir."""
    existing = {column["name"] for column in inspect(engine).get_columns("posts")}
    with engine.begin() as connection:
        for name, column_type in _POST_ADDED_COLUMNS.items():
            if name not in existing:
                connection.execute(
                    text(f"ALTER TABLE posts ADD COLUMN {name} {column_type}")
                )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Cria a fábrica de sessões (objetos usáveis após o commit)."""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


# ---------------------------------------------------------------------------
# Operações do domínio
# ---------------------------------------------------------------------------


def save_generated_post(
    session: Session,
    post: GeneratedPost,
    *,
    justification: str = "",
    summary: str = "",
    relevance_score: float | None = None,
    is_timeless: bool = False,
) -> Post:
    """Persiste um post gerado, com status inicial `pending`."""
    record = Post(
        title=post.title,
        category=post.category,
        topic=post.topic,
        justification=justification,
        summary=summary,
        hook=post.hook,
        body=post.body,
        conclusion=post.conclusion,
        discussion_question=post.discussion_question,
        hashtags=json.dumps(post.hashtags, ensure_ascii=False),
        sources=json.dumps(post.sources, ensure_ascii=False),
        relevance_score=relevance_score,
        is_timeless=is_timeless,
        status=STATUS_PENDING,
    )
    session.add(record)
    session.commit()
    return record


def get_post(session: Session, post_id: int) -> Post | None:
    """Busca um post por id."""
    return session.get(Post, post_id)


def get_post_by_message_id(session: Session, message_id: str | int) -> Post | None:
    """Localiza o post vinculado a uma mensagem do Discord."""
    stmt = select(Post).where(Post.discord_message_id == str(message_id))
    return session.scalars(stmt).first()


def set_post_status(session: Session, post: Post, status: str) -> Post | None:
    """Aplica a transição `pending → approved/rejected` e persiste.

    Retorna None (sem alterar nada) se o post já estiver finalizado —
    garante uma única decisão por post.
    """
    if post.status != STATUS_PENDING:
        return None
    if status not in (STATUS_APPROVED, STATUS_REJECTED):
        raise ValueError(f"Status inválido: {status}")
    post.status = status
    session.commit()
    return post


def mark_mock_published(session: Session, post: Post) -> Post:
    """Publicação simulada (modo mock): apenas registra o momento."""
    post.published_at = datetime.now(timezone.utc)
    session.commit()
    return post


def mark_linkedin_published(session: Session, post: Post, urn: str) -> Post | None:
    """Registra a publicação real no LinkedIn (URN oficial).

    Retorna None se o post já tiver registro de publicação — impede
    publicações duplicadas também na camada de persistência.
    """
    if post.published_at is not None or post.linkedin_urn:
        return None
    post.linkedin_urn = urn
    post.published_at = datetime.now(timezone.utc)
    session.commit()
    return post
