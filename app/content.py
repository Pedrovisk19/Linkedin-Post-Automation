"""Estrutura de dados do conteúdo gerado (Pydantic).

Define o schema do post educativo produzido pelo agente: todos os
campos são validados aqui, garantindo uma saída consistente para as
etapas seguintes (edição, aprovação no Discord e publicação).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Category = Literal[
    "Backend Engineering",
    "Python e linguagens de programação",
    "Arquitetura e System Design",
    "Cloud Computing e DevOps",
    "Inteligência Artificial",
    "LLMs, RAG e agentes",
    "Big Techs",
    "Novidades e curiosidades tecnológicas",
    "Estudos e aprendizados pessoais",
]

MAX_HASHTAGS = 5
MAX_SOURCES = 5


class GeneratedPost(BaseModel):
    """Post educativo para o LinkedIn, pronto para revisão e aprovação."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=5, max_length=120)
    category: Category
    topic: str = Field(min_length=1, max_length=200)
    hook: str = Field(min_length=5, max_length=280)
    body: str = Field(min_length=50, max_length=2500)
    conclusion: str = Field(min_length=5, max_length=500)
    discussion_question: str = Field(min_length=5, max_length=300)
    hashtags: list[str] = Field(min_length=3, max_length=MAX_HASHTAGS)
    sources: list[str] = Field(min_length=1, max_length=MAX_SOURCES)

    @field_validator("hashtags", mode="before")
    @classmethod
    def _normalize_hashtags(cls, value: object) -> object:
        """Remove `#`, espaços internos e duplicatas; descarta itens inválidos."""
        if not isinstance(value, list):
            return value
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                continue
            tag = item.strip().lstrip("#").strip().lower()
            if tag and " " not in tag and tag not in cleaned:
                cleaned.append(tag)
        return cleaned

    @field_validator("sources", mode="before")
    @classmethod
    def _clean_sources(cls, value: object) -> object:
        """Descarta fontes vazias ou duplicadas."""
        if not isinstance(value, list):
            return value
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                continue
            source = item.strip()
            if source and source not in cleaned:
                cleaned.append(source)
        return cleaned
