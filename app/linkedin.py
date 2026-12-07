"""Publicação oficial no LinkedIn (API oficial — Posts API).

Referências (documentação oficial, consultada em dez/2026):
- Posts API: `POST https://api.linkedin.com/rest/posts` (substitui ugcPosts),
  com headers obrigatórios `LinkedIn-Version: {YYYYMM}` e
  `X-Restli-Protocol-Version: 2.0.0`; uma criação bem-sucedida responde
  `201` com o URN do post no header `x-restli-id`.
- Permissão para postar como membro: `w_member_social` (produto self-serve
  "Share on LinkedIn" no Developer Portal — sem revisão de parceiro).
- OAuth 2.0 (authorization code):
    * autorização: https://www.linkedin.com/oauth/v2/authorization
    * token:       https://www.linkedin.com/oauth/v2/accessToken (form-urlencoded)
    * identidade:  GET https://api.linkedin.com/v2/userinfo (OIDC, campo `sub`)
  Escopos: `openid profile w_member_social`.

Nenhum uso de Selenium/Playwright/cookies: tudo via API oficial. Tokens
nunca aparecem em logs ou mensagens de erro (apenas status + corpo da
resposta da API, que não contém credenciais).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from app.config import Settings, get_settings
from app.models import STATUS_APPROVED, Post

API_BASE = "https://api.linkedin.com"
POSTS_URL = f"{API_BASE}/rest/posts"
USERINFO_URL = f"{API_BASE}/v2/userinfo"

AUTHORIZATION_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"

RESTLI_PROTOCOL_VERSION = "2.0.0"
DEFAULT_API_VERSION = "202611"
OAUTH_SCOPES: tuple[str, ...] = ("openid", "profile", "w_member_social")

DEFAULT_REDIRECT_URI = "http://localhost:8080/callback"
PERSON_URN_PREFIX = "urn:li:person:"


class LinkedInError(RuntimeError):
    """Falha na integração com o LinkedIn (configuração, autenticação ou API)."""


@dataclass(frozen=True)
class PublishResult:
    """Resultado de uma publicação real na API oficial."""

    urn: str
    raw_status: int = 201


@dataclass(frozen=True)
class TokenResult:
    """Tokens retornados pelo endpoint OAuth."""

    access_token: str
    expires_in: int = 0
    refresh_token: str = ""


# ---------------------------------------------------------------------------
# Validações editoriais de segurança
# ---------------------------------------------------------------------------


def validate_for_publication(post: Post, settings: Settings) -> None:
    """Aplica todas as guardas de segurança antes de qualquer chamada.

    Nunca publica se:
    - o modo de publicação não for `live` (configuração explícita);
    - o post não estiver aprovado (status persistido);
    - o usuário que aprovou não for o autorizado (ou não estiver registrado);
    - o post já estiver publicado;
    - o conteúdo estiver vazio;
    - as credenciais estiverem ausentes/inválidas.
    """
    if settings.publication_mode != "live":
        raise LinkedInError(
            f"PUBLICATION_MODE='{settings.publication_mode}': publicação real bloqueada. "
            "Defina PUBLICATION_MODE=live explicitamente para publicar de verdade."
        )
    if post.status != STATUS_APPROVED:
        raise LinkedInError(f"Post #{post.id} não está aprovado (status: {post.status}).")
    if post.approved_by is None:
        raise LinkedInError(f"Post #{post.id} não tem aprovação registrada no banco.")
    if post.approved_by != settings.discord_approved_user_id:
        raise LinkedInError(
            f"Post #{post.id} foi aprovado por um usuário não autorizado."
        )
    if post.published_at is not None or post.linkedin_urn:
        raise LinkedInError(f"Post #{post.id} já foi publicado.")
    if not post.full_text.strip():
        raise LinkedInError(f"Post #{post.id} está com conteúdo vazio.")
    if not settings.linkedin_access_token:
        raise LinkedInError("LINKEDIN_ACCESS_TOKEN ausente no .env.")
    author_urn = settings.linkedin_author_urn
    if not author_urn or not author_urn.startswith(PERSON_URN_PREFIX):
        raise LinkedInError(
            "LINKEDIN_AUTHOR_URN ausente ou inválido "
            "(esperado urn:li:person:{id} do membro autenticado)."
        )


# ---------------------------------------------------------------------------
# Publicação (Posts API oficial)
# ---------------------------------------------------------------------------


def build_post_payload(post: Post, author_urn: str) -> dict:
    """Corpo oficial de um post de texto (organic) para a Posts API."""
    return {
        "author": author_urn,
        "commentary": post.full_text,
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }


def _default_client() -> Any:
    import requests

    return requests


def _extract_urn(response: Any) -> str:
    """Extrai o URN do post: header x-restli-id (oficial) ou corpo JSON."""
    header = response.headers.get("x-restli-id") or response.headers.get("X-Restli-Id")
    if header:
        return str(header).strip()
    try:
        body = response.json()
    except Exception:
        return ""
    if isinstance(body, dict):
        value = body.get("id") or body.get("urn")
        if value:
            return str(value)
    return ""


def _error_snippet(response: Any) -> str:
    """Mensagem curta do corpo da API (sem expor credenciais)."""
    try:
        body = response.json()
    except Exception:
        return str(getattr(response, "text", ""))[:200].strip()
    if isinstance(body, dict):
        return str(body.get("message") or body)[:300].strip()
    return str(body)[:300].strip()


def _map_http_error(response: Any) -> LinkedInError:
    status = response.status_code
    snippet = _error_snippet(response)
    if status == 401:
        return LinkedInError(
            "Autenticação recusada (401): LINKEDIN_ACCESS_TOKEN inválido ou expirado. "
            "Reautorize com 'python -m app.main linkedin-auth' e atualize o .env."
        )
    if status == 403:
        return LinkedInError(
            "Acesso negado (403): confira se o app tem o produto 'Share on LinkedIn' "
            "(escopo w_member_social) no Developer Portal e se LINKEDIN_AUTHOR_URN "
            f"pertence ao membro autorizado. {snippet}"
        )
    if status == 429:
        return LinkedInError(
            "Limite de requisições (429): aguarde antes de tentar de novo "
            f"(limite do Share on LinkedIn: 150 posts/membro/dia). {snippet}"
        )
    if status in (400, 422):
        return LinkedInError(f"Requisição rejeitada ({status}): {snippet}")
    if status >= 500:
        return LinkedInError(f"Erro do lado do LinkedIn ({status}): {snippet}")
    return LinkedInError(f"Resposta inesperada da API ({status}): {snippet}")


def publish_post(
    post: Post,
    *,
    settings: Settings | None = None,
    client: Any = None,
) -> PublishResult:
    """Publica o post aprovado na API oficial e devolve o URN criado.

    O parâmetro `client` permite injetar um cliente HTTP falso nos testes;
    por padrão, `requests` é usado. Nenhum header de autenticação é
    registrado em logs ou mensagens de erro.
    """
    settings = settings or get_settings()
    client = client if client is not None else _default_client()
    validate_for_publication(post, settings)

    headers = {
        "Authorization": f"Bearer {settings.linkedin_access_token}",
        "Content-Type": "application/json",
        "X-Restli-Protocol-Version": RESTLI_PROTOCOL_VERSION,
        "LinkedIn-Version": settings.linkedin_api_version or DEFAULT_API_VERSION,
    }
    payload = build_post_payload(post, settings.linkedin_author_urn)

    try:
        response = client.post(POSTS_URL, json=payload, headers=headers, timeout=30)
    except Exception as exc:
        raise LinkedInError(f"Falha de conexão com a API do LinkedIn: {exc}") from exc

    if response.status_code != 201:
        raise _map_http_error(response)

    urn = _extract_urn(response)
    if not urn:
        raise LinkedInError(
            "Resposta inesperada da API do LinkedIn: nenhum identificador "
            "(x-restli-id) retornado para o post criado."
        )
    return PublishResult(urn=urn, raw_status=201)


# ---------------------------------------------------------------------------
# OAuth 2.0 (authorization code flow — terminal)
# ---------------------------------------------------------------------------


def build_authorization_url(client_id: str, redirect_uri: str, state: str) -> str:
    """URL de autorização com os escopos necessários para publicar."""
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "scope": " ".join(OAUTH_SCOPES),
    }
    return f"{AUTHORIZATION_URL}?{urlencode(params)}"


def _token_request(form: dict, client: Any) -> TokenResult:
    client = client if client is not None else _default_client()
    try:
        response = client.post(
            TOKEN_URL,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=30,
        )
    except Exception as exc:
        raise LinkedInError(f"Falha de conexão ao obter token: {exc}") from exc

    if response.status_code != 200:
        raise LinkedInError(f"OAuth falhou ({response.status_code}): {_error_snippet(response)}")
    try:
        data = response.json()
    except Exception as exc:
        raise LinkedInError("Resposta inesperada no endpoint de token (JSON inválido).") from exc
    access_token = str(data.get("access_token") or "")
    if not access_token:
        raise LinkedInError("Resposta inesperada no endpoint de token: access_token ausente.")
    return TokenResult(
        access_token=access_token,
        expires_in=int(data.get("expires_in") or 0),
        refresh_token=str(data.get("refresh_token") or ""),
    )


def exchange_code(
    code: str,
    redirect_uri: str,
    *,
    client_id: str,
    client_secret: str,
    client: Any = None,
) -> TokenResult:
    """Troca o código de autorização por tokens (grant_type=authorization_code)."""
    return _token_request(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        client,
    )


def refresh_access_token(
    refresh_token: str,
    *,
    client_id: str,
    client_secret: str,
    client: Any = None,
) -> TokenResult:
    """Renova o access token (grant_type=refresh_token)."""
    return _token_request(
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        client,
    )


def fetch_member_urn(access_token: str, *, client: Any = None) -> str:
    """URN do membro autenticado (urn:li:person:{sub}) via userinfo (OIDC)."""
    client = client if client is not None else _default_client()
    try:
        response = client.get(
            USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}, timeout=30
        )
    except Exception as exc:
        raise LinkedInError(f"Falha de conexão ao consultar identidade: {exc}") from exc
    if response.status_code != 200:
        raise LinkedInError(
            f"Não foi possível obter o id do membro ({response.status_code}): "
            f"{_error_snippet(response)}"
        )
    try:
        sub = str((response.json() or {}).get("sub") or "").strip()
    except Exception as exc:
        raise LinkedInError("Resposta inesperada no userinfo (JSON inválido).") from exc
    if not sub:
        raise LinkedInError("Resposta inesperada no userinfo: campo 'sub' ausente.")
    return f"{PERSON_URN_PREFIX}{sub}"
