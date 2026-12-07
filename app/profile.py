"""Contexto pessoal e profissional (data/profile.md).

Carrega e valida o perfil do autor que dá identidade editorial aos
conteúdos. O arquivo é livre para evoluir, mas precisa manter as seções
obrigatórias (`Identidade`, `Foco profissional`) preenchidas — perfis
ausentes, vazios ou inconsistentes falham antes de chegar ao agente.
"""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROFILE_FILE = "profile.md"
PROFILE_PATH = DATA_DIR / PROFILE_FILE

SECTION_PATTERN = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)

REQUIRED_SECTIONS: tuple[str, ...] = ("Identidade", "Foco profissional")

# Valores que indicam seção não preenchida de verdade.
_PLACEHOLDER_VALUES = {"(preencher)", "preencher", "todo", "tbd", "...", "?", "-"}


class ProfileError(RuntimeError):
    """Falha ao carregar o perfil (arquivo ausente, vazio ou inconsistente)."""


class ProfileContext(BaseModel):
    """Contexto pessoal e profissional do autor."""

    raw: str = ""
    identity: str
    focus_areas: tuple[str, ...]
    shareable: str = ""
    restrictions: str = ""


def _split_sections(markdown: str) -> dict[str, str]:
    """Divide o markdown em `{título da seção: conteúdo}` (cabeçalhos `##`)."""
    matches = list(SECTION_PATTERN.finditer(markdown))
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        sections[title] = markdown[start:end].strip()
    return sections


def _bullets(section_text: str) -> list[str]:
    """Extrai itens de lista (`- item` / `* item`) de uma seção."""
    values: list[str] = []
    for line in section_text.splitlines():
        stripped = line.strip()
        if stripped[:2] in ("- ", "* "):
            values.append(stripped[2:].strip())
    return values


def _find_section(sections: dict[str, str], name: str) -> str | None:
    """Localiza uma seção por título exato ou por prefixo (títulos podem ter sufixos)."""
    lowered = name.lower()
    for title, content in sections.items():
        if title.lower().startswith(lowered):
            return content
    return None


def _validate_item(text: str, section: str) -> None:
    """Valida um item de perfil: vazio, placeholder ou valor ausente.

    Itens no formato `- chave: valor` precisam de valor preenchido;
    itens livres precisam de texto real (não placeholder).
    """
    if not text:
        raise ProfileError(f"Perfil inconsistente: item vazio na seção '{section}'.")
    key, separator, value = text.partition(":")
    if separator:
        if not value.strip() or _is_placeholder(value):
            raise ProfileError(
                f"Perfil inconsistente: valor vazio ou placeholder para "
                f"'{key.strip()}' na seção '{section}'."
            )
    elif _is_placeholder(text):
        raise ProfileError(
            f"Perfil inconsistente: item não preenchido ('{text}') na seção '{section}'."
        )


def _is_placeholder(value: str) -> bool:
    """Detecta valores que não foram preenchidos de verdade."""
    return value.strip().lower() in _PLACEHOLDER_VALUES


def load_profile(path: Path = PROFILE_PATH) -> ProfileContext:
    """Carrega e valida o perfil; falha rápido em informações vazias.

    O parâmetro `path` permite apontar para outro arquivo (útil nos testes).
    """
    if not path.is_file():
        raise ProfileError(f"Perfil não encontrado: {path}")
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        raise ProfileError(f"Perfil vazio: {path}")

    sections = _split_sections(raw)
    if not sections:
        raise ProfileError("Perfil inconsistente: nenhuma seção '##' encontrada.")

    missing = [name for name in REQUIRED_SECTIONS if _find_section(sections, name) is None]
    if missing:
        raise ProfileError(
            "Perfil inconsistente: seções ausentes: " + ", ".join(missing) + "."
        )

    identity = _find_section(sections, "Identidade") or ""
    if not identity:
        raise ProfileError("Perfil inconsistente: seção 'Identidade' vazia.")
    for bullet in _bullets(identity):
        _validate_item(bullet, "Identidade")

    focus_text = _find_section(sections, "Foco profissional") or ""
    focus_areas = _bullets(focus_text)
    if not focus_areas:
        raise ProfileError("Perfil inconsistente: seção 'Foco profissional' sem itens.")
    for area in focus_areas:
        _validate_item(area, "Foco profissional")

    return ProfileContext(
        raw=raw,
        identity=identity,
        focus_areas=tuple(focus_areas),
        shareable=_find_section(sections, "Experiências que posso compartilhar") or "",
        restrictions=_find_section(sections, "O que não compartilhar") or "",
    )


def build_profile_block(context: ProfileContext) -> str:
    """Formata o contexto como bloco de texto para o system prompt do agente."""
    lines: list[str] = [
        "## Contexto pessoal e profissional (PERFIL DO AUTOR)",
        "",
        "Você escreve como a pessoa descrita abaixo. Use este contexto quando",
        "fizer sentido para o post — nunca force sua inclusão.",
        "",
        "### Identidade",
        context.identity,
        "",
        "### Foco profissional (em evolução)",
    ]
    lines.extend(f"- {area}" for area in context.focus_areas)
    if context.shareable.strip():
        lines.extend(["", "### Experiências que pode compartilhar", context.shareable])
    if context.restrictions.strip():
        lines.extend(["", "### Não compartilhar", context.restrictions])
    return "\n".join(lines)
