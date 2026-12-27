"""Authenticated Genie chat endpoints, including SSE progress streaming."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.app.agent.mcp_client import MCPUnavailable
from backend.app.agent.providers import (
    AllProvidersUnavailable,
    ProviderRequestRejected,
)
from backend.app.agent.service import run_chat_turn
from backend.app.database.session import get_db
from backend.app.models.identity import User
from backend.app.schemas.chat import (
    ChatTurnRequest,
    ChatTurnResponse,
)
from backend.app.services.auth import get_current_user


logger = logging.getLogger("twiggy.api.chat")

router = APIRouter(
    prefix="/api/chat",
    tags=["Genie Chat"],
)


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    scheme, separator, token = authorization.partition(" ")

    if (
        not separator
        or scheme.lower() != "bearer"
        or not token.strip()
    ):
        raise HTTPException(
            status_code=401,
            detail="A valid bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return token.strip()


def _sse_event(event: str, data: dict[str, Any]) -> str:
    """Encode one Server-Sent Event."""
    payload = json.dumps(
        data,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return f"event: {event}\ndata: {payload}\n\n"


@router.post(
    "/turn",
    response_model=ChatTurnResponse,
)
async def chat_turn(
    payload: ChatTurnRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChatTurnResponse:
    token = _bearer_token(request)

    try:
        result = await run_chat_turn(
            db,
            current_user,
            token,
            message=payload.message,
            conversation_id=payload.conversation_id,
        )
    except AllProvidersUnavailable:
        raise HTTPException(
            status_code=503,
            detail="Genie is temporarily unavailable. Please try again.",
        ) from None
    except ProviderRequestRejected:
        raise HTTPException(
            status_code=502,
            detail="Genie could not process that request. Please try again.",
        ) from None
    except MCPUnavailable:
        raise HTTPException(
            status_code=503,
            detail=(
                "The ordering service is temporarily unavailable. "
                "Please try again."
            ),
        ) from None

    return ChatTurnResponse(**result)


@router.post("/stream")
async def chat_stream(
    payload: ChatTurnRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    token = _bearer_token(request)

    async def event_stream():
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def publish(event: dict[str, Any]) -> None:
            await queue.put(event)

        async def execute_turn() -> dict[str, Any]:
            return await run_chat_turn(
                db,
                current_user,
                token,
                message=payload.message,
                conversation_id=payload.conversation_id,
                event_callback=publish,
            )

        task = asyncio.create_task(execute_turn())

        try:
            # This is a progress/event stream. Provider text is buffered
            # until completion so fallback responses are never mixed.
            yield ": connected\n\n"

            while not task.done() or not queue.empty():
                try:
                    item = await asyncio.wait_for(
                        queue.get(),
                        timeout=15.0,
                    )
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue

                event_name = item.get("event")
                event_data = item.get("data")

                if (
                    isinstance(event_name, str)
                    and isinstance(event_data, dict)
                ):
                    yield _sse_event(event_name, event_data)

            result = await task
            conversation_id = str(result["conversation_id"])

            yield _sse_event(
                "assistant_message",
                {
                    "conversation_id": conversation_id,
                    "message": result["message"],
                },
            )

            yield _sse_event(
                "done",
                {
                    "conversation_id": conversation_id,
                    "created": result["created"],
                    "tool_events": result["tool_events"],
                },
            )

        except AllProvidersUnavailable:
            yield _sse_event(
                "error",
                {
                    "code": "PROVIDERS_UNAVAILABLE",
                    "message": (
                        "Genie is temporarily unavailable. Please try again."
                    ),
                },
            )

        except ProviderRequestRejected:
            yield _sse_event(
                "error",
                {
                    "code": "PROVIDER_REQUEST_REJECTED",
                    "message": (
                        "Genie could not process that request. Please try again."
                    ),
                },
            )

        except MCPUnavailable:
            yield _sse_event(
                "error",
                {
                    "code": "MCP_UNAVAILABLE",
                    "message": (
                        "The ordering service is temporarily unavailable. "
                        "Please try again."
                    ),
                },
            )

        except HTTPException as exc:
            yield _sse_event(
                "error",
                {
                    "code": "REQUEST_FAILED",
                    "message": str(exc.detail),
                },
            )

        except asyncio.CancelledError:
            # Do not interrupt a potentially side-effecting MCP operation
            # just because the browser disconnected. Let the turn finish
            # while its database session remains available.
            try:
                await asyncio.shield(task)
            except Exception:
                logger.exception(
                    "Agent turn failed after the streaming client disconnected."
                )
            raise

        except Exception:
            logger.exception("Unexpected error during streamed chat turn.")
            yield _sse_event(
                "error",
                {
                    "code": "GENIE_ERROR",
                    "message": (
                        "The chat request could not be completed. "
                        "Please check your conversation before retrying."
                    ),
                },
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )