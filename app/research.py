"""Pesquisa de assuntos tecnológicos (Tavily).

Responsabilidades:
- Consultar a API do Tavily com um conjunto fixo de consultas editoriais
  (big techs, linguagens, frameworks, arquitetura, LLMs, papers...).
- Normalizar os resultados em `ResearchSource` (título, URL, domínio,
  resumo, data de publicação e categoria editorial).
- Deduplicar fontes por URL e filtrar conteúdo antigo, patrocinado e
  URLs inválidas.
- Marcar opiniões, para que a curadoria não as trate como fatos.

Nenhuma notícia é inventada: tudo que sai daqui vem de uma resposta real
da API (o parâmetro `client` permite injetar um cliente falso nos testes).
"""

from __future__ import annotations

import email.utils
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator

from app.config import Settings, get_settings
from app.content import Category

MAX_SOURCE_AGE_DAYS = 30
DEFAULT_MAX_RESULTS = 5
SUMMARY_MARKER_LIMIT = 200

# Conteúdo promocional não entra como "descoberta técnica independente".
SPONSORED_MARKERS: tuple[str, ...] = (
    "sponsored",
    "patrocinado",
    "advertorial",
    "press release",
    "promo code",
    "desconto exclusivo",
)

# Marcadores de conteúdo de opinião (mantido, porém rotulado).
OPINION_MARKERS: tuple[str, ...] = ("opinion", "op-ed", "oped", "editorial")


class ResearchError(RuntimeError):
    """Falha na pesquisa (configuração ausente ou API indisponível)."""


class ResearchQuery(BaseModel):
    """Uma consulta editorial mapeada para uma categoria permitida."""

    query: str
    category: Category
    days: int = 7


class ResearchSource(BaseModel):
    """Fonte coletada na pesquisa, já normalizada."""

    model_config = {"str_strip_whitespace": True}

    title: str
    url: str
    domain: str = ""
    summary: str
    published_date: str | None = None
    category: Category
    is_opinion: bool = False

    @model_validator(mode="after")
    def _fill_domain(self) -> ResearchSource:
        """Deriva o domínio da URL quando ele não foi informado."""
        if not self.domain:
            self.domain = _domain_from_url(self.url)
        return self


class ResearchResult(BaseModel):
    """Resultado consolidado da pesquisa do dia."""

    sources: list[ResearchSource] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    queries_run: int = 0


RESEARCH_QUERIES: tuple[ResearchQuery, ...] = (
    ResearchQuery(query="OpenAI Anthropic Google AI model announcement", category="Inteligência Artificial", days=7),
    ResearchQuery(query="LLM agents RAG framework new release", category="LLMs, RAG e agentes", days=7),
    ResearchQuery(query="Python language release new features", category="Python e linguagens de programação", days=14),
    ResearchQuery(query="new programming language developer tools launch", category="Novidades e curiosidades tecnológicas", days=14),
    ResearchQuery(query="backend framework library release for developers", category="Backend Engineering", days=14),
    ResearchQuery(query="software architecture and system design in practice", category="Arquitetura e System Design", days=30),
    ResearchQuery(query="cloud computing DevOps Kubernetes release news", category="Cloud Computing e DevOps", days=7),
    ResearchQuery(query="Meta Microsoft AWS AI infrastructure news", category="Big Techs", days=7),
    ResearchQuery(query="machine learning research paper breakthrough", category="Novidades e curiosidades tecnológicas", days=14),
)


class SearchClient(Protocol):
    """Interface mínima exigida do cliente de busca (Tavily ou fake)."""

    def search(self, query: str, **kwargs: Any) -> dict: ...


def _domain_from_url(url: str) -> str:
    """Extrai o domínio da URL, removendo o prefixo `www.`."""
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _normalize_url(url: str) -> str:
    """Chave de deduplicação: esquema + domínio + caminho, sem query/fragmento."""
    parsed = urlparse(url)
    path = parsed.path.rstrip("/").lower()
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"


def _contains_marker(text: str, markers: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def parse_published_date(value: str | None) -> datetime | None:
    """Converte a data da fonte em datetime (UTC); None se inválida."""
    if not value:
        return None
    text = value.strip()
    if not text:
        return None

    iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return _as_aware(datetime.fromisoformat(iso_text))
    except ValueError:
        pass

    try:
        return _as_aware(email.utils.parsedate_to_datetime(text))
    except (TypeError, ValueError, OverflowError):
        pass

    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return _as_aware(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


def _as_aware(value: datetime) -> datetime:
    """Garante datetime com fuso (assumindo UTC quando naive)."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _to_source(raw: dict, category: Category) -> ResearchSource | None:
    """Converte um resultado bruto do Tavily em fonte válida (ou descarta)."""
    url = str(raw.get("url") or "").strip()
    title = str(raw.get("title") or "").strip()
    summary = str(raw.get("content") or raw.get("snippet") or "").strip()

    if not url.lower().startswith(("http://", "https://")):
        return None
    if not title and not summary:
        return None

    text = f"{title} {summary}"
    if _contains_marker(text, SPONSORED_MARKERS):
        return None  # conteúdo patrocinado não é descoberta independente

    return ResearchSource(
        title=title or url,
        url=url,
        summary=summary or title,
        published_date=raw.get("published_date") or None,
        category=category,
        is_opinion=_contains_marker(text, OPINION_MARKERS),
    )


def _default_client(settings: Settings) -> SearchClient:
    """Cria o cliente Tavily com a chave configurada no `.env`."""
    from tavily import TavilyClient  # import local: mantém o módulo leve nos testes

    return TavilyClient(api_key=settings.tavily_api_key)


def research(
    *,
    settings: Settings | None = None,
    client: SearchClient | None = None,
) -> ResearchResult:
    """Pesquisa assuntos tecnológicos no Tavily e consolida as fontes.

    O parâmetro `client` permite injetar um cliente falso nos testes;
    por padrão, o cliente Tavily é construído a partir do `.env`.
    """
    settings = settings or get_settings()
    if not settings.tavily_api_key:
        raise ResearchError(
            "TAVILY_API_KEY não configurada. Preencha o .env e tente novamente."
        )
    selected = client if client is not None else _default_client(settings)
    return _run_queries(selected)


def _run_queries(client: SearchClient) -> ResearchResult:
    """Executa todas as consultas, deduplicando e filtrando os resultados."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=MAX_SOURCE_AGE_DAYS)

    sources_by_url: dict[str, ResearchSource] = {}
    errors: list[str] = []
    queries_run = 0

    for research_query in RESEARCH_QUERIES:
        queries_run += 1
        try:
            response = client.search(
                research_query.query,
                topic="news",
                days=research_query.days,
                max_results=DEFAULT_MAX_RESULTS,
            )
        except Exception as exc:  # falha de rede/API: tolerada por consulta
            errors.append(f"{research_query.query}: {exc}")
            continue

        for raw in (response or {}).get("results", []):
            source = _to_source(raw, research_query.category)
            if source is None:
                continue
            published = parse_published_date(source.published_date)
            if published is not None and published < cutoff:
                continue  # conteúdo antigo demais para "novidade"
            key = _normalize_url(source.url)
            if key in sources_by_url:
                continue  # fonte duplicada
            sources_by_url[key] = source

    if not sources_by_url and errors:
        raise ResearchError("Falha nas consultas ao Tavily: " + " | ".join(errors))

    return ResearchResult(
        sources=list(sources_by_url.values()),
        errors=errors,
        queries_run=queries_run,
    )
