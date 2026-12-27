"""Integration and security tests for the Twiggy Genie MCP server."""

import asyncio
import socket
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import uvicorn

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError

from sqlalchemy import delete, select

from backend.app.database.session import SessionLocal
from backend.app.main import app
from backend.app.mcp.server import mcp
from backend.app.models.cart import Cart, CartItem
from backend.app.models.dish import Dish
from backend.app.models.orders import (
    Order,
    OrderConfirmation,
    OrderItem,
    OrderStatusEvent,
)
from backend.app.models.identity import (
    AccountType,
    ApiToken,
    DietType,
    User,
    UserProfile,
)
from backend.app.models.restaurant import Restaurant
from backend.app.services.auth import (
    create_access_token,
    hash_access_token,
    hash_password,
)
from backend.app.services.evaluation import provision_evaluation_identity


EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
async def mcp_url(anyio_backend):
    """Run the actual parent FastAPI application and mounted MCP endpoint."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
            lifespan="on",
        )
    )

    server_task = asyncio.create_task(server.serve())

    try:
        for _ in range(200):
            if server.started:
                break

            if server_task.done():
                await server_task
                raise RuntimeError("FastAPI stopped during startup.")

            await asyncio.sleep(0.05)

        if not server.started:
            raise RuntimeError("FastAPI startup timed out.")

        yield f"http://127.0.0.1:{port}/mcp"

    finally:
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=15)


def cleanup_identity(user_id):
    """Remove test-owned database rows without touching catalog data."""
    with SessionLocal() as db:
        order_ids = select(Order.id).where(Order.user_id == user_id)

        db.execute(
            delete(OrderStatusEvent).where(
                OrderStatusEvent.order_id.in_(order_ids)
            )
        )
        db.execute(
            delete(OrderItem).where(OrderItem.order_id.in_(order_ids))
        )
        db.execute(delete(Order).where(Order.id.in_(order_ids)))
        db.execute(
            delete(OrderConfirmation).where(
                OrderConfirmation.user_id == user_id
            )
        )

        cart_ids = select(Cart.id).where(Cart.user_id == user_id)

        db.execute(
            delete(CartItem).where(CartItem.cart_id.in_(cart_ids))
        )
        db.execute(delete(Cart).where(Cart.user_id == user_id))
        db.execute(delete(ApiToken).where(ApiToken.user_id == user_id))
        db.execute(
            delete(UserProfile).where(UserProfile.user_id == user_id)
        )
        db.execute(delete(User).where(User.id == user_id))
        db.commit()


@pytest.fixture
def evaluation_identity():
    """Create a committed evaluation identity visible to MCP sessions."""
    with SessionLocal() as db:
        raw_token = provision_evaluation_identity(
            db,
            diet=DietType.NONVEG,
            allergens=[],
            city="Pune",
            budget=Decimal("1000"),
        )

        token_row = db.scalar(
            select(ApiToken).where(
                ApiToken.token_hash == hash_access_token(raw_token)
            )
        )

        assert token_row is not None
        user_id = token_row.user_id

    try:
        yield {"token": raw_token, "user_id": user_id}
    finally:
        cleanup_identity(user_id)


@pytest.fixture
def second_evaluation_identity():
    """Create a second independent evaluation identity."""
    with SessionLocal() as db:
        raw_token = provision_evaluation_identity(
            db,
            diet=DietType.NONVEG,
            allergens=[],
            city="Pune",
            budget=Decimal("1000"),
        )

        token_row = db.scalar(
            select(ApiToken).where(
                ApiToken.token_hash == hash_access_token(raw_token)
            )
        )

        assert token_row is not None
        user_id = token_row.user_id

    try:
        yield {"token": raw_token, "user_id": user_id}
    finally:
        cleanup_identity(user_id)


@pytest.fixture
def registered_identity():
    """Create a registered user with a normal USER bearer token."""
    with SessionLocal() as db:
        user = User(
            account_type=AccountType.REGISTERED.value,
            email=f"mcp-{uuid4().hex}@example.test",
            password_hash=hash_password("Mcp-Test-Password-123!"),
            is_active=True,
        )
        db.add(user)
        db.flush()

        db.add(
            UserProfile(
                user_id=user.id,
                diet=DietType.NONVEG.value,
                preferred_budget=Decimal("1000"),
            )
        )

        raw_token, _ = create_access_token(db, user)
        db.commit()
        user_id = user.id

    try:
        yield {"token": raw_token, "user_id": user_id}
    finally:
        cleanup_identity(user_id)


def make_transport(url, token=None):
    headers = (
        {"Authorization": f"Bearer {token}"}
        if token is not None
        else None
    )

    return StreamableHttpTransport(url=url, headers=headers)


async def expect_tool_error(client, name, arguments):
    with pytest.raises(ToolError) as error:
        await client.call_tool(name, arguments)

    return str(error.value)


def two_dishes_from_one_restaurant():
    with SessionLocal() as db:
        restaurant_id = db.scalar(
            select(Restaurant.id).order_by(Restaurant.id).limit(1)
        )
        assert restaurant_id is not None

        dishes = db.scalars(
            select(Dish)
            .where(Dish.restaurant_id == restaurant_id)
            .order_by(Dish.id)
            .limit(2)
        ).all()

        assert len(dishes) == 2

        return restaurant_id, [dish.id for dish in dishes]


def cart_snapshot(user_id, restaurant_id):
    with SessionLocal() as db:
        cart = db.scalar(
            select(Cart).where(
                Cart.user_id == user_id,
                Cart.restaurant_id == restaurant_id,
                Cart.status == "ACTIVE",
            )
        )

        if cart is None:
            return None, {}

        items = db.execute(
            select(CartItem.dish_id, CartItem.quantity).where(
                CartItem.cart_id == cart.id
            )
        ).all()

        return cart.version, {
            dish_id: quantity for dish_id, quantity in items
        }


@pytest.mark.anyio
async def test_mcp_exposes_exactly_eight_tools_and_valid_schemas(mcp_url):
    async with Client(make_transport(mcp_url)) as client:
        tools = await client.list_tools()

    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    assert len(tools) == 8

    for tool in tools:
        properties = tool.inputSchema.get("properties", {})
        assert "user_id" not in properties

    schemas = {
        tool.name: tool.inputSchema.get("properties", {})
        for tool in tools
    }

    assert "restaurant_id" in schemas["get_menu"]
    assert "mode" in schemas["add_to_cart"]
    assert "replace_cart" in schemas["add_to_cart"]
    assert "confirmation_id" in schemas["place_order"]
    assert "confirmation_token" not in schemas["place_order"]
    assert "restaurant_id" not in schemas["place_order"]


@pytest.mark.anyio
async def test_mcp_rejects_missing_bearer_token(mcp_url):
    async with Client(make_transport(mcp_url)) as client:
        message = await expect_tool_error(
            client,
            "view_cart",
            {"restaurant_id": "R001"},
        )

    assert "bearer" in message.lower()


@pytest.mark.anyio
async def test_mcp_rejects_invalid_bearer_token(mcp_url):
    async with Client(
        make_transport(mcp_url, "tg_invalid_test_token")
    ) as client:
        message = await expect_tool_error(
            client,
            "view_cart",
            {"restaurant_id": "R001"},
        )

    assert "invalid or expired" in message.lower()


@pytest.mark.anyio
async def test_mcp_accepts_evaluation_identity(
    mcp_url,
    evaluation_identity,
):
    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        result = await client.call_tool(
            "search_restaurants",
            {"city": "Pune", "limit": 3},
        )

    assert not result.is_error
    assert result.content


@pytest.mark.anyio
async def test_mcp_accepts_registered_user_identity(
    mcp_url,
    registered_identity,
):
    async with Client(
        make_transport(mcp_url, registered_identity["token"])
    ) as client:
        result = await client.call_tool(
            "search_restaurants",
            {"city": "Pune", "limit": 3},
        )

    assert not result.is_error
    assert result.content


@pytest.mark.anyio
async def test_mcp_rejects_revoked_token(mcp_url, evaluation_identity):
    with SessionLocal() as db:
        token_row = db.scalar(
            select(ApiToken).where(
                ApiToken.token_hash
                == hash_access_token(evaluation_identity["token"])
            )
        )
        assert token_row is not None

        token_row.revoked_at = datetime.now(timezone.utc)
        db.commit()

    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        message = await expect_tool_error(
            client,
            "view_cart",
            {"restaurant_id": "R001"},
        )

    assert "invalid or expired" in message.lower()


@pytest.mark.anyio
async def test_mcp_rejects_expired_token(mcp_url, evaluation_identity):
    now = datetime.now(timezone.utc)

    with SessionLocal() as db:
        token_row = db.scalar(
            select(ApiToken).where(
                ApiToken.token_hash
                == hash_access_token(evaluation_identity["token"])
            )
        )
        assert token_row is not None

        token_row.created_at = now - timedelta(days=2)
        token_row.expires_at = now - timedelta(days=1)
        db.commit()

    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        message = await expect_tool_error(
            client,
            "view_cart",
            {"restaurant_id": "R001"},
        )

    assert "invalid or expired" in message.lower()


@pytest.mark.anyio
async def test_mcp_cart_isolation_between_users(
    mcp_url,
    evaluation_identity,
    second_evaluation_identity,
):
    restaurant_id, dish_ids = two_dishes_from_one_restaurant()

    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        result = await client.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish_ids[0],
                "quantity": 2,
            },
        )
        assert not result.is_error

    async with Client(
        make_transport(mcp_url, second_evaluation_identity["token"])
    ) as client:
        result = await client.call_tool(
            "view_cart",
            {"restaurant_id": restaurant_id},
        )
        assert not result.is_error

    _, owner_items = cart_snapshot(
        evaluation_identity["user_id"],
        restaurant_id,
    )
    other_version, other_items = cart_snapshot(
        second_evaluation_identity["user_id"],
        restaurant_id,
    )

    assert owner_items == {dish_ids[0]: 2}
    assert other_version is None
    assert other_items == {}


@pytest.mark.anyio
async def test_mcp_add_set_and_replace_cart_are_versioned_and_atomic(
    mcp_url,
    evaluation_identity,
):
    restaurant_id, dish_ids = two_dishes_from_one_restaurant()

    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        result = await client.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish_ids[0],
                "quantity": 2,
                "mode": "add",
            },
        )
        assert not result.is_error

        result = await client.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish_ids[1],
                "quantity": 1,
                "mode": "add",
            },
        )
        assert not result.is_error

        version, items = cart_snapshot(
            evaluation_identity["user_id"],
            restaurant_id,
        )
        assert items == {
            dish_ids[0]: 2,
            dish_ids[1]: 1,
        }

        # Set an exact quantity.
        result = await client.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish_ids[0],
                "quantity": 5,
                "mode": "set",
                "version": version,
            },
        )
        assert not result.is_error

        version, items = cart_snapshot(
            evaluation_identity["user_id"],
            restaurant_id,
        )
        assert items == {
            dish_ids[0]: 5,
            dish_ids[1]: 1,
        }

        # Replace the entire cart in one transaction.
        result = await client.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish_ids[1],
                "quantity": 4,
                "mode": "set",
                "replace_cart": True,
                "version": version,
            },
        )
        assert not result.is_error

        version, items = cart_snapshot(
            evaluation_identity["user_id"],
            restaurant_id,
        )
        assert items == {dish_ids[1]: 4}

        # Stale version must not modify the cart.
        await expect_tool_error(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish_ids[0],
                "quantity": 3,
                "mode": "set",
                "version": version - 1,
            },
        )

        # Invalid replacement dish must not clear existing items.
        await expect_tool_error(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": "D9999",
                "quantity": 1,
                "replace_cart": True,
                "version": version,
            },
        )

        unchanged_version, unchanged_items = cart_snapshot(
            evaluation_identity["user_id"],
            restaurant_id,
        )

        assert unchanged_version == version
        assert unchanged_items == {dish_ids[1]: 4}

async def find_open_eligible_dish(client, *, high_value=False):
    """Find an open restaurant and an eligible dish for order tests."""
    search = await client.call_tool(
        "search_restaurants",
        {
            "city": "Pune",
            "open_now": True,
            "limit": 50,
        },
    )

    assert not search.is_error, search.content

    for restaurant in search.data["results"]:
        menu = await client.call_tool(
            "get_menu",
            {
                "restaurant_id": restaurant["id"],
                "only_eligible": True,
                "limit": 100,
            },
        )

        assert not menu.is_error, menu.content

        for dish in menu.data["items"]:
            if not dish["profile_eligible"]:
                continue

            price = Decimal(str(dish["price"]))
            if price <= 0:
                continue

            if high_value:
                quantity = int(Decimal("2000") // price) + 1

                if quantity <= 99 and price * quantity > Decimal("2000"):
                    return restaurant["id"], dish, quantity
            elif price < Decimal("2000"):
                return restaurant["id"], dish, 1

    pytest.skip("No suitable open restaurant/menu dish was available.")


def delay_order_transition(order_id):
    """Keep a newly placed test order cancellable deterministically."""
    with SessionLocal() as db:
        order = db.get(Order, UUID(str(order_id)))
        assert order is not None

        order.next_transition_at = (
            datetime.now(timezone.utc) + timedelta(hours=1)
        )
        db.commit()


@pytest.mark.anyio
async def test_mcp_complete_order_workflow_and_cancelled_tracking(
    mcp_url,
    evaluation_identity,
):
    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        restaurant_id, dish, quantity = await find_open_eligible_dish(client)

        # Verify the menu response does not expose untrusted descriptions.
        menu = await client.call_tool(
            "get_menu",
            {
                "restaurant_id": restaurant_id,
                "only_eligible": True,
                "limit": 100,
            },
        )
        assert not menu.is_error
        assert "description" not in menu.data["restaurant"]

        added = await client.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": quantity,
                "mode": "add",
            },
        )
        assert not added.is_error

        cart = await client.call_tool(
            "view_cart",
            {"restaurant_id": restaurant_id},
        )
        assert not cart.is_error
        assert cart.data["item_count"] == 1

        preview = await client.call_tool(
            "preview_order",
            {"restaurant_id": restaurant_id},
        )
        assert not preview.is_error

        preview_data = preview.data
        assert preview_data["restaurant_id"] == restaurant_id
        assert preview_data["confirmation_id"]
        assert "confirmation_token" not in preview_data
        assert preview_data["total_amount"] == dish["price"]
        assert preview_data["requires_high_value_acknowledgement"] is False

        placed = await client.call_tool(
            "place_order",
            {
                "confirmation_id": preview_data["confirmation_id"],
            },
        )
        assert not placed.is_error
        assert placed.data["state"] == "PLACED"

        order = placed.data["order"]
        assert order is not None
        assert order["status"] == "PLACED"

        delay_order_transition(order["id"])

        cancelled = await client.call_tool(
            "cancel_order",
            {
                "order_id": order["id"],
                "reason": "MCP integration test cleanup",
            },
        )
        assert not cancelled.is_error
        assert cancelled.data["status"] == "CANCELLED"

        tracked = await client.call_tool(
            "track_order",
            {"order_id": order["id"]},
        )
        assert not tracked.is_error
        assert tracked.data["status"] == "CANCELLED"


@pytest.mark.anyio
async def test_mcp_high_value_order_requires_distinct_second_acknowledgement(
    mcp_url,
    evaluation_identity,
):
    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        restaurant_id, dish, quantity = await find_open_eligible_dish(
            client,
            high_value=True,
        )

        added = await client.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": quantity,
            },
        )
        assert not added.is_error

        preview = await client.call_tool(
            "preview_order",
            {"restaurant_id": restaurant_id},
        )
        assert not preview.is_error

        preview_data = preview.data
        assert Decimal(str(preview_data["total_amount"])) > Decimal("2000")
        assert preview_data["requires_high_value_acknowledgement"] is True

        # First request records the primary confirmation only.
        first = await client.call_tool(
            "place_order",
            {
                "confirmation_id": preview_data["confirmation_id"],
                "high_value_acknowledged": False,
            },
        )
        assert not first.is_error
        assert first.data["state"] == "AWAITING_HIGH_VALUE_ACK"
        assert first.data["order"] is None

        # A separate second request supplies the high-value acknowledgement.
        second = await client.call_tool(
            "place_order",
            {
                "confirmation_id": preview_data["confirmation_id"],
                "high_value_acknowledged": True,
            },
        )
        assert not second.is_error
        assert second.data["state"] == "PLACED"

        order = second.data["order"]
        assert order is not None
        assert Decimal(str(order["total_amount"])) > Decimal("2000")

        delay_order_transition(order["id"])

        cancelled = await client.call_tool(
            "cancel_order",
            {
                "order_id": order["id"],
                "reason": "High-value MCP integration test cleanup",
            },
        )
        assert not cancelled.is_error
        assert cancelled.data["status"] == "CANCELLED"

@pytest.mark.anyio
async def test_mcp_confirmation_id_cannot_be_used_by_another_user(
    mcp_url,
    evaluation_identity,
    second_evaluation_identity,
):
    # User A creates a cart and obtains an order confirmation ID.
    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as user_a:
        restaurant_id, dish, quantity = await find_open_eligible_dish(user_a)

        added = await user_a.call_tool(
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": quantity,
                "mode": "add",
            },
        )
        assert not added.is_error

        preview = await user_a.call_tool(
            "preview_order",
            {"restaurant_id": restaurant_id},
        )
        assert not preview.is_error

        confirmation_id = preview.data["confirmation_id"]
        assert confirmation_id
        assert "confirmation_token" not in preview.data

    # User B must not be able to use User A's confirmation ID.
    async with Client(
        make_transport(mcp_url, second_evaluation_identity["token"])
    ) as user_b:
        error = await expect_tool_error(
            user_b,
            "place_order",
            {"confirmation_id": confirmation_id},
        )

    assert "not found" in error.lower()

@pytest.mark.anyio
async def test_agent_executes_authenticated_mcp_search_and_persists_history(
    mcp_url,
    evaluation_identity,
    monkeypatch,
):
    from backend.app.agent import service as agent_service
    from backend.app.agent.providers import ProviderResponse
    from backend.app.core.config import settings
    from backend.app.database.session import SessionLocal
    from backend.app.models.conversation import (
        Conversation,
        ConversationMessage,
        ToolExecution,
    )
    from backend.app.models.identity import User

    # Point the agent MCP client to the real test server.
    monkeypatch.setattr(settings, "mcp_server_url", mcp_url)

    provider_responses = [
        ProviderResponse(
            provider="gemini",
            model="integration-test-model",
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "agent-search-call-001",
                        "type": "function",
                        "function": {
                            "name": "search_restaurants",
                            "arguments": (
                                '{"city":"Pune","limit":2}'
                            ),
                        },
                    }
                ],
            },
            usage=None,
        ),
        ProviderResponse(
            provider="groq",
            model="integration-test-fallback",
            message={
                "role": "assistant",
                "content": "I searched for restaurants in Pune.",
            },
            usage=None,
        ),
    ]

    provider_calls = []

    async def fake_complete_chat(messages, tools=None, **kwargs):
        available_names = {
            item["function"]["name"] for item in (tools or [])
        }

        assert "search_restaurants" in available_names
        assert "place_order" not in available_names
        assert "get_menu" in available_names

        provider_calls.append(messages)

        assert provider_responses, "Unexpected extra provider call."
        return provider_responses.pop(0)

    monkeypatch.setattr(
        agent_service,
        "complete_chat",
        fake_complete_chat,
    )

    with SessionLocal() as db:
        user = db.get(User, evaluation_identity["user_id"])
        assert user is not None

        result = await agent_service.run_chat_turn(
            db,
            user,
            evaluation_identity["token"],
            message="Find restaurants in Pune.",
        )

        conversation_id = result["conversation_id"]

        assert result["message"] == (
            "I searched for restaurants in Pune."
        )
        assert result["created"] is True
        assert result["tool_events"] == [
            {
                "tool": "search_restaurants",
                "status": "SUCCEEDED",
            }
        ]
        assert len(provider_calls) == 2
        assert provider_responses == []

        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        assert conversation.user_id == user.id

        messages = db.scalars(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id
            )
            .order_by(ConversationMessage.sequence)
        ).all()

        assert [item.role for item in messages] == [
            "user",
            "assistant",
            "tool",
            "assistant",
        ]

        assert messages[1].tool_calls is not None
        assert messages[2].tool_name == "search_restaurants"
        assert messages[3].content == result["message"]

        executions = db.scalars(
            select(ToolExecution).where(
                ToolExecution.conversation_id == conversation_id
            )
        ).all()

        assert len(executions) == 1
        assert executions[0].tool_name == "search_restaurants"
        assert executions[0].status == "SUCCEEDED"
        assert executions[0].result is not None
@pytest.mark.anyio
@pytest.mark.parametrize("high_value", [False, True])
async def test_agent_order_confirmation_workflow(
    mcp_url,
    evaluation_identity,
    monkeypatch,
    high_value,
):
    import json

    from backend.app.agent import service as agent_service
    from backend.app.agent.providers import ProviderResponse
    from backend.app.core.config import settings
    from backend.app.database.session import SessionLocal
    from backend.app.models.conversation import (
        ConversationMessage,
        ToolExecution,
    )
    from backend.app.models.identity import User
    from backend.app.models.orders import Order

    monkeypatch.setattr(settings, "mcp_server_url", mcp_url)

    # Reuse the existing helper to select a valid dish.
    async with Client(
        make_transport(mcp_url, evaluation_identity["token"])
    ) as client:
        restaurant_id, dish, quantity = await find_open_eligible_dish(
            client,
            high_value=high_value,
        )

    def tool_response(call_id, name, arguments):
        return ProviderResponse(
            provider="gemini",
            model="order-integration-test",
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(arguments),
                        },
                    }
                ],
            },
            usage=None,
        )

    responses = [
        tool_response(
            "agent-add-001",
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": quantity,
                "mode": "add",
            },
        ),
        tool_response(
            "agent-preview-001",
            "preview_order",
            {"restaurant_id": restaurant_id},
        ),
        ProviderResponse(
            provider="groq",
            model="order-integration-fallback",
            message={
                "role": "assistant",
                "content": (
                    "Your order preview is ready. "
                    "Please review the total and confirm."
                ),
            },
            usage=None,
        ),
    ]

    async def fake_complete_chat(messages, tools=None, **kwargs):
        available = {
            item["function"]["name"] for item in (tools or [])
        }
        assert "place_order" not in available

        assert responses, "Unexpected additional model request."
        return responses.pop(0)

    monkeypatch.setattr(
        agent_service,
        "complete_chat",
        fake_complete_chat,
    )

    with SessionLocal() as db:
        user = db.get(User, evaluation_identity["user_id"])
        assert user is not None

        # Step 1: Add to cart and generate a real MCP order preview.
        preview_result = await agent_service.run_chat_turn(
            db,
            user,
            evaluation_identity["token"],
            message="Add this dish and prepare my order preview.",
        )

        conversation_id = preview_result["conversation_id"]

        assert preview_result["created"] is True
        assert [event["tool"] for event in preview_result["tool_events"]] == [
            "add_to_cart",
            "preview_order",
        ]
        assert responses == []

        # Regression: an unrelated tool call must not lose the pending preview.
        responses.extend([
            tool_response(
                "agent-view-cart-001",
                "view_cart",
                {"restaurant_id": restaurant_id},
            ),
            ProviderResponse(
                provider="groq",
                model="cart-review-integration-test",
                message={
                    "role": "assistant",
                    "content": "Here is your current cart. You can confirm when ready.",
                },
                usage=None,
            ),
        ])

        cart_review = await agent_service.run_chat_turn(
            db,
            user,
            evaluation_identity["token"],
            conversation_id=conversation_id,
            message="Show me my cart again before I confirm.",
        )

        assert [event["tool"] for event in cart_review["tool_events"]] == [
            "view_cart",
        ]
        assert responses == []

        preview_execution = db.scalar(
            select(ToolExecution)
            .where(
                ToolExecution.conversation_id == conversation_id,
                ToolExecution.tool_name == "preview_order",
                ToolExecution.status == "SUCCEEDED",
            )
            .order_by(ToolExecution.created_at.desc())
        )

        assert preview_execution is not None
        assert preview_execution.result["confirmation_id"]

        # Step 2: First distinct user confirmation.
        first_confirmation = await agent_service.run_chat_turn(
            db,
            user,
            evaluation_identity["token"],
            conversation_id=conversation_id,
            message="Yes",
        )

        assert first_confirmation["tool_events"][0]["tool"] == "place_order"

        first_execution = db.scalar(
            select(ToolExecution)
            .where(
                ToolExecution.conversation_id == conversation_id,
                ToolExecution.tool_name == "place_order",
            )
            .order_by(ToolExecution.created_at.desc())
        )

        assert first_execution is not None
        assert first_execution.status == "SUCCEEDED"

        if high_value:
            assert first_execution.result["state"] == (
                "AWAITING_HIGH_VALUE_ACK"
            )
            assert len(
                db.scalars(
                    select(Order).where(Order.user_id == user.id)
                ).all()
            ) == 0

            # Step 3: A separate user turn supplies the second acknowledgement.
            second_confirmation = await agent_service.run_chat_turn(
                db,
                user,
                evaluation_identity["token"],
                conversation_id=conversation_id,
                message="Yes",
            )

            assert second_confirmation["tool_events"][0]["tool"] == "place_order"

            latest_execution = db.scalar(
                select(ToolExecution)
                .where(
                    ToolExecution.conversation_id == conversation_id,
                    ToolExecution.tool_name == "place_order",
                )
                .order_by(ToolExecution.created_at.desc())
            )

            assert latest_execution is not None
            assert latest_execution.arguments["high_value_acknowledged"] is True
            assert latest_execution.result["state"] == "PLACED"

        else:
            assert first_execution.result["state"] == "PLACED"

        orders = db.scalars(
            select(Order).where(Order.user_id == user.id)
        ).all()

        assert len(orders) == 1

        messages = db.scalars(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id
            )
            .order_by(ConversationMessage.sequence)
        ).all()

        assert any(
            row.tool_name == "preview_order" for row in messages
        )
        assert any(
            row.tool_name == "place_order" for row in messages
        )
        assert messages[-1].role == "assistant"
        assert "placed successfully" in messages[-1].content.lower()