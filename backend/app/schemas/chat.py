"""Chat request and response schemas."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class ChatTurnRequest(BaseModel):
    conversation_id: UUID | None = None
    message: str = Field(min_length=1, max_length=4000)


class ChatToolEvent(BaseModel):
    tool: str
    status: str


class ChatTurnResponse(BaseModel):
    conversation_id: UUID
    message: str
    created: bool
    tool_events: list[ChatToolEvent] = Field(default_factory=list)
