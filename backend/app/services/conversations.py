"""User-isolated conversation and message persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models.conversation import (
    Conversation,
    ConversationMessage,
)
from backend.app.models.identity import User
from backend.app.services.titles import derive_conversation_title


def create_conversation(
    db: Session,
    user: User,
    *,
    title: str | None = None,
) -> Conversation:
    conversation = Conversation(
        user_id=user.id,
        title=title.strip() if title and title.strip() else None,
    )
    db.add(conversation)
    db.flush()
    return conversation


def list_conversations(
    db: Session,
    user: User,
    *,
    limit: int = 50,
) -> list[Conversation]:
    return list(
        db.scalars(
            select(Conversation)
            .where(
                Conversation.user_id == user.id,
                Conversation.is_archived.is_(False),
            )
            .order_by(
                Conversation.updated_at.desc(),
                Conversation.id,
            )
            .limit(limit)
        ).all()
    )


def get_owned_conversation(
    db: Session,
    user: User,
    conversation_id: UUID,
) -> Conversation:
    conversation = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
            Conversation.is_archived.is_(False),
        )
    )

    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    return conversation


def get_conversation_messages(
    db: Session,
    user: User,
    conversation_id: UUID,
    *,
    limit: int = 100,
) -> list[ConversationMessage]:
    get_owned_conversation(db, user, conversation_id)

    messages = db.scalars(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == conversation_id,
        )
        .order_by(ConversationMessage.sequence.desc())
        .limit(limit)
    ).all()

    return list(reversed(messages))


def append_message(
    db: Session,
    user: User,
    conversation_id: UUID,
    *,
    role: str,
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    tool_call_id: str | None = None,
    tool_name: str | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> ConversationMessage:
    """Append a message using a conversation-level lock for sequencing."""
    if role not in {"system", "user", "assistant", "tool"}:
        raise ValueError("Unsupported conversation message role.")

    conversation = db.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
            Conversation.is_archived.is_(False),
        )
        .with_for_update()
    )

    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    next_sequence = db.scalar(
        select(
            func.coalesce(
                func.max(ConversationMessage.sequence),
                0,
            ) + 1
        ).where(
            ConversationMessage.conversation_id == conversation_id
        )
    )

    message = ConversationMessage(
        conversation_id=conversation_id,
        sequence=next_sequence,
        role=role,
        content=content,
        tool_calls=tool_calls,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        provider=provider,
        model=model,
    )

    now = datetime.now(timezone.utc)
    conversation.last_message_at = now
    conversation.updated_at = now

    # Derive a title from the first meaningful user message only. Existing
    # titles (manual or previously derived) are never overwritten, and titles
    # are never derived from tool/assistant content or untrusted data.
    if role == "user" and conversation.title is None:
        derived_title = derive_conversation_title(content)
        if derived_title:
            conversation.title = derived_title

    db.add(message)
    db.flush()

    return message


def backfill_conversation_titles(
    db: Session,
    user: User,
    *,
    limit: int = 100,
    max_messages: int = 10,
) -> int:
    """Backfill titles for the user's untitled conversations.

    For each untitled conversation the earliest user messages are scanned
    until one yields a meaningful title. Conversations that have no suitable
    user message are left untouched. Returns the number of titles set.
    """
    conversations = db.scalars(
        select(Conversation)
        .where(
            Conversation.user_id == user.id,
            Conversation.is_archived.is_(False),
            Conversation.title.is_(None),
        )
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    ).all()

    updated = 0

    for conversation in conversations:
        contents = db.scalars(
            select(ConversationMessage.content)
            .where(
                ConversationMessage.conversation_id == conversation.id,
                ConversationMessage.role == "user",
                ConversationMessage.content.is_not(None),
            )
            .order_by(ConversationMessage.sequence.asc())
            .limit(max_messages)
        ).all()

        for content in contents:
            derived_title = derive_conversation_title(content)
            if derived_title:
                conversation.title = derived_title
                updated += 1
                break

    if updated:
        db.flush()

    return updated