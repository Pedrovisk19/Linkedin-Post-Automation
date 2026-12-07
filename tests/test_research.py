"""Testes da pesquisa tecnológica (app.research) — sem chamadas reais à API."""

from datetime import datetime, timedelta, timezone

import pytest

from app.config import Settings
from app.research import (
    MAX_SOURCE_AGE_DAYS,
    RESEARCH_QUERIES,
    ResearchError,
    parse_published_date,
    research,
)


class FakeTavily:
    """Cliente Tavily falso: resultados fixos, erros programados."""

    def __init__(
        self,
        default_results: list[dict] | None = None,
        results_by_query: dict[str, list[dict]] | None = None,
        error: Exception | None = None,
        error_queries: dict[str, Exception] | None = None,
    ) -> None:
        self.default_results = default_results or []
        self.results_by_query = results_by_query or {}
        self.error = error
        self.error_queries = error_queries or {}
        self.calls: list[tuple[str, dict]] = []

    def search(self, query: str, **kwargs: object) -> dict:
        self.calls.append((query, dict(kwargs)))
        if query in self.error_queries:
            raise self.error_queries[query]
        if self.error is not None:
            raise self.error
        return {
            "query": query,
            "results": self.results_by_query.get(query, self.default_results),
        }


def recent_date(days: int = 2) -> str:
    """Data ISO relativa a agora (simula fonte recente)."""
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def make_settings() -> Settings:
    return Settings(tavily_api_key="tvly_test")


def one_result(**overrides: object) -> dict:
    data = {
        "title": "Título técnico",
        "url": "https://exemplo.com/news/tecnico",
        "content": "Resumo técnico da novidade.",
        "published_date": None,
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# Coleta e metadados
# ---------------------------------------------------------------------------


def test_research_requires_api_key() -> None:
    with pytest.raises(ResearchError, match="TAVILY_API_KEY"):
        research(settings=Settings(tavily_api_key=""))


def test_research_collects_sources_with_metadata() -> None:
    client = FakeTavily(
        default_results=[
            one_result(
                title="OpenAI lança novo modelo",
                url="https://www.openai.com/news/novo-modelo",
                content="Detalhes do anúncio técnico.",
                published_date=recent_date(),
            )
        ]
    )

    result = research(settings=make_settings(), client=client)

    assert result.errors == []
    assert result.queries_run == len(RESEARCH_QUERIES)
    source = result.sources[0]
    assert source.title == "OpenAI lança novo modelo"
    assert source.url == "https://www.openai.com/news/novo-modelo"
    assert source.domain == "openai.com"  # www. removido
    assert source.summary == "Detalhes do anúncio técnico."
    assert source.published_date is not None
    assert source.category == "Inteligência Artificial"  # categoria da 1ª consulta
    assert source.is_opinion is False


def test_research_uses_news_topic_and_days() -> None:
    client = FakeTavily(default_results=[one_result()])

    research(settings=make_settings(), client=client)

    query, kwargs = client.calls[0]
    assert query == RESEARCH_QUERIES[0].query
    assert kwargs["topic"] == "news"
    assert kwargs["days"] == RESEARCH_QUERIES[0].days
    assert kwargs["max_results"] > 0


# ---------------------------------------------------------------------------
# Sem resultados e falhas de conexão
# ---------------------------------------------------------------------------


def test_research_no_results_is_ok() -> None:
    client = FakeTavily(default_results=[])

    result = research(settings=make_settings(), client=client)

    assert result.sources == []
    assert result.errors == []
    assert result.queries_run == len(RESEARCH_QUERIES)


def test_research_total_connection_failure_raises() -> None:
    client = FakeTavily(error=ConnectionError("fora do ar"))

    with pytest.raises(ResearchError, match="fora do ar"):
        research(settings=make_settings(), client=client)


def test_research_partial_failure_is_tolerated() -> None:
    failing_query = RESEARCH_QUERIES[0].query
    client = FakeTavily(
        default_results=[one_result(url="https://ok.com/noticia")],
        error_queries={failing_query: ConnectionError("timeout")},
    )

    result = research(settings=make_settings(), client=client)

    assert len(client.calls) == len(RESEARCH_QUERIES)  # continuou após a falha
    assert len(result.errors) == 1
    assert "timeout" in result.errors[0]
    assert result.sources  # coletou o que foi possível


# ---------------------------------------------------------------------------
# Deduplicação e filtros editoriais
# ---------------------------------------------------------------------------


def test_research_dedupes_by_url() -> None:
    url = "https://exemplo.com/news/mesma"
    client = FakeTavily(
        default_results=[
            one_result(title="A", url=url),
            one_result(title="A com utm", url=f"{url}?utm_source=x"),
            one_result(title="A com barra", url=f"{url}/"),
        ]
    )

    result = research(settings=make_settings(), client=client)

    assert len(result.sources) == 1
    assert result.sources[0].title == "A"


def test_research_filters_old_content() -> None:
    client = FakeTavily(
        default_results=[
            one_result(title="Antiga", url="https://a.com/old", published_date=recent_date(days=MAX_SOURCE_AGE_DAYS + 60)),
            one_result(title="Recente", url="https://a.com/new", published_date=recent_date(days=1)),
            one_result(title="Sem data", url="https://b.com/undated"),
        ]
    )

    result = research(settings=make_settings(), client=client)

    urls = [source.url for source in result.sources]
    assert "https://a.com/new" in urls
    assert "https://b.com/undated" in urls  # sem data não é descartada
    assert all("old" not in url for url in urls)


def test_research_drops_sponsored_content() -> None:
    client = FakeTavily(
        default_results=[
            one_result(title="Sponsored: o melhor IDE do mercado", url="https://ads.com/x"),
            one_result(title="Patrocinado: novo framework", url="https://ads.com/y"),
            one_result(title="Notícia real", url="https://a.com/z"),
        ]
    )

    result = research(settings=make_settings(), client=client)

    urls = [source.url for source in result.sources]
    assert urls == ["https://a.com/z"]


def test_research_flags_opinion_content() -> None:
    client = FakeTavily(
        default_results=[
            one_result(title="Opinion: microsserviços exageraram", url="https://blog.com/opinion/x"),
            one_result(title="Fato: release 2.0 publicada", url="https://a.com/release"),
        ]
    )

    result = research(settings=make_settings(), client=client)

    by_title = {source.title: source for source in result.sources}
    assert by_title["Opinion: microsserviços exageraram"].is_opinion is True
    assert by_title["Fato: release 2.0 publicada"].is_opinion is False


def test_research_skips_invalid_urls() -> None:
    client = FakeTavily(
        default_results=[
            one_result(title="Sem URL", url=""),
            one_result(title="Esquema estranho", url="ftp://files.com/x"),
            one_result(title="", url="https://a.com/vazio", content=""),
            one_result(title="Válida", url="https://a.com/z", content="Conteúdo útil."),
        ]
    )

    result = research(settings=make_settings(), client=client)

    assert [source.url for source in result.sources] == ["https://a.com/z"]


# ---------------------------------------------------------------------------
# Parsing de datas
# ---------------------------------------------------------------------------


def test_parse_published_date_formats() -> None:
    date_only = parse_published_date("2026-11-30")
    assert date_only is not None and date_only.year == 2026

    iso = parse_published_date("2026-11-30T12:00:00Z")
    assert iso is not None and iso.tzinfo is not None

    rfc = parse_published_date("Mon, 30 Nov 2026 12:00:00 GMT")
    assert rfc is not None and rfc.tzinfo is not None


def test_parse_published_date_invalid_values() -> None:
    assert parse_published_date(None) is None
    assert parse_published_date("") is None
    assert parse_published_date("   ") is None
    assert parse_published_date("data inválida") is None
