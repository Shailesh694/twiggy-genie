import pytest
from fastapi.testclient import TestClient

from backend.app.agent import providers
from backend.app.agent.mcp_client import MCPUnavailable
from backend.app.api.routes import chat as chat_route
from backend.app.database.session import get_db
from backend.app.main import app
from backend.app.services.auth import get_current_user


@pytest.fixture
def client():
    def override_get_db():
        yield None

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: object()

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("unused", [None])
def test_chat_stream_emits_events_in_order(client, monkeypatch, unused):
    async def fake_run_chat_turn(
        db,
        current_user,
        bearer_token,
        *,
        message,
        conversation_id=None,
        event_callback=None,
    ):
        assert bearer_token == "test-stream-token"
        assert message == "Find vegetarian restaurants in Mumbai."

        await event_callback({
            "event": "turn_started",
            "data": {
                "conversation_id": "00000000-0000-0000-0000-000000000123",
                "created": True,
            },
        })

        await event_callback({
            "event": "tool_started",
            "data": {"tool": "search_restaurants"},
        })

        await event_callback({
            "event": "tool_completed",
            "data": {
                "tool": "search_restaurants",
                "status": "SUCCEEDED",
            },
        })

        return {
            "conversation_id": "00000000-0000-0000-0000-000000000123",
            "message": "I found vegetarian restaurants in Mumbai.",
            "created": True,
            "tool_events": [
                {"tool": "search_restaurants", "status": "SUCCEEDED"}
            ],
        }

    monkeypatch.setattr(
        chat_route,
        "run_chat_turn",
        fake_run_chat_turn,
    )

    response = client.post(
        "/api/chat/stream",
        headers={"Authorization": "Bearer test-stream-token"},
        json={"message": "Find vegetarian restaurants in Mumbai."},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"

    event_names = [
        line.removeprefix("event: ").strip()
        for line in response.text.splitlines()
        if line.startswith("event: ")
    ]

    assert event_names == [
        "turn_started",
        "tool_started",
        "tool_completed",
        "assistant_message",
        "done",
    ]

    assert "search_restaurants" in response.text
    assert "I found vegetarian restaurants in Mumbai." in response.text


def test_chat_stream_requires_bearer_token(client):
    response = client.post(
        "/api/chat/stream",
        json={"message": "Hello Genie"},
    )

    assert response.status_code == 401
    assert "bearer" in response.json()["detail"].lower()


def test_chat_stream_reports_provider_unavailability(client, monkeypatch):
    async def unavailable(*args, **kwargs):
        raise providers.AllProvidersUnavailable()

    monkeypatch.setattr(
        chat_route,
        "run_chat_turn",
        unavailable,
    )

    response = client.post(
        "/api/chat/stream",
        headers={"Authorization": "Bearer test-stream-token"},
        json={"message": "Hello Genie"},
    )

    assert response.status_code == 200
    assert "event: error" in response.text
    assert "PROVIDERS_UNAVAILABLE" in response.text
    assert "temporarily unavailable" in response.text


def test_provider_failure_does_not_fabricate_tool_events(client, monkeypatch):
    async def unavailable(*args, **kwargs):
        raise providers.AllProvidersUnavailable()

    monkeypatch.setattr(chat_route, "run_chat_turn", unavailable)

    response = client.post(
        "/api/chat/stream",
        headers={"Authorization": "Bearer test-stream-token"},
        json={"message": "Find food"},
    )

    assert response.status_code == 200
    assert "PROVIDERS_UNAVAILABLE" in response.text
    # A provider outage must not surface as a fabricated tool failure.
    assert "tool_started" not in response.text
    assert "tool_completed" not in response.text
    assert "search_restaurants" not in response.text


def test_chat_stream_reports_mcp_unavailability(client, monkeypatch):
    async def unavailable(*args, **kwargs):
        raise MCPUnavailable("down")

    monkeypatch.setattr(
        chat_route,
        "run_chat_turn",
        unavailable,
    )

    response = client.post(
        "/api/chat/stream",
        headers={"Authorization": "Bearer test-stream-token"},
        json={"message": "Show my cart"},
    )

    assert response.status_code == 200
    assert "event: error" in response.text
    assert "MCP_UNAVAILABLE" in response.text
    assert "ordering service" in response.text.lower()


def test_chat_turn_returns_503_when_mcp_is_unavailable(client, monkeypatch):
    async def unavailable(*args, **kwargs):
        raise MCPUnavailable("down")

    monkeypatch.setattr(
        chat_route,
        "run_chat_turn",
        unavailable,
    )

    response = client.post(
        "/api/chat/turn",
        headers={"Authorization": "Bearer test-stream-token"},
        json={"message": "Show my cart"},
    )

    assert response.status_code == 503
    assert "ordering service" in response.json()["detail"].lower()