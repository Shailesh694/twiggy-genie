"""Conversation creation and history endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.models.identity import User
from backend.app.schemas.conversations import (
    ConversationCreateRequest,
    ConversationDetail,
    ConversationMessagePublic,
    ConversationPublic,
)
from backend.app.services.auth import get_current_user
from backend.app.services.conversations import (
    backfill_conversation_titles,
    create_conversation,
    get_conversation_messages,
    get_owned_conversation,
    list_conversations,
)


router = APIRouter(
    prefix="/api/conversations",
    tags=["Conversations"],
)


@router.post(
    "",
    response_model=ConversationPublic,
    status_code=status.HTTP_201_CREATED,
)
def create(
    payload: ConversationCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConversationPublic:
    conversation = create_conversation(
        db,
        current_user,
        title=payload.title,
    )
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get(
    "",
    response_model=list[ConversationPublic],
)
def list_all(
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ConversationPublic]:
    # Lazily title conversations created before automatic titles existed.
    if backfill_conversation_titles(db, current_user):
        db.commit()

    return list_conversations(
        db,
        current_user,
        limit=limit,
    )


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetail,
)
def get_one(
    conversation_id: UUID,
    message_limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConversationDetail:
    conversation = get_owned_conversation(
        db,
        current_user,
        conversation_id,
    )
    messages = get_conversation_messages(
        db,
        current_user,
        conversation_id,
        limit=message_limit,
    )

    return ConversationDetail(
        conversation=conversation,
        messages=[
            ConversationMessagePublic.model_validate(message)
            for message in messages
        ],
    )