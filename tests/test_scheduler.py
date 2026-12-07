"""Testes da rotina diária e do agendamento (app.scheduler) — sem rede."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

import app.scheduler as scheduler_module
from app.config import Settings
from app.content import GeneratedPost
from app.curator import CuratedTopic
from app.database import (
    create_db_engine,
    get_post,
    init_db,
    make_session_factory,
    save_generated_post,
)
from app.research import ResearchError, ResearchResult, ResearchSource
from tests.test_content import valid_post_data


@pytest.fixture()
def factory(tmp_path: Path) -> sessionmaker:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'scheduler.db'}")
    init_db(engine)
    return make_session_factory(engine)


def make_generated(topic_override: str | None = None, title: str | None = None) -> GeneratedPost:
    data = dict(valid_post_data())
    if topic_override is not None:
        data["topic"] = topic_override
    if title is not None:
        data["title"] = title
    return GeneratedPost.model_validate(data)


def save_old_post(session, **overrides: object) -> int:
    """Salva um post criado ontem (para não ativar a guarda do ciclo de hoje)."""
    record = save_generated_post(session, make_generated(**overrides))
    record.created_at = datetime.now(timezone.utc) - timedelta(days=1)
    session.commit()
    return record.id


def never_called(*args: object, **kwargs: object) -> object:
    raise AssertionError("função não deveria ser chamada")


def silence(_message: str) -> None:
    pass


def chosen_topic(topic: str = "Tema A") -> CuratedTopic:
    return CuratedTopic(
        topic=topic,
        category="Backend Engineering",
        justification="Fonte oficial recente com bom potencial educativo.",
        summary="Fatos verificáveis sobre o tema, opiniões rotuladas.",
        relevance_score=8.0,
        is_timeless=False,
    )


def fake_research(count: int = 2) -> ResearchResult:
    return ResearchResult(
        sources=[
            ResearchSource(
                title=f"Fonte {index}",
                url=f"https://exemplo.com/{index}",
                summary="Resumo técnico.",
                category="Backend Engineering",
            )
            for index in range(1, count + 1)
        ],
        errors=[],
        queries_run=9,
    )


# ---------------------------------------------------------------------------
# Fluxo completo e etapas
# ---------------------------------------------------------------------------


def test_pipeline_full_flow_persists_records_and_sends(
    factory: sessionmaker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler_module, "RECENT_POSTS_FILE", tmp_path / "recent.json")
    send_calls: list[tuple[int, bool]] = []

    def curate_fn(result: object, recent: object) -> CuratedTopic:
        assert isinstance(recent, list)
        return chosen_topic()

    def generate_fn(topic: str) -> GeneratedPost:
        assert topic == "Tema A"
        return make_generated(topic_override="Tema A")

    def send_fn(post_id: int, *, wait: bool) -> str:
        send_calls.append((post_id, wait))
        return "approved"

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=curate_fn,
        generate_fn=generate_fn,
        send_fn=send_fn,
        wait=True,
        show_post=False,
        log=silence,
    )

    assert outcome == "decided:1:approved"
    assert send_calls == [(1, True)]
    with factory() as session:
        post = get_post(session, 1)
        assert post.status == "pending"  # decisão simulada não altera o banco
        assert post.topic == "Tema A"
        assert post.relevance_score == 8.0
    history = json.loads((tmp_path / "recent.json").read_text(encoding="utf-8"))
    assert history[0]["topic"] == "Tema A"  # histórico registrado após persistir


def test_pipeline_records_history_only_after_persist(
    factory: sessionmaker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se a persistência falhar, o histórico não deve registrar tema fantasma."""
    history_path = tmp_path / "recent.json"
    monkeypatch.setattr(scheduler_module, "RECENT_POSTS_FILE", history_path)

    class BrokenSession:
        def __init__(self) -> None:
            pass

        def __enter__(self) -> "BrokenSession":
            raise RuntimeError("banco indisponível")

        def __exit__(self, *args: object) -> None:
            return None

    with pytest.raises(RuntimeError):
        scheduler_module.run_daily_pipeline(
            session_factory=BrokenSession,  # type: ignore[arg-type]
            research_fn=lambda: fake_research(),
            curate_fn=lambda result, recent: chosen_topic(),
            generate_fn=lambda topic: make_generated(topic_override="Tema A"),
            send_fn=never_called,
            show_post=False,
            log=silence,
        )

    assert not history_path.exists()  # nada foi registrado


def test_pipeline_research_failure(factory: sessionmaker) -> None:
    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: (_ for _ in ()).throw(ResearchError("sem rede")),
        curate_fn=never_called,
        generate_fn=never_called,
        send_fn=never_called,
        show_post=False,
        log=silence,
    )

    assert outcome == "failed:research"
    with factory() as session:
        assert session.query(scheduler_module.Post).count() == 0


def test_pipeline_curation_failure(factory: sessionmaker) -> None:
    from app.curator import CurationError

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=lambda result, recent: (_ for _ in ()).throw(CurationError("sem tokens")),
        generate_fn=never_called,
        send_fn=never_called,
        show_post=False,
        log=silence,
    )

    assert outcome == "failed:curate"


def test_pipeline_generation_failure(factory: sessionmaker) -> None:
    from app.agent import PostGenerationError

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=lambda result, recent: chosen_topic(),
        generate_fn=lambda topic: (_ for _ in ()).throw(PostGenerationError("modelo indisponível")),
        send_fn=never_called,
        show_post=False,
        log=silence,
    )

    assert outcome == "failed:generate"
    with factory() as session:
        assert session.query(scheduler_module.Post).count() == 0


def test_pipeline_review_rejects_invalid_content(factory: sessionmaker) -> None:
    def generate_broken(topic: str) -> GeneratedPost:
        post = make_generated(topic_override="Tema A")
        return post.model_copy(update={"body": ""})  # inválido, sem validação

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=lambda result, recent: chosen_topic(),
        generate_fn=generate_broken,
        send_fn=never_called,
        show_post=False,
        log=silence,
    )

    assert outcome == "failed:review"
    with factory() as session:
        assert session.query(scheduler_module.Post).count() == 0


def test_review_post_revalidates_schema() -> None:
    post = make_generated()
    assert scheduler_module.review_post(post) == post

    broken = post.model_copy(update={"body": ""})
    with pytest.raises(ValidationError):
        scheduler_module.review_post(broken)


def test_review_post_normalizes_literal_newlines() -> None:
    """`\n` literais (texto) devem virar quebras de linha reais."""
    post = make_generated()
    broken = post.model_copy(
        update={"body": "Parágrafo um.\\n\\nParágrafo dois com detalhes técnicos suficientes."}
    )

    fixed = scheduler_module.review_post(broken)

    assert fixed.body == "Parágrafo um.\n\nParágrafo dois com detalhes técnicos suficientes."
    assert "\\" not in fixed.body


# ---------------------------------------------------------------------------
# Duplicidade: um post por ciclo e conteúdo repetido
# ---------------------------------------------------------------------------


def test_pipeline_skips_when_post_already_sent_today(factory: sessionmaker) -> None:
    with factory() as session:
        save_generated_post(session, make_generated())  # criado agora (hoje)

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=never_called,  # não deve nem pesquisar
        curate_fn=never_called,
        generate_fn=never_called,
        send_fn=never_called,
        show_post=False,
        log=silence,
    )

    assert outcome == "skipped"


def test_pipeline_force_overrides_cycle_guard(factory: sessionmaker) -> None:
    """--force ignora a guarda de ciclo, mas mantém o restante do fluxo."""
    with factory() as session:
        save_generated_post(session, make_generated(title="Post de hoje"))  # já há post hoje

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=lambda result, recent: chosen_topic(),
        generate_fn=lambda topic: make_generated(topic_override="Tema A", title="Título novo"),
        send_fn=lambda post_id, *, wait: None,
        force=True,
        show_post=False,
        log=silence,
    )

    assert outcome == "sent:2"


def test_pipeline_runs_again_next_day(factory: sessionmaker) -> None:
    with factory() as session:
        save_old_post(session)  # post de ontem (id=1) não bloqueia hoje

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=lambda result, recent: chosen_topic(),
        generate_fn=lambda topic: make_generated(topic_override="Tema A", title="Título novo"),
        send_fn=lambda post_id, *, wait: None,
        show_post=False,
        log=silence,
    )

    assert outcome == "sent:2"  # o novo post do dia tem id=2 (id=1 é o de ontem)


def test_pipeline_refuses_repeated_content(
    factory: sessionmaker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler_module, "RECENT_POSTS_FILE", tmp_path / "recent.json")
    with factory() as session:
        save_old_post(session)  # título que será repetido

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=lambda result, recent: chosen_topic(),
        generate_fn=lambda topic: make_generated(topic_override="Tema A"),  # mesmo título
        send_fn=never_called,
        show_post=False,
        log=silence,
    )

    assert outcome == "repeated"
    with factory() as session:
        assert session.query(scheduler_module.Post).count() == 1


def test_pipeline_feeds_diversity_from_db_and_history(
    factory: sessionmaker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    history_path = tmp_path / "recent.json"
    history_path.write_text(json.dumps([{"topic": "Tema do JSON"}]), encoding="utf-8")
    monkeypatch.setattr(scheduler_module, "RECENT_POSTS_FILE", history_path)

    with factory() as session:
        save_old_post(session, topic_override="Tema do Banco", title="Título distinto do banco")

    captured: dict[str, list[str]] = {}

    def curate_fn(result: object, recent: object) -> CuratedTopic:
        captured["recent"] = list(recent)  # type: ignore[arg-type]
        return chosen_topic("Tema inédito")

    outcome = scheduler_module.run_daily_pipeline(
        session_factory=factory,
        research_fn=lambda: fake_research(),
        curate_fn=curate_fn,
        generate_fn=lambda topic: make_generated(topic_override="Tema inédito"),
        send_fn=lambda post_id, *, wait: None,
        show_post=False,
        log=silence,
    )

    assert outcome == "sent:2"  # novo post = id 2 (id 1 é o post pré-existente)
    assert "Tema do Banco" in captured["recent"]
    assert "Tema do JSON" in captured["recent"]


def test_has_post_today_respects_timezone_boundary(tmp_path: Path) -> None:
    settings = Settings(timezone="America/Sao_Paulo")
    tz = ZoneInfo("America/Sao_Paulo")
    start_utc = (
        datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    )

    def factory_for(name: str) -> sessionmaker:
        engine = create_db_engine(f"sqlite:///{tmp_path / name}")
        init_db(engine)
        return make_session_factory(engine)

    # post 1h depois do início do dia local → é de hoje
    today_factory = factory_for("hoje.db")
    with today_factory() as session:
        record = save_generated_post(session, make_generated())
        record.created_at = start_utc + timedelta(hours=1)
        session.commit()
    with today_factory() as session:
        assert scheduler_module._has_post_today(session, settings) is True

    # post 1h antes do início do dia local → é do dia anterior
    yesterday_factory = factory_for("ontem.db")
    with yesterday_factory() as session:
        record = save_generated_post(session, make_generated())
        record.created_at = start_utc - timedelta(hours=1)
        session.commit()
    with yesterday_factory() as session:
        assert scheduler_module._has_post_today(session, settings) is False


# ---------------------------------------------------------------------------
# Agendador (timezone, trigger, job)
# ---------------------------------------------------------------------------


def test_cron_trigger_uses_configured_timezone_and_hour() -> None:
    trigger = scheduler_module.build_cron_trigger(Settings())

    assert "hour='7'" in str(trigger)
    assert "minute='0'" in str(trigger)
    assert trigger.timezone == ZoneInfo("America/Sao_Paulo")

    custom = scheduler_module.build_cron_trigger(
        Settings.from_env({"POST_HOUR": "9", "POST_MINUTE": "30", "TIMEZONE": "UTC"})
    )
    assert "hour='9'" in str(custom)
    assert "minute='30'" in str(custom)
    assert custom.timezone == ZoneInfo("UTC")


def test_build_scheduler_registers_single_daily_job() -> None:
    job_scheduler = scheduler_module.build_scheduler(Settings())

    jobs = job_scheduler.get_jobs()
    assert len(jobs) == 1
    assert jobs[0].id == "linkedin-daily-post"
    assert "hour='7'" in str(jobs[0].trigger)
