"""Testes do bot de aprovação (app.discord_bot) — sem gateway real."""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest
from sqlalchemy.orm import sessionmaker

import app.discord_bot as discord_bot_module
from app.database import create_db_engine, get_post, init_db, make_session_factory
from app.discord_bot import (
    APPROVE_CUSTOM_ID,
    REJECT_CUSTOM_ID,
    ApprovalView,
    build_approval_embed,
    handle_decision_interaction,
    apply_decision,
)
from app.models import (
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    Post,
)

APPROVED_USER = 4242
OTHER_USER = 1111


def make_factory(db_path: Path) -> sessionmaker:
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(engine)
    return make_session_factory(engine)


@pytest.fixture()
def factory(tmp_path: Path) -> sessionmaker:
    return make_factory(tmp_path / "discord.db")


@pytest.fixture()
def registered_factory(monkeypatch: pytest.MonkeyPatch, factory: sessionmaker) -> sessionmaker:
    """Ativa a factory nos fluxos que a resolvem globalmente."""
    monkeypatch.setattr(discord_bot_module, "_session_factory", factory)
    monkeypatch.setattr(
        discord_bot_module,
        "get_settings",
        lambda: discord_bot_module.Settings(discord_approved_user_id=APPROVED_USER),
    )
    return factory


def add_post(
    factory: sessionmaker,
    message_id: str = "111",
    status: str = STATUS_PENDING,
) -> int:
    with factory() as session:
        post = Post(
            title="Título do post",
            category="Backend Engineering",
            topic="Tema do dia",
            justification="Motivo da escolha bem justificado.",
            summary="Resumo da descoberta.",
            hook="Hook do post aqui",
            body="Corpo do post com detalhes técnicos suficientes para a validação.",
            conclusion="Conclusão fechando a ideia.",
            discussion_question="Qual sua experiência com isso?",
            hashtags=json.dumps(["backend", "python", "arquitetura"]),
            sources=json.dumps(["Doc oficial", "Livro de referência"]),
            status=status,
            discord_message_id=message_id,
            created_at=datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc),
        )
        session.add(post)
        session.commit()
        return post.id


# ---------------------------------------------------------------------------
# Decisões: permissões, aprovação, rejeição, duplicidade e persistência
# ---------------------------------------------------------------------------


def test_approve_by_authorized_user(registered_factory: sessionmaker) -> None:
    post_id = add_post(registered_factory, "111")

    outcome = apply_decision(
        "111", "approve", APPROVED_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )

    assert outcome.status == "approved"
    assert outcome.changed is True
    assert outcome.post_id == post_id
    with registered_factory() as session:
        post = get_post(session, post_id)
        assert post.status == STATUS_APPROVED
        assert post.published_at is not None  # publicação simulada registrada


def test_reject_by_authorized_user(registered_factory: sessionmaker) -> None:
    post_id = add_post(registered_factory, "222")

    outcome = apply_decision(
        "222", "reject", APPROVED_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )

    assert outcome.status == "rejected"
    assert outcome.changed is True
    with registered_factory() as session:
        post = get_post(session, post_id)
        assert post.status == STATUS_REJECTED
        assert post.published_at is None  # rejeitado não publica


def test_unauthorized_user_cannot_decide(registered_factory: sessionmaker) -> None:
    post_id = add_post(registered_factory, "333")

    outcome = apply_decision(
        "333", "approve", OTHER_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )

    assert outcome.status == "unauthorized"
    assert outcome.changed is False
    with registered_factory() as session:
        assert get_post(session, post_id).status == STATUS_PENDING  # nada muda


def test_unconfigured_approver_denies_everyone(
    monkeypatch: pytest.MonkeyPatch, factory: sessionmaker
) -> None:
    monkeypatch.setattr(discord_bot_module, "_session_factory", factory)
    monkeypatch.setattr(
        discord_bot_module, "get_settings", lambda: discord_bot_module.Settings()
    )
    post_id = add_post(factory, "444")

    outcome = apply_decision(
        "444", "approve", APPROVED_USER, session_factory=factory, approved_user_id=None
    )

    assert outcome.status == "unauthorized"
    with factory() as session:
        assert get_post(session, post_id).status == STATUS_PENDING


# ---------------------------------------------------------------------------
# Aprovação em modo live: publicação real via API oficial do LinkedIn
# ---------------------------------------------------------------------------


def live_settings() -> discord_bot_module.Settings:
    return discord_bot_module.Settings(
        discord_approved_user_id=APPROVED_USER,
        publication_mode="live",
        linkedin_access_token="LIAT_test",
        linkedin_author_urn="urn:li:person:9",
    )


def test_apply_decision_live_publishes_to_linkedin(
    monkeypatch: pytest.MonkeyPatch, factory: sessionmaker
) -> None:
    monkeypatch.setattr(discord_bot_module, "_session_factory", factory)
    monkeypatch.setattr(discord_bot_module, "get_settings", live_settings)
    def fake_publish(post: object, **kwargs: object) -> SimpleNamespace:
        assert post.status == STATUS_APPROVED
        return SimpleNamespace(urn="urn:li:share:42")

    monkeypatch.setattr(discord_bot_module.linkedin, "publish_post", fake_publish)
    post_id = add_post(factory, "111")

    outcome = apply_decision(
        "111", "approve", APPROVED_USER, session_factory=factory
    )

    assert outcome.changed is True
    assert "publicado no LinkedIn" in outcome.message
    with factory() as session:
        post = get_post(session, post_id)
        assert post.status == STATUS_APPROVED
        assert post.approved_by == APPROVED_USER
        assert post.linkedin_urn == "urn:li:share:42"
        assert post.published_at is not None


def test_apply_decision_live_publication_failure_keeps_approved(
    monkeypatch: pytest.MonkeyPatch, factory: sessionmaker
) -> None:
    from app.linkedin import LinkedInError

    monkeypatch.setattr(discord_bot_module, "_session_factory", factory)
    monkeypatch.setattr(discord_bot_module, "get_settings", live_settings)

    def failing_publish(post: object, **kwargs: object) -> object:
        raise LinkedInError("Autenticação recusada (401)")

    monkeypatch.setattr(discord_bot_module.linkedin, "publish_post", failing_publish)
    post_id = add_post(factory, "222")

    outcome = apply_decision(
        "222", "approve", APPROVED_USER, session_factory=factory
    )

    assert outcome.changed is True
    assert "FALHOU" in outcome.message
    with factory() as session:
        post = get_post(session, post_id)
        assert post.status == STATUS_APPROVED  # aprovação persistida
        assert post.published_at is None  # publicação não executada
        assert post.linkedin_urn is None


def test_duplicate_approval_is_ignored(registered_factory: sessionmaker) -> None:
    post_id = add_post(registered_factory, "555")

    first = apply_decision(
        "555", "approve", APPROVED_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )
    second = apply_decision(
        "555", "approve", APPROVED_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )

    assert first.changed is True
    assert second.status == "already_finalized"
    assert second.changed is False
    with registered_factory() as session:
        post = get_post(session, post_id)
        assert post.status == STATUS_APPROVED
        assert post.published_at is not None  # primeira marcação preservada


def test_interaction_after_rejection_is_ignored(registered_factory: sessionmaker) -> None:
    post_id = add_post(registered_factory, "666")

    apply_decision(
        "666", "reject", APPROVED_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )
    second = apply_decision(
        "666", "approve", APPROVED_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )

    assert second.status == "already_finalized"
    with registered_factory() as session:
        assert get_post(session, post_id).status == STATUS_REJECTED


def test_unknown_message_is_orphan(registered_factory: sessionmaker) -> None:
    outcome = apply_decision(
        "999999", "approve", APPROVED_USER,
        session_factory=registered_factory, approved_user_id=APPROVED_USER,
    )

    assert outcome.status == "post_not_found"
    assert outcome.changed is False


def test_pending_post_survives_restart(tmp_path: object) -> None:
    """Posts pendentes devem continuar decidíveis após reiniciar a aplicação."""
    from pathlib import Path

    db_path = Path(tmp_path) / "restart.db"  # type: ignore[arg-type]
    first = make_factory(db_path)
    post_id = add_post(first, "111")

    second = make_factory(db_path)  # nova execução sobre o mesmo banco
    with second() as session:
        loaded = get_post(session, post_id)
        assert loaded is not None
        assert loaded.status == STATUS_PENDING

    outcome = apply_decision(
        "111", "approve", APPROVED_USER, session_factory=second, approved_user_id=APPROVED_USER
    )

    assert outcome.status == "approved"
    with second() as session:
        assert get_post(session, post_id).status == STATUS_APPROVED


def test_invalid_decision_raises(registered_factory: sessionmaker) -> None:
    with pytest.raises(ValueError, match="inválida"):
        apply_decision(
            "111", "publish", APPROVED_USER,
            session_factory=registered_factory, approved_user_id=APPROVED_USER,
        )


# ---------------------------------------------------------------------------
# Mensagens de erro acionáveis no envio
# ---------------------------------------------------------------------------


def test_channel_error_hint_for_guild_id_confusion() -> None:
    """404 Unknown Channel deve sugerir conferir o ID de canal vs. servidor."""
    from app.discord_bot import DiscordError, _explain_channel_failure

    exc = RuntimeError("404 Not Found (error code: 10003): Unknown Channel")

    explained = _explain_channel_failure(exc, 123)

    assert isinstance(explained, DiscordError)
    assert "Copiar ID do canal" in str(explained)
    assert "não o ID do servidor" in str(explained)


def test_channel_error_hint_for_missing_permissions() -> None:
    from app.discord_bot import DiscordError, _explain_channel_failure

    exc = RuntimeError("403 Forbidden (error code: 50001): Missing Access")

    explained = _explain_channel_failure(exc, 123)

    assert isinstance(explained, DiscordError)
    assert "Send Messages" in str(explained)


def test_channel_error_passthrough_for_unknown_errors() -> None:
    from app.discord_bot import _explain_channel_failure

    exc = RuntimeError("algo inesperado")

    assert _explain_channel_failure(exc, 123) is exc  # erro fora do padrão segue como está


# ---------------------------------------------------------------------------
# Mensagem (embed) e view
# ---------------------------------------------------------------------------


def sample_post(status: str = STATUS_PENDING) -> Post:
    return Post(
        title="Título do post",
        category="Backend Engineering",
        topic="Tema do dia",
        justification="Motivo da escolha bem justificado.",
        summary="Resumo da descoberta.",
        hook="Hook do post aqui",
        body="Corpo do post com detalhes técnicos.",
        conclusion="Conclusão fechando a ideia.",
        discussion_question="Qual sua experiência com isso?",
        hashtags=json.dumps(["backend", "python", "arquitetura"]),
        sources=json.dumps(["Doc oficial", "Livro de referência"]),
        status=status,
        created_at=datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc),
    )


def test_build_approval_embed_contains_message_requirements() -> None:
    post = sample_post()

    embed = build_approval_embed(post)

    field_names = {field_.name for field_ in embed.fields}
    assert {"Categoria", "Tema", "Data de geração", "Motivo da escolha", "Hashtags", "Fontes consultadas"} <= field_names
    assert embed.description == post.full_text  # texto exato da publicação
    assert "Post #" in embed.footer.text
    assert "Aguardando" in embed.footer.text


def test_build_approval_embed_reflects_status() -> None:
    approved = build_approval_embed(sample_post(STATUS_APPROVED))
    rejected = build_approval_embed(sample_post(STATUS_REJECTED))

    assert "Aprovado" in approved.footer.text
    assert approved.colour == discord.Color.green()
    assert "Rejeitado" in rejected.footer.text
    assert rejected.colour == discord.Color.red()


def test_build_approval_embed_distinguishes_publication_states() -> None:
    from datetime import timezone as _tz

    approved = sample_post(STATUS_APPROVED)

    mock_badge = build_approval_embed(approved, publication_mode="mock")
    live_badge = build_approval_embed(approved, publication_mode="live")
    assert "publicação simulada (mock)" in mock_badge.footer.text
    assert "aguardando publicação real" in live_badge.footer.text

    published = sample_post(STATUS_APPROVED)
    published.published_at = datetime(2026, 12, 2, 1, 0, tzinfo=_tz.utc)
    published.linkedin_urn = "urn:li:share:42"
    published_embed = build_approval_embed(published, publication_mode="live")

    assert "Publicado no LinkedIn" in published_embed.footer.text
    linkedin_fields = [f for f in published_embed.fields if f.name == "LinkedIn"]
    assert linkedin_fields and "linkedin.com/feed/update/urn:li:share:42" in linkedin_fields[0].value


def test_approval_view_has_persistent_buttons() -> None:
    view = ApprovalView()

    buttons = [child for child in view.children if isinstance(child, discord.ui.Button)]
    assert [button.custom_id for button in buttons] == [APPROVE_CUSTOM_ID, REJECT_CUSTOM_ID]
    assert view.timeout is None  # persistente
    assert all(not button.disabled for button in buttons)


def test_approval_view_disabled() -> None:
    view = ApprovalView(disabled=True)

    assert all(child.disabled for child in view.children)


# ---------------------------------------------------------------------------
# Interações (handler com interações falsas)
# ---------------------------------------------------------------------------


@dataclass
class FakeResponse:
    deferred: bool = False

    async def defer(self, ephemeral: bool = False) -> None:
        self.deferred = True


@dataclass
class FakeFollowup:
    sent: list = field(default_factory=list)

    async def send(self, content: str, ephemeral: bool = False) -> None:
        self.sent.append((content, ephemeral))


@dataclass
class FakeMessage:
    id: int
    edits: list = field(default_factory=list)

    async def edit(self, **kwargs: object) -> None:
        self.edits.append(kwargs)


def make_interaction(message_id: int, user_id: int) -> SimpleNamespace:
    return SimpleNamespace(
        message=FakeMessage(message_id),
        user=SimpleNamespace(id=user_id),
        response=FakeResponse(),
        followup=FakeFollowup(),
    )


def test_handle_decision_approved_flow(registered_factory: sessionmaker) -> None:
    post_id = add_post(registered_factory, "111")
    interaction = make_interaction(111, APPROVED_USER)

    asyncio.run(discord_bot_module.handle_decision_interaction(interaction, "approve"))

    assert interaction.response.deferred
    assert any("aprovado" in content for content, _ in interaction.followup.sent)
    assert len(interaction.message.edits) == 1  # mensagem atualizada
    edit = interaction.message.edits[0]
    assert "Aprovado" in edit["embed"].footer.text
    assert all(button.disabled for button in edit["view"].children)
    with registered_factory() as session:
        assert get_post(session, post_id).status == STATUS_APPROVED


def test_handle_decision_unauthorized_flow(registered_factory: sessionmaker) -> None:
    post_id = add_post(registered_factory, "777")
    interaction = make_interaction(777, OTHER_USER)

    asyncio.run(discord_bot_module.handle_decision_interaction(interaction, "approve"))

    assert any("Somente" in content for content, _ in interaction.followup.sent)
    assert interaction.message.edits == []  # mensagem permanece como está
    with registered_factory() as session:
        assert get_post(session, post_id).status == STATUS_PENDING


def test_handle_decision_unknown_post(registered_factory: sessionmaker) -> None:
    interaction = make_interaction(888888, APPROVED_USER)

    asyncio.run(discord_bot_module.handle_decision_interaction(interaction, "reject"))

    assert any("não corresponde" in content for content, _ in interaction.followup.sent)
    assert interaction.message.edits == []


def test_handle_decision_expired_interaction_is_ignored(
    registered_factory: sessionmaker,
) -> None:
    class FakeHTTPException(discord.HTTPException):
        def __init__(self) -> None:
            pass  # simula erro HTTP sem inicializar a base

    class ExplodingResponse:
        async def defer(self, ephemeral: bool = False) -> None:
            raise FakeHTTPException()

    interaction = make_interaction(111, APPROVED_USER)
    interaction.response = ExplodingResponse()

    asyncio.run(discord_bot_module.handle_decision_interaction(interaction, "approve"))

    assert interaction.followup.sent == []  # interação expirada: resposta silenciosa
