"""Tests for deterministic conversation titles and history backfill.

Titles are derived from trusted user text only, never from untrusted MCP
data, and without an extra LLM call.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.conversation import ConversationMessage
from backend.app.models.identity import AccountType, User
from backend.app.services.auth import get_current_user
from backend.app.services.conversations import (
    append_message,
    backfill_conversation_titles,
    create_conversation,
)
from backend.app.services.titles import derive_conversation_title


@pytest.fixture
def db_session():
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
    )
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def user(db_session: Session) -> User:
    user = User(account_type=AccountType.EVALUATION.value, is_active=True)
    db_session.add(user)
    db_session.flush()
    return user


def _add_message(
    db_session: Session,
    conversation_id,
    sequence: int,
    role: str,
    content: str | None,
) -> None:
    db_session.add(
        ConversationMessage(
            conversation_id=conversation_id,
            sequence=sequence,
            role=role,
            content=content,
        )
    )


# ---------- Pure derivation ----------


@pytest.mark.parametrize(
    "message",
    ["", "   ", "hi", "hello!", "thanks", "yes", "ok", "um", None],
)
def test_unusable_messages_have_no_title(message):
    assert derive_conversation_title(message) is None


def test_short_request_is_preserved_verbatim():
    assert derive_conversation_title("Spicy paneer wrap") == "Spicy paneer wrap"


def test_title_strips_leading_conversational_filler():
    assert derive_conversation_title("Can you find me a Jain meal?") == (
        "A Jain meal"
    )


def test_title_preserves_diet_and_budget_tokens():
    title = derive_conversation_title("Find a vegetarian dinner under 350")
    assert title == "Find a vegetarian dinner under 350"


def test_title_is_capped_at_seven_words():
    title = derive_conversation_title(
        "Find a vegetarian dinner without dairy under 350 that arrives quickly"
    )
    assert title is not None
    assert len(title.split()) <= 7


def test_title_drops_dangling_trailing_connector():
    assert derive_conversation_title("Pizza for dinner and") == (
        "Pizza for dinner"
    )


def test_title_strips_surrounding_punctuation():
    assert derive_conversation_title("Extra cheese pizza!") == "Extra cheese pizza"


def test_title_is_deterministic():
    message = "Order butter chicken with naan"
    assert derive_conversation_title(message) == derive_conversation_title(
        message
    )


def test_title_is_bounded_in_length():
    title = derive_conversation_title("a" * 500)
    assert title is not None
    assert len(title) <= 160


# ---------- Persistence on append ----------


def test_first_meaningful_user_message_sets_title(db_session, user):
    conversation = create_conversation(db_session, user)
    db_session.commit()

    append_message(
        db_session,
        user,
        conversation.id,
        role="user",
        content="Find a Jain meal nearby",
    )
    db_session.commit()
    db_session.refresh(conversation)

    assert conversation.title == "Find a Jain meal nearby"


def test_title_is_not_overwritten_by_later_messages(db_session, user):
    conversation = create_conversation(db_session, user)
    db_session.commit()

    append_message(
        db_session,
        user,
        conversation.id,
        role="user",
        content="Find a Jain meal nearby",
    )
    append_message(
        db_session,
        user,
        conversation.id,
        role="user",
        content="Actually show me something else",
    )
    db_session.commit()
    db_session.refresh(conversation)

    assert conversation.title == "Find a Jain meal nearby"


def test_manual_title_is_never_overwritten(db_session, user):
    conversation = create_conversation(db_session, user, title="Weekly lunch")
    db_session.commit()

    append_message(
        db_session,
        user,
        conversation.id,
        role="user",
        content="Find a Jain meal nearby",
    )
    db_session.commit()
    db_session.refresh(conversation)

    assert conversation.title == "Weekly lunch"


def test_greeting_then_request_sets_title_from_later_message(db_session, user):
    conversation = create_conversation(db_session, user)
    db_session.commit()

    append_message(
        db_session, user, conversation.id, role="user", content="hi"
    )
    db_session.commit()
    db_session.refresh(conversation)
    assert conversation.title is None

    append_message(
        db_session,
        user,
        conversation.id,
        role="user",
        content="Find a Jain meal nearby",
    )
    db_session.commit()
    db_session.refresh(conversation)
    assert conversation.title == "Find a Jain meal nearby"


def test_titles_are_not_derived_from_assistant_content(db_session, user):
    conversation = create_conversation(db_session, user)
    db_session.commit()

    append_message(
        db_session,
        user,
        conversation.id,
        role="assistant",
        content="Here are some restaurants you might like.",
    )
    db_session.commit()
    db_session.refresh(conversation)

    assert conversation.title is None


# ---------- Backfill ----------


def test_backfill_titles_existing_untitled_conversation(db_session, user):
    conversation = create_conversation(db_session, user)
    db_session.commit()

    _add_message(db_session, conversation.id, 1, "user", "hi")
    _add_message(
        db_session, conversation.id, 2, "user", "Find a Jain meal nearby"
    )
    db_session.flush()

    updated = backfill_conversation_titles(db_session, user)
    db_session.commit()
    db_session.refresh(conversation)

    assert updated == 1
    assert conversation.title == "Find a Jain meal nearby"


def test_backfill_skips_conversation_without_user_messages(db_session, user):
    conversation = create_conversation(db_session, user)
    db_session.commit()

    _add_message(db_session, conversation.id, 1, "assistant", "Welcome!")
    db_session.flush()

    updated = backfill_conversation_titles(db_session, user)

    assert updated == 0
    db_session.refresh(conversation)
    assert conversation.title is None


def test_backfill_does_not_overwrite_existing_title(db_session, user):
    conversation = create_conversation(db_session, user, title="Manual title")
    db_session.commit()

    _add_message(db_session, conversation.id, 1, "user", "Find food")
    db_session.flush()

    updated = backfill_conversation_titles(db_session, user)

    assert updated == 0
    db_session.refresh(conversation)
    assert conversation.title == "Manual title"


# ---------- API surface ----------


@pytest.fixture
def api_client(db_session, user):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: user

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def test_conversation_list_returns_backfilled_titles(
    api_client, db_session, user
):
    conversation = create_conversation(db_session, user)
    db_session.commit()

    _add_message(db_session, conversation.id, 1, "user", "hi")
    _add_message(
        db_session, conversation.id, 2, "user", "Find a Jain meal nearby"
    )
    db_session.flush()

    response = api_client.get("/api/conversations")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["title"] == "Find a Jain meal nearby"
