import pytest
from fastmcp.exceptions import ToolError

from backend.app.agent.mcp_client import (
    BLOCKED_MODEL_TOOLS,
    MCPToolRejected,
    MCPTransportUncertain,
    MCPUnavailable,
    RemoteMCPClient,
    to_openai_tools,
)


class FakeMCPClient:
    def __init__(self, error=None):
        self.error = error

    async def call_tool(self, name, arguments):
        if self.error is not None:
            raise self.error

        return type(
            "Result",
            (),
            {"is_error": False, "data": {"success": True}},
        )()


def make_client(error=None):
    client = RemoteMCPClient.__new__(RemoteMCPClient)
    client._client = FakeMCPClient(error)
    return client


def test_model_tools_excludes_order_placement():
    tools = [
        {
            "name": "search_restaurants",
            "description": "Search restaurants",
            "inputSchema": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
            },
        },
        {
            "name": "place_order",
            "description": "Place order",
            "inputSchema": {"type": "object"},
        },
    ]

    result = to_openai_tools(tools)

    assert len(result) == 1
    assert result[0]["function"]["name"] == "search_restaurants"
    assert "place_order" in BLOCKED_MODEL_TOOLS


def test_model_tool_schema_is_preserved():
    schema = {
        "type": "object",
        "properties": {"restaurant_id": {"type": "string"}},
        "required": ["restaurant_id"],
    }

    result = to_openai_tools([
        {
            "name": "get_menu",
            "description": "Get a restaurant menu",
            "inputSchema": schema,
        }
    ])

    assert result[0]["function"]["parameters"] == schema


@pytest.mark.anyio
async def test_order_placement_is_blocked_before_mcp_call():
    client = make_client()

    with pytest.raises(MCPToolRejected):
        await client.call(
            "place_order",
            {"confirmation_id": "unused"},
        )


@pytest.mark.anyio
async def test_server_tool_error_is_a_definitive_rejection():
    client = make_client(ToolError("Dish violates dietary constraints."))

    with pytest.raises(MCPToolRejected):
        await client.call("add_to_cart", {"quantity": 1})


@pytest.mark.anyio
async def test_transport_failure_is_uncertain():
    client = make_client(TimeoutError("request timed out"))

    with pytest.raises(MCPTransportUncertain):
        await client.call("add_to_cart", {"quantity": 1})


@pytest.mark.anyio
async def test_order_confirmation_classifies_server_rejection():
    client = make_client(ToolError("Confirmation expired."))

    with pytest.raises(MCPToolRejected):
        await client.confirm_order("00000000-0000-0000-0000-000000000001")


@pytest.mark.anyio
async def test_order_confirmation_classifies_transport_failure():
    client = make_client(TimeoutError("connection lost"))

    with pytest.raises(MCPTransportUncertain):
        await client.confirm_order("00000000-0000-0000-0000-000000000001")


class FailingEnterClient:
    async def __aenter__(self):
        raise RuntimeError("connection refused")

    async def __aexit__(self, *exc):
        return None


class FailingListClient:
    async def list_tools(self):
        raise RuntimeError("transport closed")


@pytest.mark.anyio
async def test_session_start_failure_is_reported_as_unavailable():
    client = RemoteMCPClient.__new__(RemoteMCPClient)
    client._client = FailingEnterClient()

    with pytest.raises(MCPUnavailable):
        await client.__aenter__()


@pytest.mark.anyio
async def test_tool_listing_failure_is_reported_as_unavailable():
    client = RemoteMCPClient.__new__(RemoteMCPClient)
    client._client = FailingListClient()

    with pytest.raises(MCPUnavailable):
        await client.model_tools()