"""Authenticated remote MCP client for the Genie agent."""

from __future__ import annotations

import logging
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError

from backend.app.core.config import settings


logger = logging.getLogger("twiggy.agent.mcp")


class MCPExecutionError(RuntimeError):
    """Base class for MCP execution errors."""


class MCPToolRejected(MCPExecutionError):
    """The MCP server definitively rejected a tool operation."""


class MCPTransportUncertain(MCPExecutionError):
    """The operation may have reached the server, but its result is unknown."""


class MCPUnavailable(MCPExecutionError):
    """The MCP server could not be reached to start a request."""


BLOCKED_MODEL_TOOLS = {"place_order"}


def _tool_payload(tool: Any) -> dict[str, Any]:
    if hasattr(tool, "model_dump"):
        return tool.model_dump(by_alias=True)
    if isinstance(tool, dict):
        return tool
    raise MCPExecutionError("MCP returned an invalid tool definition.")


def to_openai_tools(mcp_tools: list[Any]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []

    for item in mcp_tools:
        tool = _tool_payload(item)
        name = tool.get("name")

        if not isinstance(name, str) or name in BLOCKED_MODEL_TOOLS:
            continue

        schema = tool.get("inputSchema") or tool.get("input_schema")
        if not isinstance(schema, dict):
            raise MCPExecutionError(
                f"MCP tool {name} has no valid input schema."
            )

        output.append({
            "type": "function",
            "function": {
                "name": name,
                "description": tool.get("description") or "",
                "parameters": schema,
            },
        })

    return output


class RemoteMCPClient:
    """One authenticated MCP session for one user request."""

    def __init__(self, bearer_token: str) -> None:
        if not bearer_token or not bearer_token.strip():
            raise ValueError("An authenticated bearer token is required.")

        transport = StreamableHttpTransport(
            url=settings.mcp_server_url,
            headers={"Authorization": f"Bearer {bearer_token.strip()}"},
        )
        self._client = Client(transport)

    async def __aenter__(self) -> "RemoteMCPClient":
        try:
            await self._client.__aenter__()
        except Exception:
            logger.warning("The MCP session could not be established.")
            raise MCPUnavailable(
                "The ordering service is temporarily unreachable."
            ) from None
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self._client.__aexit__(exc_type, exc, traceback)

    async def model_tools(self) -> list[dict[str, Any]]:
        try:
            tools = await self._client.list_tools()
        except Exception:
            logger.warning("MCP tools could not be listed for this request.")
            raise MCPUnavailable(
                "The ordering service is temporarily unreachable."
            ) from None
        return to_openai_tools(tools)

    async def call(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> Any:
        if name in BLOCKED_MODEL_TOOLS:
            raise MCPToolRejected(
                "Order placement requires explicit backend confirmation."
            )

        try:
            result = await self._client.call_tool(name, arguments)
        except ToolError as exc:
            logger.info("MCP tool %s was rejected by the server.", name)
            raise MCPToolRejected(
                str(exc)[:500] or "The MCP operation was rejected."
            ) from None
        except Exception:
            logger.warning(
                "MCP tool %s ended without a verified result.",
                name,
            )
            raise MCPTransportUncertain(
                "The MCP operation result could not be verified."
            ) from None

        if result.is_error:
            raise MCPToolRejected(
                "The MCP server rejected the requested operation."
            )

        return result.data

    async def confirm_order(
        self,
        confirmation_id: str,
        *,
        high_value_acknowledged: bool = False,
    ) -> Any:
        """Execute backend-controlled explicit order confirmation."""
        try:
            result = await self._client.call_tool(
                "place_order",
                {
                    "confirmation_id": confirmation_id,
                    "high_value_acknowledged": high_value_acknowledged,
                },
            )
        except ToolError as exc:
            logger.info("Order confirmation was rejected by the server.")
            raise MCPToolRejected(
                str(exc)[:500] or "Order confirmation was rejected."
            ) from None
        except Exception:
            logger.warning("Order confirmation result could not be verified.")
            raise MCPTransportUncertain(
                "The order confirmation result could not be verified."
            ) from None

        if result.is_error:
            raise MCPToolRejected(
                "The order confirmation was rejected or expired."
            )

        return result.data