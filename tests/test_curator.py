"""Testes da curadoria (app.curator) — sem chamadas reais à API."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from pydantic_ai import Agent as PydanticAIAgent

import app.curator as curator_module
from app.curator import (
    MIN_RELEVANCE_SCORE,
    TIMELESS_TOPICS,
    CurationError,
    CuratedTopic,
    CuratorDecision,
    build_curator_agent,
    build_curator_prompt,
    curate,
    render_findings,
    suggest_timeless,
)
from app.config import Settings
from app.research import ResearchResult, ResearchSource
from tests.test_agent import FakeAgent


def sample_result() -> ResearchResult:
    """Resultado de pesquisa de referência para os testes."""
    return ResearchResult(
        sources=[
            ResearchSource(
                title="OpenAI anuncia novo recurso de agentes",
                url="https://openai.com/news/agentes",
                summary="A empresa anunciou melhorias na execução de ferramentas.",
                published_date="2026-11-30",
                category="Inteligência Artificial",
            ),
            ResearchSource(
                title="Novo framework open source de RAG",
                url="https://github.com/exemplo/rag/releases",
                summary="Comunidade lança framework com índice vetorial embutido.",
                published_date=None,
                category="LLMs, RAG e agentes",
            ),
            ResearchSource(
                title="Opinion: RAG está morto?",
                url="https://blog.exemplo.com/opinion/rag",
                summary="Um ponto de vista pessoal sobre o futuro de RAG.",
                published_date="2026-11-28",
                category="Arquitetura e System Design",
                is_opinion=True,
            ),
        ],
        errors=[],
        queries_run=9,
    )


def sample_decision(**overrides: object) -> CuratorDecision:
    data = {
        "topic": "Novo recurso de agentes da OpenAI muda o dia a dia de quem constrói bots",
        "category": "Inteligência Artificial",
        "justification": "Novidade recente publicada em fonte oficial, com alto potencial educativo.",
        "summary": "A OpenAI anunciou o recurso no blog oficial; a postagem do blog X é opinião.",
        "source_indexes": [1],
        "relevance_score": 8.5,
    }
    data.update(overrides)
    return CuratorDecision.model_validate(data)


# ---------------------------------------------------------------------------
# Prompt e formatação das fontes
# ---------------------------------------------------------------------------


def test_build_curator_prompt_includes_findings_and_recent() -> None:
    prompt = build_curator_prompt(sample_result(), ["Cache: quando acelera"])

    assert "[1]" in prompt and "[3]" in prompt
    assert "openai.com" in prompt
    assert "tipo: opinião" in prompt  # fatos e opiniões diferenciados
    assert "Cache: quando acelera" in prompt
    assert "(nenhum registro)" not in prompt


def test_build_curator_prompt_without_recent_topics() -> None:
    prompt = build_curator_prompt(sample_result(), [])

    assert "(nenhum registro)" in prompt


def test_render_findings_empty_result() -> None:
    empty = ResearchResult(sources=[], errors=[], queries_run=9)

    assert render_findings(empty) == "(nenhuma fonte coletada)"


# ---------------------------------------------------------------------------
# Seleção de assuntos
# ---------------------------------------------------------------------------


def test_curate_selects_topic_from_findings() -> None:
    decision = sample_decision(source_indexes=[2, 1])
    fake = FakeAgent(output=decision)

    topic = curate(sample_result(), ["Tema antigo"], agent=fake)

    assert topic.topic == decision.topic
    assert topic.category == "Inteligência Artificial"
    assert topic.justification == decision.justification
    assert topic.summary == decision.summary
    assert topic.relevance_score == 8.5
    assert topic.is_timeless is False
    # fontes resolvidas na ordem citada pelo modelo
    assert [source.url for source in topic.sources] == [
        "https://github.com/exemplo/rag/releases",
        "https://openai.com/news/agentes",
    ]
    assert topic.sources[0].domain == "github.com"
    assert topic.sources[0].published_date is None
    assert fake.received_prompt is not None
    assert "[2]" in fake.received_prompt


def test_curate_timeless_when_no_sources() -> None:
    fake = FakeAgent()
    empty = ResearchResult(sources=[], errors=[], queries_run=9)

    topic = curate(empty, agent=fake)

    assert topic.is_timeless is True
    assert topic.topic in {candidate.topic for candidate in TIMELESS_TOPICS}
    assert topic.references
    assert topic.sources == []
    assert fake.received_prompt is None  # agente nem é chamado


def test_curate_low_score_falls_back_to_timeless() -> None:
    fake = FakeAgent(output=sample_decision(relevance_score=MIN_RELEVANCE_SCORE - 1))

    topic = curate(sample_result(), agent=fake)

    assert topic.is_timeless is True
    assert topic.sources == []


# ---------------------------------------------------------------------------
# Diversidade editorial
# ---------------------------------------------------------------------------


def test_timeless_fallback_avoids_recent_topics() -> None:
    first = TIMELESS_TOPICS[0].topic

    topic = suggest_timeless([first])

    assert topic.topic == TIMELESS_TOPICS[1].topic


def test_timeless_fallback_all_recent_picks_first() -> None:
    recent = [candidate.topic for candidate in TIMELESS_TOPICS]

    topic = suggest_timeless(recent)

    assert topic.topic == TIMELESS_TOPICS[0].topic


# ---------------------------------------------------------------------------
# Falhas do modelo e validações
# ---------------------------------------------------------------------------


def test_curate_rejects_invalid_source_indexes() -> None:
    fake = FakeAgent(output=sample_decision(source_indexes=[99]))

    with pytest.raises(CurationError, match="fonte"):
        curate(sample_result(), agent=fake)


def test_curate_wraps_model_failure() -> None:
    fake = FakeAgent(error=RuntimeError("API caiu"))

    with pytest.raises(CurationError, match="API caiu"):
        curate(sample_result(), agent=fake)


# ---------------------------------------------------------------------------
# Limite de tokens do modelo (413/TPM): orçamento + retry com prompt reduzido
# ---------------------------------------------------------------------------

TOKEN_LIMIT_ERROR = RuntimeError(
    "status_code: 413, body: {'error': {'message': 'Request too large for model ... "
    "on tokens per minute (TPM): Limit 8000, Requested 8065', "
    "'type': 'tokens', 'code': 'rate_limit_exceeded'}}"
)


class FlakyCurator:
    """Agente falso com sequência programada de saídas/erros por chamada."""

    def __init__(self, sequence: list) -> None:
        self.sequence = sequence
        self.calls = 0
        self.prompts: list[str] = []

    def run_sync(self, prompt: str) -> SimpleNamespace:
        self.prompts.append(prompt)
        item = self.sequence[min(self.calls, len(self.sequence) - 1)]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(output=item)


def big_result(count: int = 60) -> ResearchResult:
    """Resultado de pesquisa com muitas fontes (estoura qualquer orçamento)."""
    return ResearchResult(
        sources=[
            ResearchSource(
                title=f"Fonte técnica {index}",
                url=f"https://exemplo.com/fonte-{index}",
                summary="Resumo da novidade técnica com detalhes. " * 8,
                category="Backend Engineering",
            )
            for index in range(1, count + 1)
        ],
        errors=[],
        queries_run=9,
    )


def test_render_findings_respects_char_budget() -> None:
    text = render_findings(big_result(60), max_chars=3000)

    assert len(text) <= 3000 + 200  # margem para a linha de aviso
    assert "omitida" in text
    assert "[1]" in text  # numeração real preservada
    assert "[60]" not in text  # fontes além do orçamento ficam de fora


def test_curate_retries_with_reduced_budget_on_token_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(curator_module.time, "sleep", lambda seconds: None)
    decision = sample_decision(source_indexes=[1])
    flaky = FlakyCurator([TOKEN_LIMIT_ERROR, decision])

    topic = curate(big_result(), agent=flaky)

    assert topic.topic == decision.topic
    assert flaky.calls == 2
    assert len(flaky.prompts[1]) < len(flaky.prompts[0])  # segundo prompt é menor


def test_curate_gives_up_after_budgets_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(curator_module.time, "sleep", lambda seconds: None)
    flaky = FlakyCurator([TOKEN_LIMIT_ERROR])

    with pytest.raises(CurationError, match="Falha na chamada ao modelo"):
        curate(sample_result(), agent=flaky)

    assert flaky.calls == 3  # orçamento cheio, reduzido e mínimo


def test_curate_wraps_validation_error() -> None:
    with pytest.raises(ValidationError) as exc_info:
        CuratorDecision.model_validate({"topic": ""})
    fake = FakeAgent(error=exc_info.value)

    with pytest.raises(CurationError, match="fora do schema"):
        curate(sample_result(), agent=fake)


def test_curate_fails_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(curator_module, "get_settings", lambda: Settings(groq_api_key=""))

    with pytest.raises(CurationError, match="GROQ_API_KEY"):
        curate(sample_result())


def test_curator_decision_validates_fields() -> None:
    with pytest.raises(ValidationError):  # pontuação fora do intervalo
        sample_decision(relevance_score=15)
    with pytest.raises(ValidationError):  # categoria inválida
        sample_decision(category="Marketing")
    with pytest.raises(ValidationError):  # sem fontes citadas
        sample_decision(source_indexes=[])


def test_build_curator_agent_creates_pydantic_ai_agent() -> None:
    agent = build_curator_agent(Settings(groq_api_key="test-key"))

    assert isinstance(agent, PydanticAIAgent)


# ---------------------------------------------------------------------------
# Histórico editorial (diversidade entre execuções)
# ---------------------------------------------------------------------------


def test_recent_topics_sidecar_roundtrip(tmp_path: object) -> None:
    from pathlib import Path

    from app.main import load_recent_topics, record_recent_post

    path = Path(tmp_path) / "recent_posts.json"  # type: ignore[arg-type]

    assert load_recent_topics(path) == []

    record_recent_post("Tema A", "Backend Engineering", path)
    record_recent_post("Tema B", "Cloud Computing e DevOps", path)

    assert load_recent_topics(path) == ["Tema A", "Tema B"]


def test_recent_topics_sidecar_ignores_corrupted_file(tmp_path: object) -> None:
    from pathlib import Path

    from app.main import load_recent_topics

    path = Path(tmp_path) / "recent_posts.json"  # type: ignore[arg-type]
    path.write_text("{json quebrado", encoding="utf-8")

    assert load_recent_topics(path) == []
