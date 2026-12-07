"""Agendamento diário (APScheduler).

Rotina às POST_HOUR:POST_MINUTE no fuso TIMEZONE:
histórico → pesquisa → curadoria → geração → revisão → persistência →
envio para aprovação no Discord → decisão do usuário (via botões).

Regras implementadas:
- um post por ciclo (dia local do fuso configurado);
- sem conteúdo repetido (diversidade via histórico do banco + `recent_posts.json`,
  e guarda de título duplicado antes de enviar);
- falhas de pesquisa/geração/envio são registradas e não derrubam o agendador;
- posts pendentes sobrevivem a reinícios (persistência no banco);
- nada é publicado automaticamente (a decisão é sempre humana, nos botões);
- sem fontes confiáveis, o fallback atemporal é usado — nenhum post é
  inventado para cumprir o horário.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agent import PostGenerationError, generate_post
from app.config import Settings, get_settings
from app.content import GeneratedPost
from app.curator import CurationError, curate
from app.database import (
    create_db_engine,
    init_db,
    make_session_factory,
    save_generated_post,
)
from app.models import STATUS_PENDING, Post
from app.research import ResearchError, research

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RECENT_POSTS_FILE = DATA_DIR / "recent_posts.json"

RECENT_TOPICS_LIMIT = 15


class SchedulerError(RuntimeError):
    """Falha ao iniciar o daemon de agendamento."""


# ---------------------------------------------------------------------------
# Passos da rotina
# ---------------------------------------------------------------------------


def review_post(post: GeneratedPost) -> GeneratedPost:
    """Revisão: revalida o schema e normaliza quebras de linha literais.

    Modelos às vezes devolvem `\n` como texto (barra invertida + n) em vez
    de quebra real; aqui convertemos para quebras verdadeiras antes de
    persistir/publicar — e revalidamos tudo no schema editorial.
    """
    data = post.model_dump()
    for field in ("hook", "body", "conclusion", "discussion_question"):
        value = data.get(field) or ""
        if "\\n" in value:
            data[field] = value.replace("\\n", "\n")
    return GeneratedPost.model_validate(data)


def _recent_topics(session_factory: sessionmaker) -> list[str]:
    """Histórico recente (diversidade): sidecar JSON + temas do banco."""
    from app.main import load_recent_topics  # import tardio evita ciclo

    topics = list(load_recent_topics(RECENT_POSTS_FILE))
    with session_factory() as session:
        rows = session.execute(
            select(Post.topic).order_by(Post.id.desc()).limit(RECENT_TOPICS_LIMIT)
        )
        topics.extend(row for (row,) in rows)

    unique: list[str] = []
    seen: set[str] = set()
    for topic in topics:
        key = topic.strip().lower()
        if key and key not in seen:
            seen.add(key)
            unique.append(topic)
    return unique


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _has_post_today(session: Session, settings: Settings) -> bool:
    """Existe post criado no dia local atual (fuso configurado)?"""
    tz = ZoneInfo(settings.timezone)
    today = datetime.now(tz).date()
    for (created_at,) in session.execute(select(Post.created_at)):
        if created_at is None:
            continue
        if _as_utc(created_at).astimezone(tz).date() == today:
            return True
    return False


def _title_exists(session: Session, title: str) -> bool:
    normalized = title.strip().lower()
    for (existing,) in session.execute(select(Post.title)):
        if existing.strip().lower() == normalized:
            return True
    return False


def _pending_count(session_factory: sessionmaker) -> int:
    with session_factory() as session:
        return len(
            session.scalars(
                select(Post.id).where(Post.status == STATUS_PENDING)
            ).all()
        )


def _session_factory_from_settings(settings: Settings) -> sessionmaker:
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    return make_session_factory(engine)


def _default_send(post_id: int, *, wait: bool) -> str | None:
    from app import discord_bot

    return asyncio.run(discord_bot.send_and_wait(post_id, wait=wait))


def _record_history(post: GeneratedPost) -> None:
    from app.main import record_recent_post  # import tardio evita ciclo

    try:
        record_recent_post(post.topic, post.category, path=RECENT_POSTS_FILE)
    except OSError as exc:
        logger.warning("Não foi possível registrar o histórico editorial: %s", exc)


# ---------------------------------------------------------------------------
# Rotina diária
# ---------------------------------------------------------------------------


def run_daily_pipeline(
    topic: str | None = None,
    *,
    wait: bool = True,
    show_post: bool = True,
    force: bool = False,
    log: Callable[[str], None] = print,
    settings: Settings | None = None,
    session_factory: sessionmaker | None = None,
    research_fn: Callable[..., object] = research,
    curate_fn: Callable[..., object] = curate,
    generate_fn: Callable[[str], GeneratedPost] = generate_post,
    send_fn: Callable[..., object] | None = None,
) -> str:
    """Executa o ciclo diário completo e devolve o resultado como texto.

    Resultados possíveis: `decided:{id}:{status}` (decisão registrada),
    `sent:{id}` (enviado, decisão pendente), `skipped` (já há post hoje),
    `repeated` (título já registrado), `failed:research|curate|generate|review`
    e `failed:discord:{id}` (post salvo, envio falhou).
    """
    settings = settings or get_settings()
    session_factory = session_factory or _session_factory_from_settings(settings)
    send = send_fn if send_fn is not None else _default_send

    with session_factory() as session:
        if not force and _has_post_today(session, settings):
            message = "Já existe um post neste ciclo (dia local atual). Nada será enviado."
            log(message)
            logger.info(message)
            return "skipped"
        if force and _has_post_today(session, settings):
            log("Guarda de ciclo ignorada por solicitação explícita (--force).")

    recent = _recent_topics(session_factory)
    log(f"Histórico recente para diversidade: {len(recent)} tema(s).")

    justification, summary, relevance, is_timeless = "", "", None, False
    if topic and topic.strip():
        selected_topic = topic.strip()
        log(f"Tema definido manualmente: {selected_topic}")
        justification = "Geração manual — tema definido pelo usuário, sem curadoria registrada."
    else:
        try:
            log("Pesquisando assuntos (Tavily)...")
            result = research_fn()
            log(f"Pesquisa: {len(result.sources)} fontes em {result.queries_run} consultas.")
        except ResearchError as exc:
            logger.error("Pesquisa falhou: %s", exc)
            log(f"[erro] Pesquisa falhou: {exc}")
            return "failed:research"

        log("Selecionando o tema do dia (curadoria)...")
        try:
            chosen = curate_fn(result, recent)  # type: ignore[operator]
        except CurationError as exc:
            logger.error("Curadoria falhou: %s", exc)
            log(f"[erro] Curadoria falhou: {exc}")
            return "failed:curate"
        selected_topic = chosen.topic  # type: ignore[attr-defined]
        justification = chosen.justification  # type: ignore[attr-defined]
        summary = chosen.summary  # type: ignore[attr-defined]
        relevance = chosen.relevance_score  # type: ignore[attr-defined]
        is_timeless = chosen.is_timeless  # type: ignore[attr-defined]
        log(
            f"Tema escolhido: {selected_topic} "
            f"({chosen.category}, {chosen.relevance_score:.1f}/10)"  # type: ignore[attr-defined]
        )

    log("Gerando o post (PydanticAI + Groq)...")
    try:
        post = generate_fn(selected_topic)
    except PostGenerationError as exc:
        logger.error("Geração falhou: %s", exc)
        log(f"[erro] Geração falhou: {exc}")
        return "failed:generate"

    try:
        post = review_post(post)
    except ValidationError as exc:
        logger.error("Revisão falhou: %s", exc)
        log(f"[erro] Revisão: conteúdo fora do schema editorial: {exc}")
        return "failed:review"

    if show_post:
        from app.main import print_post  # import tardio evita ciclo

        print_post(post)

    with session_factory() as session:
        if _title_exists(session, post.title):
            message = f"[erro] Conteúdo repetido: já existe um post com o título '{post.title}'."
            log(message)
            logger.warning("Conteúdo repetido detectado: %s", post.title)
            return "repeated"
        record = save_generated_post(
            session,
            post,
            justification=justification,
            summary=summary,
            relevance_score=relevance,
            is_timeless=is_timeless,
        )
    _record_history(post)
    log(f"Post salvo no banco: id={record.id} (status: {record.status})")

    log("Enviando para aprovação no Discord...")
    try:
        final_status = send(record.id, wait=wait)  # type: ignore[operator]
    except Exception as exc:
        logger.error("Envio para o Discord falhou: %s", exc)
        log(f"[erro] Envio para o Discord falhou: {exc}")
        log(f"O post #{record.id} permanece pendente — reenvie com 'send --post-id {record.id}'.")
        return f"failed:discord:{record.id}"

    if final_status is None:
        log(f"Post #{record.id} enviado (modo sem espera). Decida pelos botões ou via 'bot'.")
        return f"sent:{record.id}"

    log(f"Decisão registrada: post #{record.id} → {final_status}")
    return f"decided:{record.id}:{final_status}"


# ---------------------------------------------------------------------------
# APScheduler
# ---------------------------------------------------------------------------


def build_cron_trigger(settings: Settings) -> CronTrigger:
    """Trigger diário com hora/minuto e fuso das configurações."""
    return CronTrigger(
        hour=settings.post_hour,
        minute=settings.post_minute,
        timezone=ZoneInfo(settings.timezone),
    )


async def _daily_job(settings: Settings, session_factory: sessionmaker | None) -> None:
    """Job do APScheduler: executa a rotina em thread e registra o resultado."""

    def _sync() -> str:
        return run_daily_pipeline(
            wait=False,
            show_post=False,
            log=lambda message: logger.info("%s", message),
            settings=settings,
            session_factory=session_factory,
        )

    try:
        outcome = await asyncio.to_thread(_sync)
        logger.info("Rotina diária concluída: %s", outcome)
    except Exception:
        logger.exception("Rotina diária falhou de forma inesperada.")


def build_scheduler(
    settings: Settings, *, session_factory: sessionmaker | None = None
) -> AsyncIOScheduler:
    """Cria o agendador (não iniciado) com o job diário."""
    scheduler = AsyncIOScheduler(timezone=ZoneInfo(settings.timezone))
    scheduler.add_job(
        _daily_job,
        build_cron_trigger(settings),
        id="linkedin-daily-post",
        replace_existing=True,
        kwargs={"settings": settings, "session_factory": session_factory},
    )
    return scheduler


def run_scheduler() -> None:
    """Daemon: agendador diário + bot do Discord conectado no mesmo event loop."""
    settings = get_settings()
    from app import discord_bot as discord_bot_module

    if not settings.discord_bot_token or not settings.discord_channel_id:
        logger.warning(
            "Discord não configurado — os envios falharão até o .env ser preenchido."
        )

    session_factory = _session_factory_from_settings(settings)

    async def _main() -> None:
        bot = discord_bot_module.LinkedInDailyBot()
        job_scheduler = build_scheduler(settings, session_factory=session_factory)
        job_scheduler.start()
        next_run = job_scheduler.get_jobs()[0].next_run_time
        print(
            f"Agendador iniciado: próximo ciclo em {next_run:%d/%m/%Y %H:%M %Z} "
            f"(POST_HOUR={settings.post_hour}, POST_MINUTE={settings.post_minute}, "
            f"TIMEZONE={settings.timezone})."
        )
        print(f"Posts pendentes aguardando decisão: {_pending_count(session_factory)}")
        await bot.start(settings.discord_bot_token)

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
    except discord_bot_module.discord.LoginFailure as exc:
        raise SchedulerError(f"DISCORD_BOT_TOKEN inválido: {exc}") from exc
