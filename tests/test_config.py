"""Testes da configuração centralizada."""

import pytest

from app.config import Settings


def test_settings_defaults() -> None:
    """Valores padrão devem refletir o `.env.example`."""
    settings = Settings()

    assert settings.timezone == "America/Sao_Paulo"
    assert settings.groq_model == "openai/gpt-oss-120b"
    assert settings.post_hour == 7
    assert settings.post_minute == 0
    assert settings.database_url == "sqlite:///data/linkedin.db"
    assert settings.publication_mode == "mock"


def test_from_env_parses_values() -> None:
    """Valores do ambiente devem ser lidos e convertidos corretamente."""
    env = {
        "GROQ_API_KEY": "gsk_test",
        "TAVILY_API_KEY": "tvly_test",
        "DISCORD_CHANNEL_ID": "123456789",
        "DISCORD_APPROVED_USER_ID": "987654321",
        "POST_HOUR": "8",
        "POST_MINUTE": "30",
        "PUBLICATION_MODE": "live",
    }

    settings = Settings.from_env(env)

    assert settings.groq_api_key == "gsk_test"
    assert settings.tavily_api_key == "tvly_test"
    assert settings.discord_channel_id == 123456789
    assert settings.discord_approved_user_id == 987654321
    assert settings.post_hour == 8
    assert settings.post_minute == 30
    assert settings.publication_mode == "live"


def test_from_env_ignores_empty_values() -> None:
    """Variáveis vazias devem cair nos valores padrão."""
    env = {"POST_HOUR": "", "POST_MINUTE": "  ", "DISCORD_CHANNEL_ID": ""}

    settings = Settings.from_env(env)

    assert settings.post_hour == 7
    assert settings.post_minute == 0
    assert settings.discord_channel_id is None


def test_from_env_rejects_invalid_publication_mode() -> None:
    """Modo de publicação inválido deve falhar rápido."""
    with pytest.raises(ValueError, match="PUBLICATION_MODE"):
        Settings.from_env({"PUBLICATION_MODE": "auto"})


def test_from_env_rejects_invalid_post_hour() -> None:
    """Horário fora do intervalo válido deve falhar rápido."""
    with pytest.raises(ValueError, match="POST_HOUR"):
        Settings.from_env({"POST_HOUR": "25"})


def test_from_env_rejects_empty_groq_model() -> None:
    """GROQ_MODEL vazio deve falhar rápido na configuração."""
    with pytest.raises(ValueError, match="GROQ_MODEL"):
        Settings.from_env({"GROQ_MODEL": " "})


def test_from_env_rejects_invalid_timezone() -> None:
    """Timezone inexistente deve falhar rápido (o agendador depende dele)."""
    with pytest.raises(ValueError, match="TIMEZONE"):
        Settings.from_env({"TIMEZONE": "Marte/Crato"})
