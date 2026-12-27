"""Regression tests for pending order-confirmation state preservation.

These tests pin the behaviour of ``_confirmation_details`` directly against a
real database session. They reproduce the reported defect where an unrelated
MCP tool call could erase a valid pending order confirmation, and they assert
the matching invalidation rules so a stale preview can never be reactivated.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from backend.app.agent.service import _confirmation_details
from backend.app.database.session import engine
from backend.app.models.conversation import Conversation, ToolExecution
from backend.app.models.identity import AccountType, User


_BASE_TIME = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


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
def conversation(db_session: Session) -> Conversation:
    user = User(account_type=AccountType.EVALUATION.value, is_active=True)
    db_session.add(user)
    db_session.flush()

    conversation = Conversation(user_id=user.id)
    db_session.add(conversation)
    db_session.flush()
    return conversation


def _add_execution(
    db: Session,
    conversation: Conversation,
    *,
    order: int,
    tool_name: str,
    status: str,
    arguments: dict | None = None,
    result: dict | None = None,
) -> ToolExecution:
    """Insert one tool execution with an explicit, monotonic creation time."""
    execution = ToolExecution(
        conversation_id=conversation.id,
        turn_id=uuid4(),
        round_index=0,
        tool_index=order,
        tool_name=tool_name,
        arguments=arguments or {},
        result=result,
        status=status,
        created_at=_BASE_TIME + timedelta(seconds=order),
    )
    db.add(execution)
    db.flush()
    return execution


def test_pending_preview_survives_a_later_unrelated_tool(
    db_session: Session,
    conversation: Conversation,
) -> None:
    confirmation_id = str(uuid4())

    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        arguments={"restaurant_id": "R001"},
        result={"confirmation_id": confirmation_id},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="view_cart",
        status="SUCCEEDED",
        arguments={"restaurant_id": "R001"},
        result={"version": 3},
    )

    assert _confirmation_details(db_session, conversation.id) == (
        confirmation_id,
        False,
    )


def test_high_value_pending_ack_survives_a_later_unrelated_tool(
    db_session: Session,
    conversation: Conversation,
) -> None:
    confirmation_id = str(uuid4())

    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={"confirmation_id": confirmation_id},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="place_order",
        status="SUCCEEDED",
        arguments={"confirmation_id": confirmation_id},
        result={"state": "AWAITING_HIGH_VALUE_ACK"},
    )
    _add_execution(
        db_session,
        conversation,
        order=2,
        tool_name="track_order",
        status="SUCCEEDED",
        result={"status": "PLACED"},
    )

    assert _confirmation_details(db_session, conversation.id) == (
        confirmation_id,
        True,
    )


def test_unrelated_tools_alone_do_not_create_a_pending_confirmation(
    db_session: Session,
    conversation: Conversation,
) -> None:
    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="search_restaurants",
        status="SUCCEEDED",
        result={"results": []},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="view_cart",
        status="SUCCEEDED",
        result={"version": 1},
    )

    assert _confirmation_details(db_session, conversation.id) is None


def test_placed_order_does_not_reactivate_an_older_preview(
    db_session: Session,
    conversation: Conversation,
) -> None:
    confirmation_id = str(uuid4())

    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={"confirmation_id": confirmation_id},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="place_order",
        status="SUCCEEDED",
        arguments={"confirmation_id": confirmation_id},
        result={"state": "PLACED"},
    )

    assert _confirmation_details(db_session, conversation.id) is None


def test_failed_placement_does_not_reactivate_an_older_preview(
    db_session: Session,
    conversation: Conversation,
) -> None:
    confirmation_id = str(uuid4())

    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={"confirmation_id": confirmation_id},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="place_order",
        status="FAILED",
        arguments={"confirmation_id": confirmation_id},
    )

    assert _confirmation_details(db_session, conversation.id) is None


def test_uncertain_placement_does_not_reactivate_an_older_preview(
    db_session: Session,
    conversation: Conversation,
) -> None:
    confirmation_id = str(uuid4())

    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={"confirmation_id": confirmation_id},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="place_order",
        status="UNKNOWN",
        arguments={"confirmation_id": confirmation_id},
    )

    assert _confirmation_details(db_session, conversation.id) is None


def test_pending_placement_is_not_yet_a_confirmation(
    db_session: Session,
    conversation: Conversation,
) -> None:
    confirmation_id = str(uuid4())

    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={"confirmation_id": confirmation_id},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="place_order",
        status="PENDING",
        arguments={"confirmation_id": confirmation_id},
    )

    assert _confirmation_details(db_session, conversation.id) is None


def test_newer_preview_supersedes_an_earlier_preview(
    db_session: Session,
    conversation: Conversation,
) -> None:
    older_confirmation = str(uuid4())
    newer_confirmation = str(uuid4())

    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={"confirmation_id": older_confirmation},
    )
    _add_execution(
        db_session,
        conversation,
        order=1,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={"confirmation_id": newer_confirmation},
    )

    assert _confirmation_details(db_session, conversation.id) == (
        newer_confirmation,
        False,
    )


def test_preview_without_confirmation_id_is_not_reused(
    db_session: Session,
    conversation: Conversation,
) -> None:
    _add_execution(
        db_session,
        conversation,
        order=0,
        tool_name="preview_order",
        status="SUCCEEDED",
        result={},
    )

    assert _confirmation_details(db_session, conversation.id) is None
