"""Testes do contexto pessoal e profissional (app.profile)."""

from pathlib import Path

import pytest

import app.agent as agent_module
from app.agent import PostGenerationError, build_system_prompts, generate_post
from app.config import Settings
from app.profile import (
    PROFILE_FILE,
    ProfileContext,
    ProfileError,
    build_profile_block,
    load_profile,
)

REQUIRED_FOCUS_AREAS = (
    "Backend Engineering",
    "Python",
    "AI Engineering",
    "LLMs e agentes",
    "Cloud Computing",
    "AWS",
    "DevOps",
    "System Design",
    "Arquitetura de software",
)


def write_profile(tmp_path: Path, content: str) -> Path:
    """Cria um arquivo de perfil temporário com o conteúdo informado."""
    path = tmp_path / PROFILE_FILE
    path.write_text(content, encoding="utf-8")
    return path


def valid_profile_markdown() -> str:
    return (
        "# Perfil\n\n"
        "## Identidade\n\n"
        "- Nome: Pedro\n"
        "- Cargo: Desenvolvedor Full Stack\n\n"
        "## Foco profissional\n\n"
        "- Backend Engineering\n"
        "- Python\n\n"
        "## Experiências que posso compartilhar\n\n"
        "- Projetos pessoais autorizados\n\n"
        "## O que não compartilhar\n\n"
        "- Informações confidenciais\n"
    )


# ---------------------------------------------------------------------------
# Perfil real do projeto (data/profile.md)
# ---------------------------------------------------------------------------


def test_profile_file_loads_with_required_focus_areas() -> None:
    context = load_profile()

    assert "Full Stack" in context.identity
    for area in REQUIRED_FOCUS_AREAS:
        assert area in context.focus_areas
    assert context.shareable  # seções opcionais preenchidas no arquivo inicial
    assert context.restrictions


# ---------------------------------------------------------------------------
# Perfis vazios, ausentes ou inconsistentes devem falhar antes do agente
# ---------------------------------------------------------------------------


def test_missing_profile_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ProfileError, match="Perfil não encontrado"):
        load_profile(tmp_path / "inexistente.md")


def test_empty_profile_raises(tmp_path: Path) -> None:
    path = write_profile(tmp_path, "   \n")

    with pytest.raises(ProfileError, match="Perfil vazio"):
        load_profile(path)


def test_profile_without_sections_raises(tmp_path: Path) -> None:
    path = write_profile(tmp_path, "Texto solto, sem seções.")

    with pytest.raises(ProfileError, match="nenhuma seção"):
        load_profile(path)


def test_profile_missing_required_section_raises(tmp_path: Path) -> None:
    path = write_profile(tmp_path, "## Identidade\n\n- Nome: Pedro\n")

    with pytest.raises(ProfileError, match="Foco profissional"):
        load_profile(path)


def test_profile_with_empty_focus_areas_raises(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path,
        "## Identidade\n\n- Nome: Pedro\n\n## Foco profissional\n\nTexto sem itens.\n",
    )

    with pytest.raises(ProfileError, match="Foco profissional"):
        load_profile(path)


def test_profile_with_empty_identity_value_raises(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path,
        "## Identidade\n\n- Nome:\n- Cargo: Desenvolvedor\n\n## Foco profissional\n\n- Python\n",
    )

    with pytest.raises(ProfileError, match="Identidade"):
        load_profile(path)


def test_profile_with_placeholder_identity_raises(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path,
        "## Identidade\n\n- Nome: (preencher)\n\n## Foco profissional\n\n- Python\n",
    )

    with pytest.raises(ProfileError, match="placeholder"):
        load_profile(path)


def test_profile_with_placeholder_focus_area_raises(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path,
        "## Identidade\n\n- Nome: Pedro\n\n## Foco profissional\n\n- TODO\n",
    )

    with pytest.raises(ProfileError, match="Foco profissional"):
        load_profile(path)


# ---------------------------------------------------------------------------
# Montagem do bloco e integração com o agente
# ---------------------------------------------------------------------------


def sample_profile() -> ProfileContext:
    return ProfileContext(
        raw=valid_profile_markdown(),
        identity="- Nome: Pedro\n- Cargo: Desenvolvedor Full Stack",
        focus_areas=("Backend Engineering", "Python", "AWS"),
        shareable="- Projetos pessoais autorizados",
        restrictions="- Informações confidenciais",
    )


def test_build_profile_block_includes_context() -> None:
    block = build_profile_block(sample_profile())

    assert "PERFIL DO AUTOR" in block
    assert "- Nome: Pedro" in block
    assert "- Backend Engineering" in block
    assert "- Python" in block
    assert "- AWS" in block
    assert "Experiências que pode compartilhar" in block
    assert "Não compartilhar" in block


def test_build_profile_block_omits_empty_optional_sections() -> None:
    context = ProfileContext(raw="", identity="- Nome: Pedro", focus_areas=("Python",))

    block = build_profile_block(context)

    assert "Experiências que pode compartilhar" not in block
    assert "Não compartilhar" not in block


def test_build_system_prompts_combines_rules_and_profile() -> None:
    prompts = build_system_prompts(sample_profile())

    assert len(prompts) == 2
    assert prompts[0].startswith("# System Prompt")
    assert "PERFIL DO AUTOR" in prompts[1]
    assert "Backend Engineering" in prompts[1]


def test_generate_post_wraps_profile_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Perfil vazio/inconsistente deve virar falha clara de geração."""

    def broken_profile(path: object = None) -> ProfileContext:
        raise ProfileError("Perfil vazio")

    monkeypatch.setattr(agent_module, "load_profile", broken_profile)
    monkeypatch.setattr(agent_module, "get_settings", lambda: Settings(groq_api_key="test"))

    with pytest.raises(PostGenerationError, match="preparação"):
        generate_post("python")
