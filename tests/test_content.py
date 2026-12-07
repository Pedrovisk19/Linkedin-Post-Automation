"""Testes da estrutura do post gerado (app.content)."""

import pytest
from pydantic import ValidationError

from app.content import MAX_HASHTAGS, GeneratedPost


def valid_post_data() -> dict:
    """Dados válidos de referência para construir um `GeneratedPost`."""
    return {
        "title": "Quando microsserviços valem a pena",
        "category": "Arquitetura e System Design",
        "topic": "microsserviços",
        "hook": "Microsserviços resolvem um problema organizacional antes de resolver um técnico.",
        "body": (
            "Dividir um monolito sem necessidade cria mais problemas do que resolve: "
            "mais deployments, mais latência de rede e mais pontos de falha. "
            "Antes de quebrar, avalie limites de domínio, tamanho do time e "
            "autonomia de deploy. Um monolito modularizado bem feito costuma "
            "ir mais longe do que dizem os hypes do momento."
        ),
        "conclusion": "Comece pelo domínio e pelo time, não pela moda.",
        "discussion_question": "Qual limite de serviço você já viu ser ultrapassado em produção?",
        "hashtags": ["arquitetura", "backend", "systemdesign"],
        "sources": [
            "Building Microservices — Sam Newman",
            "Documentação oficial de microsserviços (microservices.io)",
        ],
    }


def test_generated_post_full_structure() -> None:
    """A saída deve conter todos os campos do schema."""
    post = GeneratedPost.model_validate(valid_post_data())

    assert post.title == "Quando microsserviços valem a pena"
    assert post.category == "Arquitetura e System Design"
    assert post.topic == "microsserviços"
    assert post.hook.startswith("Microsserviços")
    assert "monolito" in post.body
    assert post.conclusion.endswith("moda.")
    assert post.discussion_question.endswith("?")
    assert post.hashtags == ["arquitetura", "backend", "systemdesign"]
    assert len(post.sources) == 2


@pytest.mark.parametrize(
    "field",
    [
        "title",
        "category",
        "topic",
        "hook",
        "body",
        "conclusion",
        "discussion_question",
        "hashtags",
        "sources",
    ],
)
def test_required_fields(field: str) -> None:
    """A ausência de qualquer campo deve falhar na validação."""
    data = valid_post_data()
    del data[field]

    with pytest.raises(ValidationError):
        GeneratedPost.model_validate(data)


def test_invalid_category_rejected() -> None:
    """Categoria fora da lista editorial deve ser rejeitada."""
    data = valid_post_data() | {"category": "Marketing digital"}

    with pytest.raises(ValidationError):
        GeneratedPost.model_validate(data)


def test_blank_title_rejected() -> None:
    """Título em branco (mesmo com espaços) deve ser rejeitado."""
    data = valid_post_data() | {"title": "   "}

    with pytest.raises(ValidationError):
        GeneratedPost.model_validate(data)


def test_short_body_rejected() -> None:
    """Corpo muito curto não representa um post educativo."""
    data = valid_post_data() | {"body": "curto demais"}

    with pytest.raises(ValidationError):
        GeneratedPost.model_validate(data)


def test_too_many_hashtags_rejected() -> None:
    """Mais hashtags que o limite editorial deve ser rejeitado."""
    data = valid_post_data() | {"hashtags": [f"tag{i}" for i in range(MAX_HASHTAGS + 1)]}

    with pytest.raises(ValidationError):
        GeneratedPost.model_validate(data)


def test_hashtags_are_normalized() -> None:
    """Hashtags devem perder `#`, espaços, caixa alta e duplicatas."""
    data = valid_post_data() | {
        "hashtags": ["#Backend", "backend ", "Python", "python", "#devops", "com espaço"]
    }

    post = GeneratedPost.model_validate(data)

    assert post.hashtags == ["backend", "python", "devops"]


def test_hashtags_reduced_below_minimum_rejected() -> None:
    """Normalização que reduz hashtags abaixo do mínimo deve falhar."""
    data = valid_post_data() | {"hashtags": ["#Backend", "backend ", "com espaço"]}

    with pytest.raises(ValidationError):
        GeneratedPost.model_validate(data)


def test_sources_are_cleaned() -> None:
    """Fontes vazias, duplicadas e não-texto devem ser descartadas."""
    data = valid_post_data() | {"sources": ["  ", "Doc oficial", "Doc oficial", 42]}

    post = GeneratedPost.model_validate(data)

    assert post.sources == ["Doc oficial"]


def test_whitespace_is_stripped() -> None:
    """Espaços das bordas devem ser removidos dos campos de texto."""
    data = valid_post_data() | {"title": "  Título com espaços nas bordas  "}

    post = GeneratedPost.model_validate(data)

    assert post.title == "Título com espaços nas bordas"
