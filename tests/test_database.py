"""Testes da persistência (app.database) com SQLite em arquivo temporário."""

import pytest
from sqlalchemy.orm import sessionmaker

from app.content import GeneratedPost
from app.database import (
    create_db_engine,
    get_post,
    get_post_by_message_id,
    init_db,
    make_session_factory,
    mark_mock_published,
    save_generated_post,
    set_post_status,
)
from app.models import STATUS_APPROVED, STATUS_PENDING, STATUS_REJECTED, Post
from tests.test_content import valid_post_data


@pytest.fixture()
def factory(tmp_path) -> sessionmaker:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    return make_session_factory(engine)


def make_post() -> GeneratedPost:
    return GeneratedPost.model_validate(valid_post_data())


def test_save_and_read_roundtrip(factory: sessionmaker) -> None:
    with factory() as session:
        record = save_generated_post(
            session, make_post(), justification="Motivo", summary="Resumo", relevance_score=7.5
        )
        post_id = record.id

    with factory() as session:
        loaded = get_post(session, post_id)

    assert loaded is not None
    assert loaded.title == "Quando microsserviços valem a pena"
    assert loaded.category == "Arquitetura e System Design"
    assert loaded.status == STATUS_PENDING
    assert loaded.hashtag_list == ["arquitetura", "backend", "systemdesign"]
    assert len(loaded.source_list) == 2
    assert loaded.full_text == "\n\n".join(
        (loaded.hook, loaded.body, loaded.conclusion, loaded.discussion_question)
    )
    assert loaded.created_at is not None
    assert loaded.relevance_score == 7.5
    assert loaded.discord_message_id is None
    assert loaded.published_at is None


def test_message_id_lookup(factory: sessionmaker) -> None:
    with factory() as session:
        record = save_generated_post(session, make_post())
        record.discord_message_id = "12345"
        session.commit()
        post_id = record.id

    with factory() as session:
        found = get_post_by_message_id(session, "12345")
        assert found is not None and found.id == post_id
        assert get_post_by_message_id(session, "999") is None


def test_set_post_status_transitions(factory: sessionmaker) -> None:
    with factory() as session:
        record = save_generated_post(session, make_post())
        post_id = record.id

    with factory() as session:
        fresh = save_generated_post(session, make_post())
        with pytest.raises(ValueError, match="inválido"):
            set_post_status(session, fresh, "published")  # status alvo inválido

    with factory() as session:
        post = get_post(session, post_id)
        decided = set_post_status(session, post, STATUS_APPROVED)
        assert decided is not None and decided.status == STATUS_APPROVED

    with factory() as session:
        post = get_post(session, post_id)
        assert set_post_status(session, post, STATUS_REJECTED) is None  # já finalizado

    with factory() as session:
        other = save_generated_post(session, make_post())
        rejected = set_post_status(session, other, STATUS_REJECTED)
        assert rejected is not None and rejected.status == STATUS_REJECTED


def test_mark_mock_published(factory: sessionmaker) -> None:
    with factory() as session:
        record = save_generated_post(session, make_post())
        post_id = record.id

    with factory() as session:
        post = get_post(session, post_id)
        mark_mock_published(session, post)

    with factory() as session:
        assert get_post(session, post_id).published_at is not None


def test_in_memory_database_shares_connection() -> None:
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    factory = make_session_factory(engine)

    with factory() as session:
        record = save_generated_post(session, make_post())
        post_id = record.id

    with factory() as session:
        assert get_post(session, post_id) is not None
