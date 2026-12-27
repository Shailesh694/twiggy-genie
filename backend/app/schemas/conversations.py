"""Conversation API schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=160)


class ConversationPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str | None
    is_archived: bool
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime | None


class ConversationMessagePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sequence: int
    role: str
    content: str | None
    tool_call_id: str | None
    tool_name: str | None
    provider: str | None
    model: str | None
    created_at: datetime


class ConversationDetail(BaseModel):
    conversation: ConversationPublic
    messages: list[ConversationMessagePublic]