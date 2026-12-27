"""Streaming event tests for agent tool activity and tool results."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.orm import Session

from backend.app.agent.providers import ProviderResponse
from backend.app.database.session import engine
from backend.app.models.identity import AccountType, User
from backend.app.agent import service as agent_service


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


def _model_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "view_cart",
                "description": "View the cart",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "restaurant_id": {"type": "string"},
                    },
                },
            },
        }
    ]


class FakeRemoteMCPClient:
    """Minimal async MCP client stand-in used to capture streamed events."""

    def __init__(self, token: str, *, fail: bool = False) -> None:
        self._fail = fail

    async def __aenter__(self) -> "FakeRemoteMCPClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def model_tools(self) -> list[dict[str, Any]]:
        return _model_tools()

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        if self._fail:
            raise agent_service.MCPToolRejected("Tool was rejected.")
        return {"version": 3, "restaurant_id": arguments.get("restaurant_id")}


def _tool_call_response() -> ProviderResponse:
    return ProviderResponse(
        provider="gemini",
        model="stream-event-test",
        message={
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-view-cart-1",
                    "type": "function",
                    "function": {
                        "name": "view_cart",
                        "arguments": '{"restaurant_id": "R001"}',
                    },
                }
            ],
        },
        usage=None,
    )


def _final_response() -> ProviderResponse:
    return ProviderResponse(
        provider="gemini",
        model="stream-event-test",
        message={"role": "assistant", "content": "Your cart has 1 item."},
        usage=None,
    )


@pytest.mark.anyio
async def test_successful_tool_result_is_exposed_on_stream(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = [_tool_call_response(), _final_response()]

    async def fake_complete_chat(messages, tools=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(agent_service, "complete_chat", fake_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        FakeRemoteMCPClient,
    )

    events: list[dict[str, Any]] = []

    async def capture(event: dict[str, Any]) -> None:
        events.append(event)

    await agent_service.run_chat_turn(
        db_session,
        user,
        "test-token",
        message="Show my cart",
        event_callback=capture,
    )

    names = [event["event"] for event in events]
    assert "turn_started" in names
    assert "tool_started" in names
    assert "tool_completed" in names

    started = next(event for event in events if event["event"] == "tool_started")
    assert started["data"] == {"tool": "view_cart"}

    completed = next(
        event for event in events if event["event"] == "tool_completed"
    )
    assert completed["data"]["tool"] == "view_cart"
    assert completed["data"]["status"] == "SUCCEEDED"
    assert completed["data"]["result"] == {
        "version": 3,
        "restaurant_id": "R001",
    }


@pytest.mark.anyio
async def test_failed_tool_does_not_report_success_or_leak_details(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = [_tool_call_response(), _final_response()]

    async def fake_complete_chat(messages, tools=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(agent_service, "complete_chat", fake_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        lambda token: FakeRemoteMCPClient(token, fail=True),
    )

    events: list[dict[str, Any]] = []

    async def capture(event: dict[str, Any]) -> None:
        events.append(event)

    await agent_service.run_chat_turn(
        db_session,
        user,
        "test-token",
        message="Show my cart",
        event_callback=capture,
    )

    completed = next(
        event for event in events if event["event"] == "tool_completed"
    )
    assert completed["data"]["status"] == "FAILED"
    assert "result" not in completed["data"]
