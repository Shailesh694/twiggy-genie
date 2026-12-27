"""Regression tests distinguishing LLM provider failures from MCP failures.

A provider outage must never be reported as a fabricated tool failure, and a
read-only MCP outage must be surfaced as MCP unavailability (not as a provider
failure). Side-effecting operations are never retried.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.orm import Session

from backend.app.agent import service as agent_service
from backend.app.agent.mcp_client import (
    MCPToolRejected,
    MCPTransportUncertain,
    MCPUnavailable,
)
from backend.app.agent.providers import (
    AllProvidersUnavailable,
    ProviderResponse,
)
from backend.app.database.session import engine
from backend.app.models.identity import AccountType, User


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
    def tool(name: str) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": name,
                "parameters": {
                    "type": "object",
                    "properties": {"restaurant_id": {"type": "string"}},
                },
            },
        }

    return [tool("search_restaurants"), tool("add_to_cart")]


class ScriptedMCPClient:
    """Async MCP stand-in whose behaviour is driven by a shared state dict."""

    def __init__(self, token: str, state: dict[str, Any]) -> None:
        self._state = state

    async def __aenter__(self) -> "ScriptedMCPClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def model_tools(self) -> list[dict[str, Any]]:
        if self._state.get("tools_unavailable"):
            raise MCPUnavailable("MCP is down.")
        return _model_tools()

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        self._state.setdefault("calls", []).append(name)
        return self._state["call_behavior"](name, arguments)


def _tool_call(tool_name: str, arguments: str) -> ProviderResponse:
    return ProviderResponse(
        provider="gemini",
        model="distinction-test",
        message={
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call-{tool_name}",
                    "type": "function",
                    "function": {"name": tool_name, "arguments": arguments},
                }
            ],
        },
        usage=None,
    )


def _final_response() -> ProviderResponse:
    return ProviderResponse(
        provider="gemini",
        model="distinction-test",
        message={"role": "assistant", "content": "Done."},
        usage=None,
    )


def _capture(events: list[dict[str, Any]]):
    async def capture(event: dict[str, Any]) -> None:
        events.append(event)

    return capture


@pytest.mark.anyio
async def test_read_only_tool_is_retried_once_then_succeeds(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state: dict[str, Any] = {}
    attempts = {"count": 0}

    def behavior(name: str, arguments: dict[str, Any]) -> Any:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise MCPTransportUncertain("connection dropped")
        return {"results": [{"id": "R001"}]}

    state["call_behavior"] = behavior

    responses = [
        _tool_call("search_restaurants", '{"restaurant_id": "R001"}'),
        _final_response(),
    ]

    async def fake_complete_chat(messages, tools=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(agent_service, "complete_chat", fake_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        lambda token: ScriptedMCPClient(token, state),
    )

    events: list[dict[str, Any]] = []
    await agent_service.run_chat_turn(
        db_session,
        user,
        "test-token",
        message="Find food",
        event_callback=_capture(events),
    )

    assert state["calls"] == ["search_restaurants", "search_restaurants"]
    completed = next(
        event for event in events if event["event"] == "tool_completed"
    )
    assert completed["data"]["status"] == "SUCCEEDED"


@pytest.mark.anyio
async def test_read_only_tool_reports_mcp_unavailable_after_retries(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state: dict[str, Any] = {}

    def behavior(name: str, arguments: dict[str, Any]) -> Any:
        raise MCPTransportUncertain("connection dropped")

    state["call_behavior"] = behavior

    responses = [
        _tool_call("search_restaurants", '{"restaurant_id": "R001"}'),
    ]

    async def fake_complete_chat(messages, tools=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(agent_service, "complete_chat", fake_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        lambda token: ScriptedMCPClient(token, state),
    )

    events: list[dict[str, Any]] = []
    with pytest.raises(MCPUnavailable):
        await agent_service.run_chat_turn(
            db_session,
            user,
            "test-token",
            message="Find food",
            event_callback=_capture(events),
        )

    # Bounded: one original attempt plus one retry.
    assert state["calls"] == ["search_restaurants", "search_restaurants"]
    completed = next(
        event for event in events if event["event"] == "tool_completed"
    )
    assert completed["data"]["status"] == "FAILED"


@pytest.mark.anyio
async def test_side_effecting_tool_is_never_retried(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state: dict[str, Any] = {}

    def behavior(name: str, arguments: dict[str, Any]) -> Any:
        raise MCPTransportUncertain("connection dropped")

    state["call_behavior"] = behavior

    responses = [
        _tool_call("add_to_cart", '{"restaurant_id": "R001"}'),
    ]

    async def fake_complete_chat(messages, tools=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(agent_service, "complete_chat", fake_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        lambda token: ScriptedMCPClient(token, state),
    )

    events: list[dict[str, Any]] = []
    result = await agent_service.run_chat_turn(
        db_session,
        user,
        "test-token",
        message="Add it",
        event_callback=_capture(events),
    )

    # A cart mutation is attempted exactly once and reported as uncertain.
    assert state["calls"] == ["add_to_cart"]
    completed = next(
        event for event in events if event["event"] == "tool_completed"
    )
    assert completed["data"]["status"] == "UNKNOWN"
    assert "verify" in result["message"].lower()


@pytest.mark.anyio
async def test_provider_failure_before_tool_emits_no_tool_events(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state: dict[str, Any] = {"call_behavior": lambda name, arguments: {}}

    async def failing_complete_chat(messages, tools=None, **kwargs):
        raise AllProvidersUnavailable()

    monkeypatch.setattr(agent_service, "complete_chat", failing_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        lambda token: ScriptedMCPClient(token, state),
    )

    events: list[dict[str, Any]] = []
    with pytest.raises(AllProvidersUnavailable):
        await agent_service.run_chat_turn(
            db_session,
            user,
            "test-token",
            message="Find food",
            event_callback=_capture(events),
        )

    names = [event["event"] for event in events]
    assert "turn_started" in names
    assert "tool_started" not in names
    assert "tool_completed" not in names
    assert state.get("calls") is None


@pytest.mark.anyio
async def test_mcp_outage_during_tool_listing_does_not_call_providers(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state: dict[str, Any] = {
        "tools_unavailable": True,
        "call_behavior": lambda name, arguments: {},
    }

    provider_called = {"value": False}

    async def fake_complete_chat(messages, tools=None, **kwargs):
        provider_called["value"] = True
        return _final_response()

    monkeypatch.setattr(agent_service, "complete_chat", fake_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        lambda token: ScriptedMCPClient(token, state),
    )

    with pytest.raises(MCPUnavailable):
        await agent_service.run_chat_turn(
            db_session,
            user,
            "test-token",
            message="Find food",
        )

    assert provider_called["value"] is False


@pytest.mark.anyio
async def test_genuine_tool_rejection_keeps_failed_status_and_explanation(
    db_session: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state: dict[str, Any] = {}

    def behavior(name: str, arguments: dict[str, Any]) -> Any:
        raise MCPToolRejected("Dish violates your dietary constraints.")

    state["call_behavior"] = behavior

    responses = [
        _tool_call("search_restaurants", '{"restaurant_id": "R001"}'),
        _final_response(),
    ]

    async def fake_complete_chat(messages, tools=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(agent_service, "complete_chat", fake_complete_chat)
    monkeypatch.setattr(
        agent_service,
        "RemoteMCPClient",
        lambda token: ScriptedMCPClient(token, state),
    )

    events: list[dict[str, Any]] = []
    await agent_service.run_chat_turn(
        db_session,
        user,
        "test-token",
        message="Find food",
        event_callback=_capture(events),
    )

    completed = next(
        event for event in events if event["event"] == "tool_completed"
    )
    assert completed["data"]["status"] == "FAILED"
    assert "result" not in completed["data"]
    assert state["calls"] == ["search_restaurants"]
