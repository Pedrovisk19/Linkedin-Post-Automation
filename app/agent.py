"""Agente de IA (PydanticAI + Groq) — geração de posts educativos.

Fluxo:
1. Carrega os prompts de `prompts/system_prompt.md` e `prompts/content_prompt.md`.
2. Monta um `Agent` do PydanticAI (modelo Groq do `.env`) com o system prompt
   editorial + o contexto pessoal de `data/profile.md`.
3. Gera um `GeneratedPost` validado por Pydantic (com retries automáticos
   quando o modelo devolve algo fora do schema).

Execução manual:
    python -m app.main generate --topic "microsserviços"
    python -m app.main generate            # tema aleatório
"""

from __future__ import annotations

import logging
import random
import time
from pathlib import Path

from pydantic import ValidationError
from pydantic_ai import Agent
from pydantic_ai.models.groq import GroqModel
from pydantic_ai.providers.groq import GroqProvider
from pydantic_ai.settings import ModelSettings

from app.config import Settings, get_settings
from app.content import GeneratedPost
from app.profile import ProfileContext, build_profile_block, load_profile

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
PROMPTS_DIR = BASE_DIR / "prompts"

SYSTEM_PROMPT_FILE = "system_prompt.md"
CONTENT_PROMPT_FILE = "content_prompt.md"
TOPIC_PLACEHOLDER = "{{TEMA}}"

DEFAULT_TEMPERATURE = 0.7
OUTPUT_RETRIES = 2

# Backoff para erros de limite de tokens/TPM (a janela do Groq é por minuto
# e chamadas consecutivas do pipeline dividem a mesma cota).
RATE_LIMIT_RETRIES = 3
RATE_LIMIT_BASE_DELAY = 5.0

_RATE_LIMIT_MARKERS = ("rate_limit_exceeded", "tokens per minute", "request too large")

FALLBACK_TOPICS: tuple[str, ...] = (
    "Microsserviços: quando dividir o sistema vale a pena",
    "Índices de banco de dados: o impacto de um CREATE INDEX",
    "Idempotência em APIs: por que seu POST duplica pedidos",
    "Cache: quando usar e quando é armadilha",
    "Python: dataclasses vs Pydantic",
    "Type hints em Python: da tipagem dinâmica à gradual",
    "Clean Architecture: separando regras de negócio da infraestrutura",
    "System Design: filas e processamento assíncrono",
    "Kubernetes: o mínimo que um dev backend precisa saber",
    "CI/CD: o pipeline que roda de verdade",
    "Observabilidade: logs, métricas e traces na prática",
    "RAG: como dar conhecimento atualizado a um LLM",
    "Agentes de IA: quando um LLM precisa de ferramentas",
    "Rate limiting: o erro 429 e o que fazer com ele",
    "PostgreSQL: transações e níveis de isolamento",
    "Migrations: evoluindo o schema sem derrubar a produção",
)


class PostGenerationError(RuntimeError):
    """Falha ao gerar um post (configuração ausente, erro da API ou validação)."""


def load_prompt(filename: str) -> str:
    """Carrega um arquivo de prompt do diretório `prompts/`."""
    path = PROMPTS_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Prompt não encontrado: {path}")
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Prompt vazio: {path}")
    return content


def render_content_prompt(topic: str) -> str:
    """Injeta o tema no prompt de conteúdo (placeholder {{TEMA}})."""
    template = load_prompt(CONTENT_PROMPT_FILE)
    if TOPIC_PLACEHOLDER not in template:
        raise ValueError(
            f"Placeholder {TOPIC_PLACEHOLDER} ausente em {CONTENT_PROMPT_FILE}."
        )
    return template.replace(TOPIC_PLACEHOLDER, topic.strip())


def build_model(settings: Settings) -> GroqModel:
    """Cria o modelo Groq a partir das configurações do `.env`.

    Compartilhado pelos agentes do projeto (conteúdo e curadoria).
    """
    return GroqModel(
        settings.groq_model,
        provider=GroqProvider(api_key=settings.groq_api_key),
    )


def build_system_prompts(profile: ProfileContext | None = None) -> list[str]:
    """Monta os prompts de sistema: regras editoriais + contexto do perfil.

    O perfil é lido de `data/profile.md` a cada construção do agente, então
    atualizações no arquivo valem para a próxima geração.
    """
    if profile is None:
        profile = load_profile()
    return [load_prompt(SYSTEM_PROMPT_FILE), build_profile_block(profile)]


def build_agent(
    settings: Settings,
    profile: ProfileContext | None = None,
) -> Agent[None, GeneratedPost]:
    """Cria o agente de conteúdo (PydanticAI + Groq) com a identidade do perfil."""
    return Agent(
        build_model(settings),
        output_type=GeneratedPost,
        system_prompt=build_system_prompts(profile),
        model_settings=ModelSettings(temperature=DEFAULT_TEMPERATURE),
        retries=OUTPUT_RETRIES,
    )


def _default_agent() -> Agent[None, GeneratedPost]:
    """Cria o agente padrão a partir das configurações do `.env`."""
    settings = get_settings()
    if not settings.groq_api_key:
        raise PostGenerationError(
            "GROQ_API_KEY não configurada. Preencha o .env e tente novamente."
        )
    return build_agent(settings)


def _is_rate_limit_error(message: str) -> bool:
    lowered = message.lower()
    return any(marker in lowered for marker in _RATE_LIMIT_MARKERS)


def _run_model(agent: Agent[None, GeneratedPost], prompt: str) -> object:
    """Chama o modelo com backoff exponencial em erros de limite de TPM.

    Chamadas consecutivas do pipeline (curadoria → geração) dividem a mesma
    janela de TPM do Groq; esperar alguns segundos resolve a maioria delas.
    """
    last_error: Exception | None = None
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        try:
            return agent.run_sync(prompt)
        except Exception as exc:
            last_error = exc
            if attempt < RATE_LIMIT_RETRIES and _is_rate_limit_error(str(exc)):
                delay = RATE_LIMIT_BASE_DELAY * (2**attempt)
                logger.warning(
                    "Limite de tokens/TPM do Groq; aguardando %.0fs antes de tentar de novo "
                    "(tentativa %d/%d).",
                    delay,
                    attempt + 1,
                    RATE_LIMIT_RETRIES,
                )
                time.sleep(delay)
                continue
            raise
    raise last_error if last_error is not None else RuntimeError("chamada não executada")


def _is_rate_limit_error(message: str) -> bool:
    lowered = message.lower()
    return any(marker in lowered for marker in _RATE_LIMIT_MARKERS)


def _run_model(agent: Agent[None, GeneratedPost], prompt: str) -> object:
    """Chama o modelo com backoff exponencial em erros de limite de TPM.

    Chamadas consecutivas do pipeline (curadoria → geração) dividem a mesma
    janela de TPM do Groq; esperar alguns segundos resolve a maioria delas.
    """
    last_error: Exception | None = None
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        try:
            return agent.run_sync(prompt)
        except Exception as exc:
            last_error = exc
            if attempt < RATE_LIMIT_RETRIES and _is_rate_limit_error(str(exc)):
                delay = RATE_LIMIT_BASE_DELAY * (2**attempt)
                logger.warning(
                    "Limite de tokens/TPM do Groq; aguardando %.0fs antes de tentar de novo "
                    "(tentativa %d/%d).",
                    delay,
                    attempt + 1,
                    RATE_LIMIT_RETRIES,
                )
                time.sleep(delay)
                continue
            raise
    raise last_error if last_error is not None else RuntimeError("chamada não executada")


def generate_post(
    topic: str,
    *,
    agent: Agent[None, GeneratedPost] | None = None,
) -> GeneratedPost:
    """Gera um post educativo para o tema informado.

    O parâmetro `agent` permite injetar um agente próprio (útil nos
    testes); por padrão, o agente Groq é construído a partir do `.env`.
    """
    topic = (topic or "").strip()
    if not topic:
        raise PostGenerationError("Informe um tema para gerar o post.")

    try:
        selected = agent if agent is not None else _default_agent()
    except PostGenerationError:
        raise
    except Exception as exc:  # inclui ProfileError (perfil ausente/inconsistente)
        raise PostGenerationError(f"Falha na preparação do agente: {exc}") from exc

    try:
        result = _run_model(selected, render_content_prompt(topic))
    except ValidationError as exc:
        raise PostGenerationError(
            f"O modelo devolveu um post fora do schema: {exc}"
        ) from exc
    except Exception as exc:
        raise PostGenerationError(f"Falha na chamada ao modelo: {exc}") from exc

    output = result.output
    if not isinstance(output, GeneratedPost):
        raise PostGenerationError("Saída inesperada do agente.")
    return output


def pick_random_topic() -> str:
    """Sorteia um tema da lista de temas de referência."""
    return random.choice(FALLBACK_TOPICS)
