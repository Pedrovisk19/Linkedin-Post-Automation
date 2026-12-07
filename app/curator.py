"""Curadoria de temas.

Recebe as fontes coletadas pela pesquisa (app.research) e seleciona UM
único assunto para o post do dia, aplicando os critérios editoriais:
relevância técnica, atualidade, potencial educativo, credibilidade das
fontes, interesse do público e diversidade em relação aos posts recentes.

Dois modos:
- Com fontes: um agente PydanticAI + Groq avalia e escolhe. As fontes são
  citadas por índice — o modelo não pode inventar fontes.
- Sem fontes relevantes: fallback determinístico com conteúdo educativo
  atemporal (TIMELESS_TOPICS).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from pydantic import BaseModel, Field, ValidationError
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from app.agent import (
    DEFAULT_TEMPERATURE,
    OUTPUT_RETRIES,
    RATE_LIMIT_BASE_DELAY,
    build_model,
    load_prompt,
)
from app.config import Settings, get_settings
from app.content import Category
from app.research import ResearchResult, ResearchSource

logger = logging.getLogger(__name__)

CURATOR_SYSTEM_FILE = "curator_system.md"
CURATOR_PROMPT_FILE = "curator_prompt.md"
FINDINGS_PLACEHOLDER = "{{FINDINGS}}"
RECENT_PLACEHOLDER = "{{RECENT_TOPICS}}"
SUMMARY_MAX_CHARS = 280

# Orçamento das fontes no prompt (tokens ≈ caracteres / 4) — deixa folga
# para system prompt e instruções dentro do limite de TPM do tier gratuito.
FINDINGS_BUDGET_CHARS = 18000

# Abaixo desta nota, a melhor fonte não é relevante o suficiente: fallback.
MIN_RELEVANCE_SCORE = 3.0

# Marcadores de erro de limite de tokens (Groq e afins).
_TOKEN_LIMIT_MARKERS = (
    "rate_limit_exceeded",
    "request too large",
    "tokens per minute",
    "context length",
    "token limit",
)


class CurationError(RuntimeError):
    """Falha na curadoria (configuração ausente, erro da API ou validação)."""


class CuratedSource(BaseModel):
    """Fonte consultada, pronta para exibição e aprovação."""

    title: str
    url: str
    domain: str
    published_date: str | None = None


class CuratedTopic(BaseModel):
    """Resultado final da curadoria do dia."""

    topic: str
    category: Category
    justification: str
    summary: str
    relevance_score: float = Field(ge=0, le=10)
    is_timeless: bool = False
    sources: list[CuratedSource] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)


class CuratorDecision(BaseModel):
    """Escolha estruturada do agente curador (fontes citadas por índice)."""

    topic: str = Field(min_length=3, max_length=200)
    category: Category
    justification: str = Field(min_length=20, max_length=1000)
    summary: str = Field(min_length=20, max_length=2000)
    source_indexes: list[int] = Field(min_length=1, max_length=3)
    relevance_score: float = Field(ge=0, le=10)


@dataclass(frozen=True)
class TimelessTopic:
    """Conteúdo educativo atemporal para dias sem novidades relevantes."""

    topic: str
    category: Category
    summary: str
    references: tuple[str, ...]


TIMELESS_TOPICS: tuple[TimelessTopic, ...] = (
    TimelessTopic(
        topic="Índices em bancos de dados: quando um CREATE INDEX muda tudo",
        category="Backend Engineering",
        summary=(
            "Como índices funcionam por baixo dos panos (B-trees), quando criá-los, "
            "o custo de escrita extra que eles trazem e como ler um plano de "
            "execução para encontrar consultas lentas."
        ),
        references=(
            "Documentação oficial de índices do PostgreSQL",
            "Use The Index, Luke — Markus Winand",
        ),
    ),
    TimelessTopic(
        topic="Idempotência em APIs: por que seu POST duplica pedidos",
        category="Backend Engineering",
        summary=(
            "O que torna uma operação idempotente, como funcionam chaves de "
            "idempotência, o papel de retries em rede e como desenhar endpoints "
            "seguros para reprocessamento."
        ),
        references=(
            "MDN — métodos HTTP idempotentes",
            "Designing Data-Intensive Applications — Martin Kleppmann",
        ),
    ),
    TimelessTopic(
        topic="Níveis de isolamento em transações SQL: o que seu banco garante (e o que não)",
        category="Backend Engineering",
        summary=(
            "Dirty reads, non-repeatable reads e phantom reads; comparação prática "
            "entre READ COMMITTED, REPEATABLE READ e SERIALIZABLE."
        ),
        references=("Documentação oficial do PostgreSQL sobre transações",),
    ),
    TimelessTopic(
        topic="Cache: quando acelera o sistema e quando vira problema",
        category="Arquitetura e System Design",
        summary=(
            "Estratégias de cache (read-through, write-behind), invalidação, TTL, "
            "cache stampede e como medir a taxa de acerto."
        ),
        references=("Documentação oficial do Redis",),
    ),
    TimelessTopic(
        topic="Consistência eventual: o que sistemas distribuídos trocam por disponibilidade",
        category="Arquitetura e System Design",
        summary=(
            "O teorema CAP na prática, convergência de réplicas, resolução de "
            "conflitos e exemplos reais de sistemas eventualmente consistentes."
        ),
        references=("Designing Data-Intensive Applications — Martin Kleppmann",),
    ),
    TimelessTopic(
        topic="Do zero ao RAG: os componentes de um pipeline de busca + geração",
        category="LLMs, RAG e agentes",
        summary=(
            "Chunking, embeddings, índice vetorial, retrieval e montagem do prompt — "
            "o essencial para montar um pipeline RAG simples e entender cada etapa."
        ),
        references=("Documentação oficial do LangChain",),
    ),
    TimelessTopic(
        topic="Observabilidade: a diferença entre logs, métricas e traces",
        category="Cloud Computing e DevOps",
        summary=(
            "Quando usar cada pilar da observabilidade, correlação com trace IDs e "
            "como instrumentar um serviço backend de forma simples."
        ),
        references=("Documentação do OpenTelemetry",),
    ),
)


def _format_finding(index: int, source: ResearchSource) -> str:
    """Uma linha do bloco de fontes (índice = posição real em result.sources)."""
    date = source.published_date or "sem data"
    kind = "opinião" if source.is_opinion else "notícia"
    summary = source.summary.strip()
    if len(summary) > SUMMARY_MAX_CHARS:
        summary = summary[:SUMMARY_MAX_CHARS].rstrip() + "..."
    return (
        f"[{index}] categoria: {source.category} | tipo: {kind} | data: {date} | domínio: {source.domain}\n"
        f"    título: {source.title}\n"
        f"    resumo: {summary}"
    )


def render_findings(
    result: ResearchResult, max_chars: int = FINDINGS_BUDGET_CHARS
) -> str:
    """Formata as fontes como lista numerada dentro de um orçamento de caracteres.

    A numeração preserva a posição real em `result.sources` (a resolução das
    fontes citadas depende disso — nunca é refeita). Fontes que não couberem
    no orçamento são omitidas com aviso.
    """
    if not result.sources:
        return "(nenhuma fonte coletada)"

    lines: list[str] = []
    used = 0
    omitted = 0
    for index, source in enumerate(result.sources, start=1):
        line = _format_finding(index, source)
        if lines and used + len(line) > max_chars:
            omitted += 1
            continue
        lines.append(line)
        used += len(line) + 1
    if omitted:
        lines.append(
            f"({omitted} fonte(s) adicional(is) omitida(s) pelo limite de tamanho do prompt)"
        )
    return "\n".join(lines)


def render_recent_topics(recent_topics: list[str]) -> str:
    """Formata o histórico recente (critério de diversidade)."""
    if not recent_topics:
        return "(nenhum registro)"
    return "\n".join(f"- {topic}" for topic in recent_topics)


def build_curator_prompt(
    result: ResearchResult,
    recent_topics: list[str],
    *,
    max_chars: int = FINDINGS_BUDGET_CHARS,
) -> str:
    """Monta o prompt de curadoria com fontes e histórico recente."""
    template = load_prompt(CURATOR_PROMPT_FILE)
    for placeholder in (FINDINGS_PLACEHOLDER, RECENT_PLACEHOLDER):
        if placeholder not in template:
            raise CurationError(f"Placeholder {placeholder} ausente em {CURATOR_PROMPT_FILE}.")
    return (
        template
        .replace(FINDINGS_PLACEHOLDER, render_findings(result, max_chars))
        .replace(RECENT_PLACEHOLDER, render_recent_topics(recent_topics))
    )


def build_curator_agent(settings: Settings) -> Agent[None, CuratorDecision]:
    """Cria o agente curador (PydanticAI + Groq)."""
    return Agent(
        build_model(settings),
        output_type=CuratorDecision,
        system_prompt=load_prompt(CURATOR_SYSTEM_FILE),
        model_settings=ModelSettings(temperature=DEFAULT_TEMPERATURE),
        retries=OUTPUT_RETRIES,
    )


def _default_curator() -> Agent[None, CuratorDecision]:
    """Cria o agente curador a partir das configurações do `.env`."""
    settings = get_settings()
    if not settings.groq_api_key:
        raise CurationError(
            "GROQ_API_KEY não configurada. Preencha o .env e tente novamente."
        )
    return build_curator_agent(settings)


def _resolve_sources(indexes: list[int], result: ResearchResult) -> list[CuratedSource]:
    """Converte os índices citados pelo modelo em fontes reais da pesquisa.

    Índices fora do intervalo são descartados; se nenhum for válido, a
    curadoria falha — o modelo não consegue introduzir fontes inventadas.
    """
    total = len(result.sources)
    picked: list[CuratedSource] = []
    seen: set[int] = set()
    for index in indexes:
        if index in seen or not 1 <= index <= total:
            continue
        seen.add(index)
        source = result.sources[index - 1]
        picked.append(
            CuratedSource(
                title=source.title,
                url=source.url,
                domain=source.domain,
                published_date=source.published_date,
            )
        )
    if not picked:
        raise CurationError("O modelo não citou nenhuma fonte válida da pesquisa.")
    return picked


def _is_token_limit_error(message: str) -> bool:
    """Detecta erros de limite de tokens/TPM na mensagem da exceção."""
    lowered = message.lower()
    return any(marker in lowered for marker in _TOKEN_LIMIT_MARKERS)


def _run_curator_with_budget(
    agent: Agent[None, CuratorDecision],
    result: ResearchResult,
    recent: list[str],
) -> CuratorDecision:
    """Executa o curador; em erro de limite de tokens, reduz o prompt e tenta de novo."""
    budgets = (FINDINGS_BUDGET_CHARS, FINDINGS_BUDGET_CHARS // 2, FINDINGS_BUDGET_CHARS // 4)
    last_error: Exception | None = None
    for attempt, budget in enumerate(budgets):
        try:
            return agent.run_sync(
                build_curator_prompt(result, recent, max_chars=budget)
            ).output
        except ValidationError:
            raise  # falha de schema: retry já é responsabilidade do PydanticAI
        except Exception as exc:
            last_error = exc
            if attempt < len(budgets) - 1 and _is_token_limit_error(str(exc)):
                delay = RATE_LIMIT_BASE_DELAY * (2**attempt)
                logger.warning(
                    "Limite de tokens do modelo; aguardando %.0fs e tentando novamente "
                    "com %d caracteres de fontes.",
                    delay,
                    budgets[attempt + 1],
                )
                time.sleep(delay)
                continue
            raise
    raise last_error if last_error is not None else RuntimeError("curadoria não executada")


def suggest_timeless(
    recent_topics: list[str] | None = None,
    reason: str = "",
) -> CuratedTopic:
    """Fallback determinístico: conteúdo educativo atemporal, evitando repetições."""
    recent = {topic.strip().lower() for topic in (recent_topics or []) if topic.strip()}
    chosen = next(
        (candidate for candidate in TIMELESS_TOPICS if candidate.topic.lower() not in recent),
        TIMELESS_TOPICS[0],
    )
    justification = (
        "Nenhuma novidade relevante o suficiente para publicar hoje. "
        f"{reason.strip()} Sugestão: conteúdo educativo atemporal, sempre útil para o público."
    )
    return CuratedTopic(
        topic=chosen.topic,
        category=chosen.category,
        justification=justification,
        summary=chosen.summary,
        relevance_score=6.0,
        is_timeless=True,
        references=list(chosen.references),
    )


def curate(
    result: ResearchResult,
    recent_topics: list[str] | None = None,
    *,
    agent: Agent[None, CuratorDecision] | None = None,
) -> CuratedTopic:
    """Seleciona o assunto do dia a partir das fontes pesquisadas.

    O parâmetro `agent` permite injetar um agente falso nos testes; por
    padrão, o agente curador é construído a partir do `.env`.
    """
    recent = list(recent_topics or [])
    if not result.sources:
        return suggest_timeless(recent, reason="A pesquisa não retornou fontes utilizáveis.")

    selected = agent if agent is not None else _default_curator()

    try:
        decision = _run_curator_with_budget(selected, result, recent)
    except ValidationError as exc:
        raise CurationError(f"O modelo devolveu uma curadoria fora do schema: {exc}") from exc
    except Exception as exc:
        raise CurationError(f"Falha na chamada ao modelo: {exc}") from exc

    if decision.relevance_score < MIN_RELEVANCE_SCORE:
        return suggest_timeless(
            recent,
            reason="A melhor fonte disponível ficou abaixo da pontuação mínima de relevância.",
        )

    return CuratedTopic(
        topic=decision.topic,
        category=decision.category,
        justification=decision.justification,
        summary=decision.summary,
        relevance_score=decision.relevance_score,
        is_timeless=False,
        sources=_resolve_sources(decision.source_indexes, result),
    )
