"""Testes do agente de geração (app.agent) — sem chamadas reais à API."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from pydantic_ai import Agent as PydanticAIAgent

import app.agent as agent_module
from app.agent import (
    FALLBACK_TOPICS,
    PostGenerationError,
    build_agent,
    generate_post,
    load_prompt,
    pick_random_topic,
    render_content_prompt,
)
from app.config import Settings
from app.content import GeneratedPost
from tests.test_content import valid_post_data


class FakeAgent:
    """Agente falso: devolve um resultado fixo ou levanta um erro."""

    def __init__(self, output: object = None, error: Exception | None = None) -> None:
        self.output = output
        self.error = error
        self.received_prompt: str | None = None

    def run_sync(self, prompt: str) -> SimpleNamespace:
        self.received_prompt = prompt
        if self.error is not None:
            raise self.error
        return SimpleNamespace(output=self.output)


# ---------------------------------------------------------------------------
# Carregamento dos prompts
# ---------------------------------------------------------------------------


def test_load_prompt_system() -> None:
    """O system prompt deve existir e conter o cabeçalho esperado."""
    prompt = load_prompt(agent_module.SYSTEM_PROMPT_FILE)

    assert "# System Prompt" in prompt


def test_load_prompt_missing_file() -> None:
    """Arquivo inexistente deve falhar com erro claro."""
    with pytest.raises(FileNotFoundError, match="Prompt não encontrado"):
        load_prompt("prompt_inexistente.md")


def test_render_content_prompt_replaces_topic() -> None:
    """O placeholder {{TEMA}} deve ser substituído pelo tema informado."""
    prompt = render_content_prompt("kubernetes")

    assert "kubernetes" in prompt
    assert "{{TEMA}}" not in prompt


def test_render_content_prompt_strips_topic() -> None:
    """Espaços das bordas do tema devem ser removidos."""
    prompt = render_content_prompt("  microsserviços  ")

    assert "microsserviços" in prompt


# ---------------------------------------------------------------------------
# Geração de posts (agente injetado / mockado)
# ---------------------------------------------------------------------------


def test_generate_post_returns_validated_post() -> None:
    """O post gerado deve ser exatamente o output validado do agente."""
    post = GeneratedPost.model_validate(valid_post_data())
    fake = FakeAgent(output=post)

    result = generate_post("microsserviços", agent=fake)

    assert result is post
    assert fake.received_prompt is not None
    assert "microsserviços" in fake.received_prompt


def test_generate_post_rejects_blank_topic() -> None:
    """Tema vazio deve falhar antes de chamar o agente."""
    fake = FakeAgent()

    with pytest.raises(PostGenerationError, match="tema"):
        generate_post("   ", agent=fake)

    assert fake.received_prompt is None


def test_generate_post_wraps_model_failure() -> None:
    """Erros inesperados do modelo devem virar PostGenerationError."""
    fake = FakeAgent(error=RuntimeError("API indisponível"))

    with pytest.raises(PostGenerationError, match="API indisponível"):
        generate_post("kubernetes", agent=fake)


def test_generate_post_wraps_validation_error() -> None:
    """Falha de schema na saída do modelo deve virar PostGenerationError."""
    with pytest.raises(ValidationError) as exc_info:
        GeneratedPost.model_validate({"title": ""})
    fake = FakeAgent(error=exc_info.value)

    with pytest.raises(PostGenerationError, match="fora do schema"):
        generate_post("kubernetes", agent=fake)


def test_generate_post_rejects_unexpected_output_type() -> None:
    """Saída que não seja um GeneratedPost deve ser rejeitada."""
    fake = FakeAgent(output={"title": "não é um GeneratedPost"})

    with pytest.raises(PostGenerationError, match="inesperada"):
        generate_post("kubernetes", agent=fake)


def test_generate_post_fails_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sem GROQ_API_KEY, a geração deve falhar com mensagem clara."""
    monkeypatch.setattr(agent_module, "get_settings", lambda: Settings(groq_api_key=""))

    with pytest.raises(PostGenerationError, match="GROQ_API_KEY"):
        generate_post("kubernetes")


class SequenceAgent:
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


RATE_LIMIT_ERROR = RuntimeError(
    "status_code: 429, body: {'error': {'message': 'Rate limit reached for model ... "
    "on tokens per minute (TPM): Limit 8000, Used 5337, Requested 2665', "
    "'type': 'tokens', 'code': 'rate_limit_exceeded'}}"
)


def test_generate_post_retries_with_backoff_on_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Erros de TPM do Groq devem gerar backoff exponencial e nova tentativa."""
    delays: list[float] = []
    monkeypatch.setattr(agent_module.time, "sleep", lambda seconds: delays.append(seconds))
    post = GeneratedPost.model_validate(valid_post_data())
    flaky = SequenceAgent([RATE_LIMIT_ERROR, RATE_LIMIT_ERROR, post])

    result = generate_post("microsserviços", agent=flaky)

    assert result is post
    assert flaky.calls == 3  # duas falhas de TPM + sucesso
    assert delays == [5.0, 10.0]  # backoff exponencial (5s → 10s)


def test_generate_post_does_not_retry_other_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays: list[float] = []
    monkeypatch.setattr(agent_module.time, "sleep", lambda seconds: delays.append(seconds))
    flaky = SequenceAgent([RuntimeError("API indisponível")])

    with pytest.raises(PostGenerationError, match="API indisponível"):
        generate_post("kubernetes", agent=flaky)

    assert flaky.calls == 1  # erro não-TPM não gera backoff
    assert delays == []


# ---------------------------------------------------------------------------
# Configuração do agente e tema aleatório
# ---------------------------------------------------------------------------


def test_build_agent_creates_pydantic_ai_agent() -> None:
    """O agente padrão deve ser um Agent do PydanticAI com saída tipada."""
    settings = Settings(groq_api_key="test-key")

    agent = build_agent(settings)

    assert isinstance(agent, PydanticAIAgent)


def test_pick_random_topic_returns_known_topic() -> None:
    """O tema aleatório deve vir da lista de referência."""
    assert pick_random_topic() in FALLBACK_TOPICS
