"""Testes da integração oficial com o LinkedIn (app.linkedin) — HTTP falsos."""

from datetime import datetime, timezone

import pytest

from app.config import Settings
from app.database import create_db_engine, get_post, init_db, make_session_factory, mark_linkedin_published, save_generated_post
from app.linkedin import (
    DEFAULT_API_VERSION,
    OAUTH_SCOPES,
    POSTS_URL,
    TOKEN_URL,
    USERINFO_URL,
    LinkedInError,
    PublishResult,
    build_authorization_url,
    build_post_payload,
    exchange_code,
    fetch_member_urn,
    publish_post,
    refresh_access_token,
    validate_for_publication,
)
from app.models import STATUS_APPROVED, STATUS_PENDING, Post
from tests.test_content import valid_post_data


class FakeResponse:
    def __init__(
        self,
        status_code: int = 201,
        headers: dict | None = None,
        json_data: object = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._json = json_data
        self.text = text

    def json(self) -> object:
        if self._json is None:
            raise ValueError("sem corpo JSON")
        return self._json


class FakeClient:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    def post(self, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append((url, dict(kwargs)))
        return self.response

    def get(self, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append((url, dict(kwargs)))
        return self.response


def live_settings(**overrides: object) -> Settings:
    data: dict = {
        "publication_mode": "live",
        "discord_approved_user_id": 4242,
        "linkedin_access_token": "LIAT_test_token",
        "linkedin_author_urn": "urn:li:person:999",
        "linkedin_api_version": DEFAULT_API_VERSION,
    }
    data.update(overrides)
    return Settings(**data)


def approved_post(**overrides: object) -> Post:
    data = valid_post_data()
    post = Post(
        title=data["title"],
        category=data["category"],
        topic=data["topic"],
        hook=data["hook"],
        body=data["body"],
        conclusion=data["conclusion"],
        discussion_question=data["discussion_question"],
        hashtags='["arquitetura", "backend", "systemdesign"]',
        sources='["Fonte 1"]',
        status=STATUS_APPROVED,
        approved_by=4242,
        created_at=datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc),
    )
    for key, value in overrides.items():
        setattr(post, key, value)
    return post


URN = "urn:li:share:6844785523593134080"


# ---------------------------------------------------------------------------
# Guardas de segurança — nunca publicar quando não deve
# ---------------------------------------------------------------------------


def test_publish_success_returns_urn_and_official_request() -> None:
    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))
    post = approved_post()

    result = publish_post(post, settings=live_settings(), client=client)

    assert result.urn == URN
    assert result.raw_status == 201
    url, kwargs = client.calls[0]
    assert url == POSTS_URL
    headers = kwargs["headers"]
    assert headers["Authorization"] == "Bearer LIAT_test_token"
    assert headers["Content-Type"] == "application/json"
    assert headers["X-Restli-Protocol-Version"] == "2.0.0"
    assert headers["LinkedIn-Version"] == DEFAULT_API_VERSION
    payload = kwargs["json"]
    assert payload == build_post_payload(post, "urn:li:person:999")
    assert payload["author"] == "urn:li:person:999"
    assert payload["commentary"] == post.full_text
    assert payload["visibility"] == "PUBLIC"
    assert payload["lifecycleState"] == "PUBLISHED"
    assert payload["distribution"]["feedDistribution"] == "MAIN_FEED"


def test_publish_refuses_mock_mode() -> None:
    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))

    with pytest.raises(LinkedInError, match="PUBLICATION_MODE"):
        publish_post(approved_post(), settings=live_settings(publication_mode="mock"), client=client)

    assert client.calls == []  # nenhuma chamada HTTP em modo mock


def test_publish_refuses_unapproved_post() -> None:
    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))
    post = approved_post(status=STATUS_PENDING)

    with pytest.raises(LinkedInError, match="não está aprovado"):
        publish_post(post, settings=live_settings(), client=client)

    assert client.calls == []


def test_publish_refuses_missing_approval_record() -> None:
    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))
    post = approved_post(approved_by=None)

    with pytest.raises(LinkedInError, match="aprovação não registrada|registrada"):
        publish_post(post, settings=live_settings(), client=client)


def test_publish_refuses_unauthorized_approver() -> None:
    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))
    post = approved_post(approved_by=1111)

    with pytest.raises(LinkedInError, match="não autorizado"):
        publish_post(post, settings=live_settings(), client=client)


def test_publish_refuses_already_published() -> None:
    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))
    post = approved_post(linkedin_urn=URN)

    with pytest.raises(LinkedInError, match="já foi publicado"):
        publish_post(post, settings=live_settings(), client=client)

    assert client.calls == []


def test_publish_refuses_empty_content() -> None:
    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))
    post = approved_post(hook="", body="", conclusion="", discussion_question="  ")

    with pytest.raises(LinkedInError, match="conteúdo vazio"):
        publish_post(post, settings=live_settings(), client=client)

    assert client.calls == []


def test_publish_requires_token_and_author_urn() -> None:
    with pytest.raises(LinkedInError, match="LINKEDIN_ACCESS_TOKEN"):
        publish_post(approved_post(), settings=live_settings(linkedin_access_token=""), client=FakeClient(FakeResponse(201)))

    with pytest.raises(LinkedInError, match="LINKEDIN_AUTHOR_URN"):
        publish_post(
            approved_post(),
            settings=live_settings(linkedin_author_urn="pedro"),
            client=FakeClient(FakeResponse(201)),
        )


# ---------------------------------------------------------------------------
# Erros HTTP e respostas inesperadas (sem expor tokens)
# ---------------------------------------------------------------------------


def test_auth_failure_401_never_exposes_token() -> None:
    client = FakeClient(FakeResponse(401, json_data={"message": "EMPTY_ACCESS_TOKEN"}))

    with pytest.raises(LinkedInError) as exc_info:
        publish_post(approved_post(), settings=live_settings(), client=client)

    message = str(exc_info.value)
    assert "401" in message and "Reautorize" in message
    assert "LIAT_test_token" not in message  # token nunca aparece na mensagem


def test_access_denied_403_mentions_required_scope() -> None:
    client = FakeClient(FakeResponse(403, json_data={"message": "ACCESS_DENIED"}))

    with pytest.raises(LinkedInError, match="w_member_social"):
        publish_post(approved_post(), settings=live_settings(), client=client)


def test_rate_limit_429() -> None:
    client = FakeClient(FakeResponse(429, json_data={"message": "TOO_MANY_REQUESTS"}))

    with pytest.raises(LinkedInError, match="429"):
        publish_post(approved_post(), settings=live_settings(), client=client)


def test_validation_error_422_includes_api_message() -> None:
    client = FakeClient(FakeResponse(422, json_data={"message": "commentary é obrigatório"}))

    with pytest.raises(LinkedInError, match="commentary é obrigatório"):
        publish_post(approved_post(), settings=live_settings(), client=client)


def test_server_error_500() -> None:
    client = FakeClient(FakeResponse(500, text="boom"))

    with pytest.raises(LinkedInError, match="500"):
        publish_post(approved_post(), settings=live_settings(), client=client)


def test_unexpected_success_without_urn() -> None:
    client = FakeClient(FakeResponse(201, json_data={}))

    with pytest.raises(LinkedInError, match="nenhum identificador"):
        publish_post(approved_post(), settings=live_settings(), client=client)


def test_connection_failure_is_wrapped() -> None:
    class BrokenClient:
        def post(self, *args: object, **kwargs: object) -> FakeResponse:
            raise ConnectionError("sem rede")

    with pytest.raises(LinkedInError, match="Falha de conexão"):
        publish_post(approved_post(), settings=live_settings(), client=BrokenClient())


def test_urn_fallback_from_body_json() -> None:
    client = FakeClient(FakeResponse(201, json_data={"id": "urn:li:ugcPost:777"}))

    result = publish_post(approved_post(), settings=live_settings(), client=client)

    assert result.urn == "urn:li:ugcPost:777"


# ---------------------------------------------------------------------------
# Persistência: URN registrado e publicação duplicada impedida
# ---------------------------------------------------------------------------


@pytest.fixture()
def factory(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'linkedin.db'}")
    init_db(engine)
    return make_session_factory(engine)


def test_mark_linkedin_published_persists_urn(factory) -> None:
    with factory() as session:
        record = save_generated_post(session, make_generated())
        post_id = record.id

    with factory() as session:
        post = get_post(session, post_id)
        post.status = STATUS_APPROVED
        post.approved_by = 4242
        session.commit()

    with factory() as session:
        post = get_post(session, post_id)
        marked = mark_linkedin_published(session, post, URN)

    assert marked is not None
    with factory() as session:
        saved = get_post(session, post_id)
        assert saved.linkedin_urn == URN
        assert saved.published_at is not None


def test_mark_linkedin_published_blocks_duplicates(factory) -> None:
    with factory() as session:
        record = save_generated_post(session, make_generated())
        post_id = record.id

    with factory() as session:
        mark_linkedin_published(session, get_post(session, post_id), URN)

    with factory() as session:
        second = mark_linkedin_published(session, get_post(session, post_id), "urn:li:share:outro")

    assert second is None  # segunda tentativa é ignorada
    with factory() as session:
        assert get_post(session, post_id).linkedin_urn == URN


def test_publish_twice_is_refused_by_guard(factory) -> None:
    with factory() as session:
        record = save_generated_post(session, make_generated())
        post_id = record.id

    with factory() as session:
        post = get_post(session, post_id)
        post.status = STATUS_APPROVED
        post.approved_by = 4242
        session.commit()

    client = FakeClient(FakeResponse(201, headers={"x-restli-id": URN}))
    with factory() as session:
        result = publish_post(get_post(session, post_id), settings=live_settings(), client=client)

    with factory() as session:
        mark_linkedin_published(session, get_post(session, post_id), result.urn)

    with factory() as session:
        with pytest.raises(LinkedInError, match="já foi publicado"):
            publish_post(get_post(session, post_id), settings=live_settings(), client=FakeClient(FakeResponse(201, headers={"x-restli-id": URN})))


def make_generated():
    from app.content import GeneratedPost

    return GeneratedPost.model_validate(valid_post_data())


# ---------------------------------------------------------------------------
# OAuth 2.0 (URL de autorização, troca de código, refresh, identidade)
# ---------------------------------------------------------------------------


def test_authorization_url_contains_scopes_and_state() -> None:
    url = build_authorization_url("meu_client_id", "http://localhost:8080/callback", "state123")

    assert url.startswith("https://www.linkedin.com/oauth/v2/authorization?")
    assert "client_id=meu_client_id" in url
    assert "state=state123" in url
    assert "response_type=code" in url
    assert "openid+profile+w_member_social" in url
    assert set(OAUTH_SCOPES) == {"openid", "profile", "w_member_social"}


def test_exchange_code_success_sends_form_encoded() -> None:
    client = FakeClient(
        FakeResponse(200, json_data={"access_token": "LIAT_novo", "expires_in": 5184000, "refresh_token": "LRT_1"})
    )

    tokens = exchange_code(
        "codigo123",
        "http://localhost:8080/callback",
        client_id="cid",
        client_secret="segredo",
        client=client,
    )

    assert tokens.access_token == "LIAT_novo"
    assert tokens.refresh_token == "LRT_1"
    url, kwargs = client.calls[0]
    assert url == TOKEN_URL
    form = kwargs["data"]
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == "codigo123"
    assert form["redirect_uri"] == "http://localhost:8080/callback"
    assert form["client_id"] == "cid"
    assert form["client_secret"] == "segredo"


def test_exchange_code_failure() -> None:
    client = FakeClient(FakeResponse(400, json_data={"error": "invalid_grant"}))

    with pytest.raises(LinkedInError, match="invalid_grant"):
        exchange_code(
            "ruim", "http://localhost:8080/callback",
            client_id="cid", client_secret="segredo", client=client,
        )


def test_exchange_code_without_access_token_is_unexpected() -> None:
    client = FakeClient(FakeResponse(200, json_data={"outro": "campo"}))

    with pytest.raises(LinkedInError, match="access_token ausente"):
        exchange_code(
            "ok", "http://localhost:8080/callback",
            client_id="cid", client_secret="segredo", client=client,
        )


def test_refresh_access_token_sends_refresh_grant() -> None:
    client = FakeClient(FakeResponse(200, json_data={"access_token": "LIAT_renovado", "expires_in": 5184000}))

    tokens = refresh_access_token(
        "LRT_antigo", client_id="cid", client_secret="segredo", client=client
    )

    assert tokens.access_token == "LIAT_renovado"
    form = client.calls[0][1]["data"]
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == "LRT_antigo"


def test_fetch_member_urn_from_oidc_sub() -> None:
    client = FakeClient(FakeResponse(200, json_data={"sub": "777", "name": "Pedro"}))

    urn = fetch_member_urn("LIAT_test_token", client=client)

    assert urn == "urn:li:person:777"
    url, kwargs = client.calls[0]
    assert url == USERINFO_URL
    assert kwargs["headers"]["Authorization"] == "Bearer LIAT_test_token"


def test_fetch_member_urn_failure() -> None:
    client = FakeClient(FakeResponse(401, json_data={"message": "token ruim"}))

    with pytest.raises(LinkedInError, match="401"):
        fetch_member_urn("token", client=client)


def test_validate_for_publication_returns_clean_errors() -> None:
    post = approved_post(status=STATUS_PENDING)

    with pytest.raises(LinkedInError, match="não está aprovado"):
        validate_for_publication(post, live_settings())


def test_redirect_uri_is_configurable() -> None:
    """A redirect URI deve vir do .env (com padrão localhost)."""
    assert Settings().linkedin_redirect_uri == "http://localhost:8080/callback"

    custom = Settings.from_env({"LINKEDIN_REDIRECT_URI": "http://localhost:8080/outra"})

    assert custom.linkedin_redirect_uri == "http://localhost:8080/outra"
    url = build_authorization_url("cid", custom.linkedin_redirect_uri, "s1")

    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8080%2Foutra" in url


def test_publish_result_dataclass_shape() -> None:
    result = PublishResult(urn=URN)

    assert result.urn == URN
    assert result.raw_status == 201
