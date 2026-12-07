"""Bot de aprovação no Discord (discord.py).

Fluxo de aprovação:
- O pipeline (`submit`) salva o post com status `pending`, envia a
  mensagem (embed + botões) para o canal configurado e fica conectado
  aguardando a decisão — ou encerra logo com `--no-wait`.
- `bot` inicia o daemon: registra a view persistente e processa os
  cliques, inclusive de mensagens enviadas em execuções anteriores (a
  decisão localiza o post pelo id da mensagem no banco).

Segurança:
- Somente `DISCORD_APPROVED_USER_ID` pode aprovar/rejeitar.
- O post da interação é validado pelo id da mensagem no banco.
- Posts já finalizados ignoram novas interações (sem dupla decisão).
- Toda mudança de status é persistida; falhas de conexão e interações
  expiradas são tratadas sem quebrar o processo.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import discord
from sqlalchemy.orm import Session, sessionmaker

from app import linkedin
from app.config import Settings, get_settings
from app.database import (
    create_db_engine,
    get_post,
    get_post_by_message_id,
    init_db,
    make_session_factory,
    mark_linkedin_published,
    mark_mock_published,
    set_post_status,
)
from app.linkedin import LinkedInError
from app.models import STATUS_APPROVED, STATUS_PENDING, STATUS_REJECTED, Post

logger = logging.getLogger(__name__)

APPROVE_CUSTOM_ID = "linkedin_daily:approve"
REJECT_CUSTOM_ID = "linkedin_daily:reject"
DECISIONS: tuple[str, ...] = ("approve", "reject")

READY_TIMEOUT_SECONDS = 60.0
POLL_SECONDS = 2.0

FIELD_LIMIT = 1024
MOTIVO_LIMIT = 800
SOURCES_LIMIT = 800


class DiscordError(RuntimeError):
    """Falha na integração com o Discord (configuração, permissão ou conexão)."""


@dataclass(frozen=True)
class DecisionOutcome:
    """Resultado de uma tentativa de decisão sobre um post."""

    status: str  # approved/rejected/unauthorized/already_finalized/post_not_found
    message: str
    post_id: int | None = None
    changed: bool = False


# ---------------------------------------------------------------------------
# Sessões (lazy, com hook de teste via monkeypatch em _session_factory)
# ---------------------------------------------------------------------------

_session_factory: sessionmaker[Session] | None = None


def get_session_factory() -> sessionmaker[Session]:
    """Cria (uma única vez) a session factory a partir de DATABASE_URL."""
    global _session_factory
    if _session_factory is None:
        settings = get_settings()
        engine = create_db_engine(settings.database_url)
        init_db(engine)
        _session_factory = make_session_factory(engine)
    return _session_factory


# ---------------------------------------------------------------------------
# Decisão (lógica pura + persistência — testável sem gateway)
# ---------------------------------------------------------------------------


def apply_decision(
    message_id: str,
    decision: str,
    user_id: int | None,
    *,
    session_factory: sessionmaker[Session] | None = None,
    approved_user_id: int | None = None,
) -> DecisionOutcome:
    """Aplica aprovação/rejeição com todas as guardas e persiste.

    - `session_factory`: opcional (injeção para testes);
    - `approved_user_id`: opcional (injeção para testes; por padrão vem do .env).
    """
    if decision not in DECISIONS:
        raise ValueError(f"Decisão inválida: {decision}")

    factory = session_factory or get_session_factory()
    effective_user = (
        approved_user_id
        if approved_user_id is not None
        else get_settings().discord_approved_user_id
    )

    with factory() as session:
        post = get_post_by_message_id(session, message_id)
        if post is None:
            return DecisionOutcome(
                "post_not_found",
                "Esta mensagem não corresponde a nenhum post registrado.",
            )

        if effective_user is None or user_id != effective_user:
            logger.warning(
                "Decisão negada: usuário %s tentou decidir o post %s.", user_id, post.id
            )
            return DecisionOutcome(
                "unauthorized",
                "Somente o usuário aprovado (DISCORD_APPROVED_USER_ID) pode decidir este post.",
                post_id=post.id,
            )

        if post.status != STATUS_PENDING:
            return DecisionOutcome(
                "already_finalized",
                f"Este post já foi finalizado (status: {post.status}).",
                post_id=post.id,
            )

        new_status = STATUS_APPROVED if decision == "approve" else STATUS_REJECTED
        if new_status == STATUS_APPROVED:
            post.approved_by = user_id  # aprovador persistido (rastreabilidade)
        decided = set_post_status(session, post, new_status)
        if decided is None:  # corrida: outro handler decidiu primeiro
            return DecisionOutcome(
                "already_finalized",
                f"Este post já foi finalizado (status: {post.status}).",
                post_id=post.id,
            )

        if new_status == STATUS_APPROVED:
            label = _publish_after_approval(session, post)
        else:
            label = "rejeitado ❌"
        return DecisionOutcome(
            new_status, f"Post #{post.id} {label}.", post_id=post.id, changed=True
        )


def _publish_after_approval(session: Session, post: Post) -> str:
    """Publica o post recém-aprovado (mock ou API oficial) e devolve o rótulo."""
    settings = get_settings()
    if settings.publication_mode != "live":
        mark_mock_published(session, post)
        logger.info("Publicação simulada (mock) do post %s.", post.id)
        return "aprovado ✅ — publicação simulada (mock)"

    # Recarrega o post já persistido como approved e publica via API oficial.
    with get_session_factory()() as reload_session:
        fresh = get_post(reload_session, post.id)
    if fresh is None:
        return "aprovado ✅ — post não encontrado no banco (publicação não executada)"

    try:
        result = linkedin.publish_post(fresh)
    except LinkedInError as exc:
        logger.error("Publicação do post %s falhou: %s", post.id, exc)
        return (
            f"aprovado ✅ — publicação no LinkedIn FALHOU: {exc} "
            f"Republique com 'publish --post-id {post.id}'."
        )

    with get_session_factory()() as persist_session:
        fresh = get_post(persist_session, post.id)
        if fresh is None or mark_linkedin_published(persist_session, fresh, result.urn) is None:
            logger.warning("Registro de publicação duplicado para o post %s.", post.id)
            return "aprovado ✅ — registro de publicação duplicado ignorado"
    logger.info("Post %s publicado no LinkedIn: %s", post.id, result.urn)
    return f"aprovado ✅ e publicado no LinkedIn ({result.urn})"


# ---------------------------------------------------------------------------
# Mensagem e view
# ---------------------------------------------------------------------------


def _truncate(value: str, limit: int = FIELD_LIMIT) -> str:
    value = (value or "").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def build_approval_embed(post: Post, publication_mode: str | None = None) -> discord.Embed:
    """Mensagem organizada com o post exatamente como será publicado."""
    settings = get_settings()
    mode = publication_mode or settings.publication_mode

    if post.published_at is not None and post.linkedin_urn:
        color = discord.Color.green()
        badge = "Publicado no LinkedIn ✅"
    elif post.status == STATUS_APPROVED:
        color = discord.Color.green()
        badge = (
            "Aprovado — publicação simulada (mock)"
            if mode != "live"
            else "Aprovado — aguardando publicação real"
        )
    elif post.status == STATUS_REJECTED:
        color = discord.Color.red()
        badge = "Rejeitado"
    else:
        color = discord.Color.blurple()
        badge = "Aguardando sua decisão"

    generated_at = (
        post.created_at.strftime("%d/%m/%Y %H:%M UTC") if post.created_at else "—"
    )
    embed = discord.Embed(
        title=_truncate(post.title, 250),
        description=_truncate(post.full_text, 4090),
        color=color,
        timestamp=post.created_at,
    )
    embed.add_field(name="Categoria", value=post.category, inline=True)
    embed.add_field(name="Tema", value=_truncate(post.topic), inline=True)
    embed.add_field(name="Data de geração", value=generated_at, inline=True)

    motivo = post.justification.strip() or "Geração manual — sem curadoria registrada."
    embed.add_field(name="Motivo da escolha", value=_truncate(motivo, MOTIVO_LIMIT), inline=False)
    embed.add_field(
        name="Hashtags",
        value=" ".join(f"#{tag}" for tag in post.hashtag_list) or "—",
        inline=False,
    )
    sources = "\n".join(f"• {source}" for source in post.source_list) or "—"
    embed.add_field(name="Fontes consultadas", value=_truncate(sources, SOURCES_LIMIT), inline=False)
    if post.linkedin_urn:
        embed.add_field(
            name="LinkedIn",
            value=f"https://www.linkedin.com/feed/update/{post.linkedin_urn}/",
            inline=False,
        )
    embed.set_footer(text=f"Post #{post.id} • {badge}")
    return embed


class ApprovalView(discord.ui.View):
    """Botões de decisão (view persistente — sobrevive a restarts do bot)."""

    def __init__(self, *, disabled: bool = False) -> None:
        super().__init__(timeout=None)
        if disabled:
            for child in self.children:
                child.disabled = True

    @discord.ui.button(
        label="Aprovar e publicar",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id=APPROVE_CUSTOM_ID,
    )
    async def approve_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await handle_decision_interaction(interaction, "approve")

    @discord.ui.button(
        label="Rejeitar",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id=REJECT_CUSTOM_ID,
    )
    async def reject_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await handle_decision_interaction(interaction, "reject")


# ---------------------------------------------------------------------------
# Interações
# ---------------------------------------------------------------------------


async def _safe_followup(interaction: discord.Interaction, content: str) -> None:
    try:
        await interaction.followup.send(content, ephemeral=True)
    except discord.HTTPException as exc:
        logger.warning("Falha ao responder a interação: %s", exc)


async def _finalize_message(message: discord.Message, post_id: int) -> None:
    """Reescreve a mensagem original: status atualizado + botões desativados."""
    with get_session_factory()() as session:
        post = get_post(session, post_id)
    if post is None:
        return
    try:
        await message.edit(embed=build_approval_embed(post), view=ApprovalView(disabled=True))
    except discord.HTTPException as exc:
        logger.warning("Não foi possível atualizar a mensagem do post %s: %s", post_id, exc)


async def handle_decision_interaction(interaction: discord.Interaction, decision: str) -> None:
    """Processa um clique nos botões com todas as guardas.

    Reconhece a interação rapidamente (defer), aplica a decisão fora do
    event loop (banco em thread), responde em mensagem efêmera e, quando
    a decisão é válida, atualiza a mensagem original com o resultado.
    Interações expiradas ou falhas de gateway são registradas e ignoradas.
    """
    message = interaction.message
    user_id = interaction.user.id if interaction.user else None
    message_id = str(message.id) if message is not None else None

    try:
        await interaction.response.defer(ephemeral=True)
    except discord.HTTPException as exc:
        logger.warning("Interação expirada ou inválida: %s", exc)
        return

    if message_id is None:
        await _safe_followup(interaction, "Interação sem mensagem associada.")
        return

    outcome = await asyncio.to_thread(apply_decision, message_id, decision, user_id)
    await _safe_followup(interaction, outcome.message)

    if outcome.changed and outcome.post_id is not None and message is not None:
        await _finalize_message(message, outcome.post_id)


# ---------------------------------------------------------------------------
# Cliente Discord
# ---------------------------------------------------------------------------


def _explain_channel_failure(exc: Exception, channel_id: int) -> Exception:
    """Traduz erros comuns de envio em mensagens acionáveis."""
    text = str(exc)
    if "10003" in text or "Unknown Channel" in text:
        return DiscordError(
            f"Canal {channel_id} não encontrado pelo Discord. Confira se DISCORD_CHANNEL_ID "
            "é o ID de um CANAL (botão direito no canal → Copiar ID do canal) — não o ID do "
            f"servidor — e se o bot foi convidado para o servidor onde o canal existe. Detalhe: {text}"
        )
    if "50001" in text or "Missing Permissions" in text or "Forbidden" in text:
        return DiscordError(
            f"Sem permissão no canal {channel_id}. Reconvide o bot com as permissões "
            f"'Send Messages' e 'Embed Links'. Detalhe: {text}"
        )
    return exc


class LinkedInDailyBot(discord.Client):
    """Cliente com a view persistente e o schema do banco garantidos."""

    def __init__(self) -> None:
        super().__init__(intents=discord.Intents.default())

    async def setup_hook(self) -> None:
        get_session_factory()  # garante engine/schema
        self.add_view(ApprovalView())


def _require_discord_config(settings: Settings) -> None:
    missing = [
        name
        for name, value in (
            ("DISCORD_BOT_TOKEN", settings.discord_bot_token),
            ("DISCORD_CHANNEL_ID", settings.discord_channel_id),
        )
        if not value
    ]
    if missing:
        raise DiscordError("Configuração ausente no .env: " + ", ".join(missing) + ".")


def _current_status(post_id: int) -> str | None:
    with get_session_factory()() as session:
        post = get_post(session, post_id)
        return post.status if post is not None else None


async def send_and_wait(post_id: int, *, wait: bool = True) -> str | None:
    """Envia o post ao canal configurado e (opcionalmente) aguarda a decisão.

    Retorna o status final quando `wait=True`; None quando `wait=False`.
    A decisão pode vir deste processo (cliques nos botões) ou de um daemon
    `bot` em execução — o status é acompanhado pelo banco.
    """
    settings = get_settings()
    _require_discord_config(settings)
    channel_id = settings.discord_channel_id
    assert channel_id is not None  # garantido por _require_discord_config

    status = _current_status(post_id)
    if status is None:
        raise DiscordError(f"Post #{post_id} não encontrado no banco.")
    if status != STATUS_PENDING:
        raise DiscordError(f"Post #{post_id} já está '{status}'.")

    bot = LinkedInDailyBot()
    sent = asyncio.Event()
    failure: dict[str, Exception] = {}

    @bot.event
    async def on_ready() -> None:
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            if not isinstance(channel, discord.abc.Messageable):
                raise DiscordError(f"Canal {channel_id} não aceita mensagens.")
            with get_session_factory()() as session:
                post = get_post(session, post_id)
                if post is None or post.discord_message_id:
                    raise DiscordError(f"Post #{post_id} indisponível ou já enviado.")
                message = await channel.send(
                    embed=build_approval_embed(post), view=ApprovalView()
                )
                post.discord_message_id = str(message.id)
                session.commit()
            logger.info("Mensagem enviada: %s", message.jump_url)
        except Exception as exc:  # propagado ao chamador após o ready
            failure["error"] = _explain_channel_failure(exc, channel_id)
        finally:
            sent.set()

    start_task = asyncio.create_task(bot.start(settings.discord_bot_token))
    try:
        ready_task = asyncio.create_task(sent.wait())
        done, _ = await asyncio.wait(
            {start_task, ready_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if start_task in done:
            error = start_task.exception()
            raise DiscordError(f"Falha na conexão com o Discord: {error}") from error
        ready_task.cancel()
        if failure:
            raise DiscordError(f"Falha ao enviar a mensagem: {failure['error']}") from failure["error"]

        if not wait:
            return None

        # Acompanha a decisão pelo banco (deste processo ou de um daemon `bot`).
        while True:
            await asyncio.sleep(POLL_SECONDS)
            status = _current_status(post_id)
            if status != STATUS_PENDING:
                return status
    finally:
        if not bot.is_closed():
            await bot.close()
        try:
            await start_task
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # erro de conexão já reportado acima
            logger.debug("Conexão encerrada: %s", exc)


async def refresh_message(post_id: int) -> bool:
    """Atualiza a mensagem do Discord de um post já publicado/alterado.

    Usado após `publish --post-id N` para que a mensagem original reflita o
    resultado real (badge "Publicado no LinkedIn" + URL). Conecta um cliente
    único, busca a mensagem pelo id vinculado no banco e a reescreve.
    """
    settings = get_settings()
    _require_discord_config(settings)
    channel_id = settings.discord_channel_id
    assert channel_id is not None

    with get_session_factory()() as session:
        post = get_post(session, post_id)
    if post is None or not post.discord_message_id:
        return False

    bot = LinkedInDailyBot()
    sent = asyncio.Event()
    failure: dict[str, Exception] = {}

    @bot.event
    async def on_ready() -> None:
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            if not isinstance(channel, discord.abc.Messageable):
                raise DiscordError(f"Canal {channel_id} não aceita mensagens.")
            message = await channel.fetch_message(int(post.discord_message_id))
            await message.edit(embed=build_approval_embed(post), view=ApprovalView(disabled=True))
            logger.info("Mensagem do post %s atualizada no Discord.", post_id)
        except Exception as exc:
            failure["error"] = _explain_channel_failure(exc, channel_id)
        finally:
            sent.set()

    start_task = asyncio.create_task(bot.start(settings.discord_bot_token))
    try:
        ready_task = asyncio.create_task(sent.wait())
        done, _ = await asyncio.wait(
            {start_task, ready_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if start_task in done:
            error = start_task.exception()
            raise DiscordError(f"Falha na conexão com o Discord: {error}") from error
        ready_task.cancel()
        if failure:
            raise failure["error"]
        return True
    finally:
        if not bot.is_closed():
            await bot.close()
        try:
            await start_task
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("Conexão encerrada: %s", exc)


def run_bot() -> None:
    """Inicia o bot em modo daemon: processa os cliques dos botões."""
    settings = get_settings()
    _require_discord_config(settings)

    bot = LinkedInDailyBot()

    @bot.event
    async def on_ready() -> None:
        user = str(bot.user) if bot.user else "?"
        print(f"Bot conectado como {user}. Aguardando decisões nos botões (Ctrl+C encerra).")

    try:
        bot.run(settings.discord_bot_token)
    except discord.LoginFailure as exc:
        raise DiscordError("DISCORD_BOT_TOKEN inválido.") from exc
    except KeyboardInterrupt:
        pass
