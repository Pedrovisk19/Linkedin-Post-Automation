"""Configuração centralizada do ambiente.

Carrega as variáveis do arquivo `.env` (via python-dotenv) e expõe um
objeto `Settings` imutável consumido por toda a aplicação. Nenhum outro
módulo deve ler variáveis de ambiente diretamente: sempre importe
`get_settings` daqui.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Mapping
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

_VALID_PUBLICATION_MODES = {"mock", "live"}


def _to_int(value: str | None, default: int | None = None) -> int | None:
    """Converte `value` em inteiro; devolve `default` se ausente ou inválido."""
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Valores de configuração da aplicação (imutáveis)."""

    # IA (Groq + Tavily)
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    tavily_api_key: str = ""

    # Discord (aprovação)
    discord_bot_token: str = ""
    discord_channel_id: int | None = None
    discord_approved_user_id: int | None = None

    # LinkedIn (publicação)
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    linkedin_access_token: str = ""
    linkedin_author_urn: str = ""
    linkedin_refresh_token: str = ""
    linkedin_api_version: str = "202611"
    linkedin_redirect_uri: str = "http://localhost:8080/callback"

    # Agendamento
    timezone: str = "America/Sao_Paulo"
    post_hour: int = 7
    post_minute: int = 0

    # Infraestrutura
    database_url: str = "sqlite:///data/linkedin.db"
    publication_mode: str = "mock"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Cria as configurações a partir de variáveis de ambiente.

        Passar `env` explicitamente (dicionário) facilita os testes; em
        produção, `env=None` lê `os.environ`, já carregado do `.env`.
        """
        source = os.environ if env is None else env

        settings = cls(
            groq_api_key=source.get("GROQ_API_KEY", ""),
            groq_model=source.get("GROQ_MODEL", "openai/gpt-oss-120b"),
            tavily_api_key=source.get("TAVILY_API_KEY", ""),
            discord_bot_token=source.get("DISCORD_BOT_TOKEN", ""),
            discord_channel_id=_to_int(source.get("DISCORD_CHANNEL_ID")),
            discord_approved_user_id=_to_int(source.get("DISCORD_APPROVED_USER_ID")),
            linkedin_client_id=source.get("LINKEDIN_CLIENT_ID", ""),
            linkedin_client_secret=source.get("LINKEDIN_CLIENT_SECRET", ""),
            linkedin_access_token=source.get("LINKEDIN_ACCESS_TOKEN", ""),
            linkedin_author_urn=source.get("LINKEDIN_AUTHOR_URN", ""),
            linkedin_refresh_token=source.get("LINKEDIN_REFRESH_TOKEN", ""),
            linkedin_api_version=source.get("LINKEDIN_API_VERSION", "202611"),
            linkedin_redirect_uri=source.get(
                "LINKEDIN_REDIRECT_URI", "http://localhost:8080/callback"
            ),
            timezone=source.get("TIMEZONE", "America/Sao_Paulo"),
            post_hour=_to_int(source.get("POST_HOUR"), default=7),
            post_minute=_to_int(source.get("POST_MINUTE"), default=0),
            database_url=source.get("DATABASE_URL", "sqlite:///data/linkedin.db"),
            publication_mode=source.get("PUBLICATION_MODE", "mock"),
        )
        settings._validate()
        return settings

    def _validate(self) -> None:
        """Aplica validações simples sobre os valores de configuração."""
        if self.publication_mode not in _VALID_PUBLICATION_MODES:
            raise ValueError(
                f"PUBLICATION_MODE inválido: '{self.publication_mode}'. "
                f"Valores aceitos: {sorted(_VALID_PUBLICATION_MODES)}."
            )
        if not self.groq_model.strip():
            raise ValueError("GROQ_MODEL não pode ser vazio.")
        try:
            ZoneInfo(self.timezone)
        except Exception as exc:
            raise ValueError(f"TIMEZONE inválido: '{self.timezone}'.") from exc
        if not 0 <= self.post_hour <= 23:
            raise ValueError("POST_HOUR deve estar entre 0 e 23.")
        if not 0 <= self.post_minute <= 59:
            raise ValueError("POST_MINUTE deve estar entre 0 e 59.")


@lru_cache
def get_settings() -> Settings:
    """Retorna a instância única de configurações da aplicação."""
    return Settings.from_env()
