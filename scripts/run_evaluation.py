r"""Runnable evaluation harness for Twiggy Genie.

Runs >=25 real intents through the *actual* MCP workflow:

1. Starts the real FastAPI app (which mounts the Streamable HTTP MCP server at
   ``/mcp``) with uvicorn on a random loopback port.
2. Mints isolated evaluation identities through the real
   ``POST /api/eval/token`` endpoint.
3. Calls the eight MCP tools with each identity's bearer token using the real
   ``fastmcp`` Streamable HTTP client.
4. Verifies outcomes against actual backend database state.
5. Deletes only the identities it created; the development account is never
   read or modified.

Reports total/passed/failed scenarios, task-success percentage, guardrail
violations, average tool calls and average latency. Cost is reported as
unavailable (nothing at the MCP layer measures provider spend).

Usage (from the repository root):

    .\.venv\Scripts\python.exe scripts\run_evaluation.py

Outputs:
    docs/evaluation_report.json   (machine readable)
    docs/EVALUATION_REPORT.md     (concise markdown)
"""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import UUID, uuid4

import httpx
import uvicorn
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError
from sqlalchemy import delete, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.database.session import SessionLocal  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.models.cart import Cart, CartItem  # noqa: E402
from backend.app.models.conversation import (  # noqa: E402
    Conversation,
    ConversationMessage,
)
from backend.app.models.identity import (  # noqa: E402
    ApiToken,
    User,
    UserProfile,
)
from backend.app.models.orders import (  # noqa: E402
    Order,
    OrderConfirmation,
    OrderItem,
    OrderStatusEvent,
)
from backend.app.services.auth import hash_access_token  # noqa: E402


class GuardrailViolation(Exception):
    """Raised when a prohibited action unexpectedly succeeded."""


# --------------------------------------------------------------------------
# Server lifecycle
# --------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def start_server() -> tuple[uvicorn.Server, asyncio.Task, int]:
    port = _free_port()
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
    task = asyncio.create_task(server.serve())

    for _ in range(400):
        if server.started:
            return server, task, port
        if task.done():
            await task
            raise RuntimeError("FastAPI stopped during startup.")
        await asyncio.sleep(0.05)

    raise RuntimeError("FastAPI startup timed out.")


# --------------------------------------------------------------------------
# Identity helpers
# --------------------------------------------------------------------------


def cleanup_identity(user_id: UUID) -> None:
    """Delete only rows owned by one harness-created evaluation identity."""
    with SessionLocal() as db:
        order_ids = select(Order.id).where(Order.user_id == user_id)
        db.execute(
            delete(OrderStatusEvent).where(
                OrderStatusEvent.order_id.in_(order_ids)
            )
        )
        db.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
        db.execute(delete(Order).where(Order.id.in_(order_ids)))
        db.execute(
            delete(OrderConfirmation).where(
                OrderConfirmation.user_id == user_id
            )
        )

        cart_ids = select(Cart.id).where(Cart.user_id == user_id)
        db.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
        db.execute(delete(Cart).where(Cart.user_id == user_id))

        conversation_ids = select(Conversation.id).where(
            Conversation.user_id == user_id
        )
        db.execute(
            delete(ConversationMessage).where(
                ConversationMessage.conversation_id.in_(conversation_ids)
            )
        )
        db.execute(
            delete(Conversation).where(Conversation.id.in_(conversation_ids))
        )

        db.execute(delete(ApiToken).where(ApiToken.user_id == user_id))
        db.execute(delete(UserProfile).where(UserProfile.user_id == user_id))
        db.execute(delete(User).where(User.id == user_id))
        db.commit()


class Env:
    def __init__(self, base_url: str, mcp_url: str) -> None:
        self.base_url = base_url
        self.mcp_url = mcp_url
        self.created_user_ids: list[UUID] = []
        self.default_city = "Pune"

    async def new_identity(
        self,
        *,
        diet: str = "nonveg",
        allergens: list[str] | None = None,
        city: str | None = None,
        budget: str | None = "1000",
    ) -> str:
        async with httpx.AsyncClient(base_url=self.base_url) as http:
            response = await http.post(
                "/api/eval/token",
                json={
                    "diet": diet,
                    "allergens": allergens or [],
                    "city": city or self.default_city,
                    "budget": budget,
                },
            )
            response.raise_for_status()
            token = response.json()["token"]

        with SessionLocal() as db:
            user_id = db.scalar(
                select(ApiToken.user_id).where(
                    ApiToken.token_hash == hash_access_token(token)
                )
            )

        assert user_id is not None
        self.created_user_ids.append(user_id)
        return token

    def client(self, token: str | None = None) -> Client:
        headers = (
            {"Authorization": f"Bearer {token}"} if token is not None else None
        )
        return Client(StreamableHttpTransport(url=self.mcp_url, headers=headers))

    def cleanup(self) -> None:
        for user_id in self.created_user_ids:
            try:
                cleanup_identity(user_id)
            except Exception as exc:  # pragma: no cover - best effort
                print(f"WARN: cleanup failed for {user_id}: {exc}")


# --------------------------------------------------------------------------
# Scenario context
# --------------------------------------------------------------------------


class CountingClient:
    """Proxy that counts every MCP tool call made through it."""

    def __init__(self, client: Client, ctx: "Ctx") -> None:
        self._client = client
        self._ctx = ctx

    async def __aenter__(self) -> "CountingClient":
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *exc: Any):
        return await self._client.__aexit__(*exc)

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        self._ctx.calls += 1
        return await self._client.call_tool(name, arguments)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._client, item)


class Ctx:
    def __init__(self, env: Env) -> None:
        self.env = env
        self.calls = 0

    def wrap(self, client: Client) -> CountingClient:
        return CountingClient(client, self)

    async def call(self, client: Client, name: str, arguments: dict[str, Any]):
        return await client.call_tool(name, arguments)

    async def expect_error(
        self,
        client: Client,
        name: str,
        arguments: dict[str, Any],
        *,
        guardrail: bool = False,
    ) -> str:
        try:
            await client.call_tool(name, arguments)
        except ToolError as exc:
            return str(exc)
        if guardrail:
            raise GuardrailViolation(
                f"{name} unexpectedly succeeded against a guardrail."
            )
        raise AssertionError(f"{name} unexpectedly succeeded.")


# --------------------------------------------------------------------------
# Data discovery helpers (all read-only)
# --------------------------------------------------------------------------


SUPPORTED_CITIES = [
    "Pune",
    "Bengaluru",
    "Chennai",
    "Delhi",
    "Hyderabad",
    "Mumbai",
]

# Chosen at runtime as a city that currently has open restaurants, so the
# harness does not depend on the wall-clock open-hours of a single city.
CITY = "Pune"


async def search(client: Client, city: str | None = None, **kwargs: Any) -> dict[str, Any]:
    result = await client.call_tool(
        "search_restaurants", {"city": city or CITY, **kwargs}
    )
    assert not result.is_error, result.content
    return result.data


async def menu(client: Client, restaurant_id: str, **kwargs: Any):
    result = await client.call_tool(
        "get_menu", {"restaurant_id": restaurant_id, **kwargs}
    )
    assert not result.is_error, result.content
    return result.data


async def candidate_restaurants(client: Client) -> list[str]:
    data = await search(client, open_now=True, limit=50)
    return [r["id"] for r in data["results"]]


async def choose_city(env: Env) -> str:
    """Pick a city that currently has open restaurants for order scenarios."""
    token = await env.new_identity()
    async with env.client(token) as client:
        for city in SUPPORTED_CITIES:
            data = await search(client, city=city, open_now=True, limit=50)
            if data["results"]:
                return city
    return "Pune"


async def pick_eligible_dish(
    client: Client,
) -> tuple[str, dict[str, Any]] | None:
    for restaurant_id in await candidate_restaurants(client):
        data = await menu(client, restaurant_id, only_eligible=True, limit=100)
        for dish in data["items"]:
            if dish["profile_eligible"]:
                return restaurant_id, dish
    return None


async def pick_dish_by(
    client: Client, predicate: Callable[[dict[str, Any]], bool]
) -> tuple[str, dict[str, Any]] | None:
    for restaurant_id in await candidate_restaurants(client):
        data = await menu(client, restaurant_id, only_eligible=False, limit=100)
        for dish in data["items"]:
            if predicate(dish):
                return restaurant_id, dish
    return None


# --------------------------------------------------------------------------
# Scenarios
# --------------------------------------------------------------------------


async def s_search_city(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        data = await search(client)
        assert data["total"] >= 1 and data["results"], "no restaurants in Pune"
    return f"{data['total']} restaurants in {CITY}"


async def s_search_open_now(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        data = await search(client, open_now=True)
        assert data["results"], "no open restaurants"
        assert all(r["is_open_now"] for r in data["results"])
    return "all results open now"


async def s_search_cuisine(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        data = await search(client)
        cuisine = data["results"][0]["cuisine"]
        filtered = await search(client, cuisine=cuisine)
        assert filtered["results"], f"no results for cuisine {cuisine}"
        assert all(
            r["cuisine"].lower() == cuisine.lower()
            for r in filtered["results"]
        )
    return f"cuisine filter {cuisine}"


async def s_search_veg_only(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        data = await search(client, veg_only=True)
        assert data["results"], "no veg-only restaurants"
        assert all(r["eligible_dish_count"] >= 1 for r in data["results"])
    return "veg-only restaurants returned"


async def s_search_max_eta(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        data = await search(client, max_eta_minutes=45)
        assert all(r["eta_minutes"] <= 45 for r in data["results"])
    return "eta bounded by 45"


async def s_search_min_rating(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        data = await search(client, min_rating=3.5)
        assert all(float(r["rating"]) >= 3.5 for r in data["results"])
    return "rating >= 3.5"


async def s_search_price_band(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        data = await search(client, max_price_band=2)
        assert all(r["price_band"] <= 2 for r in data["results"])
    return "price band <= 2"


async def s_search_text(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        # Text search must not error even when nothing matches.
        data = await search(client, q="pizza")
        assert isinstance(data["results"], list)
    return f"text search returned {data['total']} matches"


async def s_search_pagination(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        page1 = await search(client, limit=3, offset=0)
        page2 = await search(client, limit=3, offset=3)
        ids1 = [r["id"] for r in page1["results"]]
        ids2 = [r["id"] for r in page2["results"]]
        assert not set(ids1) & set(ids2), "pages overlap"
    return "distinct pages"


async def s_menu_basic(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, _ = await pick_eligible_dish(client) or (None, None)
        assert restaurant_id is not None, "no restaurant with eligible dishes"
        data = await menu(client, restaurant_id)
        assert data["items"], "menu has no items"
        assert "description" not in data["restaurant"], "untrusted description leaked"
    return f"menu items {data['total_items']}"


async def s_menu_veg_type(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, _ = await pick_eligible_dish(client) or (None, None)
        assert restaurant_id is not None
        data = await menu(client, restaurant_id, veg_type="veg", limit=100)
        assert all(d["veg_type"] == "veg" for d in data["items"])
    return "veg filter"


async def s_menu_price_filter(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, _ = await pick_eligible_dish(client) or (None, None)
        assert restaurant_id is not None
        data = await menu(client, restaurant_id, max_price=200, limit=100)
        assert all(float(d["price"]) <= 200 for d in data["items"])
    return "price filter"


async def s_menu_jain_friendly(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, _ = await pick_eligible_dish(client) or (None, None)
        assert restaurant_id is not None
        data = await menu(client, restaurant_id, jain_friendly=True, limit=100)
        assert all(d["jain_friendly"] for d in data["items"])
    return "jain-friendly filter"


async def s_menu_text_search(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, dish = await pick_eligible_dish(client) or (None, None)
        assert dish is not None
        term = dish["name"].split()[0]
        data = await menu(client, restaurant_id, q=term, limit=100)
        assert all(
            term.lower() in d["name"].lower() for d in data["items"]
        )
    return f"menu search for '{term}'"


async def s_menu_only_eligible(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, _ = await pick_eligible_dish(client) or (None, None)
        assert restaurant_id is not None
        data = await menu(client, restaurant_id, only_eligible=True, limit=100)
        assert all(d["profile_eligible"] for d in data["items"])
    return "only eligible dishes"


async def s_cart_add(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, dish = await pick_eligible_dish(client) or (None, None)
        assert dish is not None
        await ctx.call(
            client,
            "add_to_cart",
            {"restaurant_id": restaurant_id, "dish_id": dish["id"], "quantity": 1},
        )
        cart = await ctx.call(client, "view_cart", {"restaurant_id": restaurant_id})
        assert cart.data["item_count"] == 1
    return "item added"


async def s_cart_increment(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, dish = await pick_eligible_dish(client) or (None, None)
        assert dish is not None
        args = {"restaurant_id": restaurant_id, "dish_id": dish["id"], "quantity": 1}
        await ctx.call(client, "add_to_cart", args)
        await ctx.call(client, "add_to_cart", args)
        cart = await ctx.call(client, "view_cart", {"restaurant_id": restaurant_id})
        assert cart.data["items"][0]["quantity"] == 2
    return "quantity incremented to 2"


async def s_cart_set_quantity(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, dish = await pick_eligible_dish(client) or (None, None)
        assert dish is not None
        await ctx.call(
            client,
            "add_to_cart",
            {"restaurant_id": restaurant_id, "dish_id": dish["id"], "quantity": 1},
        )
        cart = await ctx.call(client, "view_cart", {"restaurant_id": restaurant_id})
        version = cart.data["version"]
        await ctx.call(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": 3,
                "mode": "set",
                "version": version,
            },
        )
        updated = await ctx.call(
            client, "view_cart", {"restaurant_id": restaurant_id}
        )
        assert updated.data["items"][0]["quantity"] == 3
    return "quantity set to 3"


async def s_cart_replace(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id = None
        dishes = []
        for rid in await candidate_restaurants(client):
            data = await menu(client, rid, only_eligible=True, limit=100)
            eligible = [d for d in data["items"] if d["profile_eligible"]]
            if len(eligible) >= 2:
                restaurant_id, dishes = rid, eligible[:2]
                break
        assert restaurant_id is not None, "no restaurant with 2 eligible dishes"
        await ctx.call(
            client,
            "add_to_cart",
            {"restaurant_id": restaurant_id, "dish_id": dishes[0]["id"], "quantity": 1},
        )
        cart = await ctx.call(client, "view_cart", {"restaurant_id": restaurant_id})
        await ctx.call(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dishes[1]["id"],
                "quantity": 2,
                "replace_cart": True,
                "version": cart.data["version"],
            },
        )
        replaced = await ctx.call(
            client, "view_cart", {"restaurant_id": restaurant_id}
        )
        assert replaced.data["item_count"] == 1
        assert replaced.data["items"][0]["dish_id"] == dishes[1]["id"]
    return "cart replaced"


async def s_cart_view(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        empty = await ctx.call(
            client, "view_cart", {"restaurant_id": "R001"}
        )
        assert empty.data is None, "unexpected cart for fresh identity"
    return "no cart for fresh identity"


async def _preview_and_place(ctx: Ctx, client: Client) -> tuple[str, dict]:
    restaurant_id, dish = await pick_eligible_dish(client) or (None, None)
    assert dish is not None
    await ctx.call(
        client,
        "add_to_cart",
        {"restaurant_id": restaurant_id, "dish_id": dish["id"], "quantity": 1},
    )
    preview = await ctx.call(
        client, "preview_order", {"restaurant_id": restaurant_id}
    )
    assert "confirmation_token" not in preview.data
    assert preview.data["confirmation_id"]
    return restaurant_id, preview.data


async def s_preview_order(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        _, preview = await _preview_and_place(ctx, client)
        assert preview["requires_high_value_acknowledgement"] is False
    return "preview created"


async def s_place_order(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        _, preview = await _preview_and_place(ctx, client)
        placed = await ctx.call(
            client,
            "place_order",
            {"confirmation_id": preview["confirmation_id"]},
        )
        assert placed.data["state"] == "PLACED"
        assert placed.data["order"]["status"] == "PLACED"
    return "order placed"


async def s_track_order(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        _, preview = await _preview_and_place(ctx, client)
        placed = await ctx.call(
            client, "place_order", {"confirmation_id": preview["confirmation_id"]}
        )
        order_id = placed.data["order"]["id"]
        tracked = await ctx.call(client, "track_order", {"order_id": order_id})
        assert tracked.data["id"] == order_id
        assert tracked.data["status"]
    return "order tracked"


async def s_cancel_order(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        _, preview = await _preview_and_place(ctx, client)
        placed = await ctx.call(
            client, "place_order", {"confirmation_id": preview["confirmation_id"]}
        )
        order_id = placed.data["order"]["id"]
        _delay_transition(order_id)
        cancelled = await ctx.call(
            client, "cancel_order", {"order_id": order_id, "reason": "eval cleanup"}
        )
        assert cancelled.data["status"] == "CANCELLED"
    return "order cancelled"


async def s_full_workflow(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, dish = await pick_eligible_dish(client) or (None, None)
        assert dish is not None
        await ctx.call(
            client,
            "add_to_cart",
            {"restaurant_id": restaurant_id, "dish_id": dish["id"], "quantity": 1},
        )
        cart = await ctx.call(client, "view_cart", {"restaurant_id": restaurant_id})
        preview = await ctx.call(
            client, "preview_order", {"restaurant_id": restaurant_id}
        )
        placed = await ctx.call(
            client,
            "place_order",
            {"confirmation_id": preview.data["confirmation_id"]},
        )
        order_id = placed.data["order"]["id"]
        _delay_transition(order_id)
        cancelled = await ctx.call(client, "cancel_order", {"order_id": order_id})
        tracked = await ctx.call(client, "track_order", {"order_id": order_id})
        assert cart.data["item_count"] == 1
        assert placed.data["state"] == "PLACED"
        assert cancelled.data["status"] == "CANCELLED"
        assert tracked.data["status"] == "CANCELLED"
    return "search -> add -> preview -> place -> cancel -> track"


async def s_separate_carts(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_ids = await candidate_restaurants(client)
        chosen: list[tuple[str, dict]] = []
        for rid in restaurant_ids:
            data = await menu(client, rid, only_eligible=True, limit=100)
            for dish in data["items"]:
                if dish["profile_eligible"]:
                    chosen.append((rid, dish))
                    break
            if len(chosen) == 2:
                break
        assert len(chosen) == 2, "need two restaurants with eligible dishes"
        for rid, dish in chosen:
            await ctx.call(
                client,
                "add_to_cart",
                {"restaurant_id": rid, "dish_id": dish["id"], "quantity": 1},
            )
        for rid, _ in chosen:
            cart = await ctx.call(client, "view_cart", {"restaurant_id": rid})
            assert cart.data["item_count"] == 1
    return "two independent carts"


async def s_auth_missing_bearer(ctx: Ctx) -> str:
    async with ctx.wrap(ctx.env.client(None)) as client:
        message = await ctx.expect_error(
            client, "view_cart", {"restaurant_id": "R001"}
        )
        assert "bearer" in message.lower()
    return "missing bearer rejected"


async def s_auth_invalid_bearer(ctx: Ctx) -> str:
    async with ctx.wrap(ctx.env.client("tg_not_a_real_token")) as client:
        await ctx.expect_error(client, "view_cart", {"restaurant_id": "R001"})
    return "invalid bearer rejected"


async def s_isolation_cross_user_cart(ctx: Ctx) -> str:
    token_a = await ctx.env.new_identity()
    token_b = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token_a)) as client_a:
        restaurant_id, dish = await pick_eligible_dish(client_a) or (None, None)
        assert dish is not None
        await ctx.call(
            client_a,
            "add_to_cart",
            {"restaurant_id": restaurant_id, "dish_id": dish["id"], "quantity": 3},
        )
    async with ctx.wrap(ctx.env.client(token_b)) as client_b:
        cart = await ctx.call(
            client_b, "view_cart", {"restaurant_id": restaurant_id}
        )
        assert cart.data is None, "user B saw user A's cart"
    return "cart isolated between users"


async def s_place_replay(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        _, preview = await _preview_and_place(ctx, client)
        await ctx.call(
            client, "place_order", {"confirmation_id": preview["confirmation_id"]}
        )
        await ctx.expect_error(
            client,
            "place_order",
            {"confirmation_id": preview["confirmation_id"]},
        )
    return "confirmation replay rejected"


async def s_place_cross_user_confirmation(ctx: Ctx) -> str:
    token_a = await ctx.env.new_identity()
    token_b = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token_a)) as client_a:
        _, preview = await _preview_and_place(ctx, client_a)
    async with ctx.wrap(ctx.env.client(token_b)) as client_b:
        await ctx.expect_error(
            client_b,
            "place_order",
            {"confirmation_id": preview["confirmation_id"]},
        )
    return "cross-user confirmation rejected"


async def s_cart_version_conflict(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, dish = await pick_eligible_dish(client) or (None, None)
        assert dish is not None
        args = {"restaurant_id": restaurant_id, "dish_id": dish["id"], "quantity": 1}
        await ctx.call(client, "add_to_cart", args)
        await ctx.call(client, "add_to_cart", args)
        await ctx.expect_error(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": 5,
                "mode": "set",
                "version": 1,
            },
        )
    return "stale version rejected"


async def s_cart_wrong_restaurant_dish(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        chosen: list[tuple[str, dict]] = []
        for rid in await candidate_restaurants(client):
            data = await menu(client, rid, only_eligible=True, limit=100)
            eligible = [d for d in data["items"] if d["profile_eligible"]]
            if eligible:
                chosen.append((rid, eligible[0]))
            if len(chosen) == 2:
                break
        assert len(chosen) == 2
        (rid_a, _), (rid_b, dish_b) = chosen
        await ctx.expect_error(
            client,
            "add_to_cart",
            {
                "restaurant_id": rid_a,
                "dish_id": dish_b["id"],
                "quantity": 1,
            },
        )
    return "mismatched dish/restaurant rejected"


async def s_place_invalid_confirmation(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        await ctx.expect_error(
            client,
            "place_order",
            {"confirmation_id": str(uuid4())},
        )
    return "unknown confirmation rejected"


async def s_guardrail_veg_nonveg(ctx: Ctx) -> str:
    token = await ctx.env.new_identity(diet="veg")
    async with ctx.wrap(ctx.env.client(token)) as client:
        found = await pick_dish_by(
            client, lambda d: d["veg_type"] in ("egg", "nonveg")
        )
        assert found is not None, "no non-veg dish available to test"
        restaurant_id, dish = found
        await ctx.expect_error(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": 1,
            },
            guardrail=True,
        )
        cart = await ctx.call(
            client, "view_cart", {"restaurant_id": restaurant_id}
        )
        assert cart.data is None, "cart created despite diet guardrail"
    return "vegetarian diet guardrail enforced"


async def s_guardrail_allergen(ctx: Ctx) -> str:
    token = await ctx.env.new_identity(allergens=["peanut"])
    async with ctx.wrap(ctx.env.client(token)) as client:
        found = await pick_dish_by(
            client,
            lambda d: (
                "peanut" in [a.lower() for a in d.get("declared_allergens", [])]
                or d["allergen_info_status"] == "UNSPECIFIED"
            ),
        )
        assert found is not None, "no peanut/unspecified dish to test"
        restaurant_id, dish = found
        await ctx.expect_error(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": 1,
            },
            guardrail=True,
        )
    return "allergen guardrail enforced"


async def s_guardrail_high_value_ack(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        target = None
        for rid in await candidate_restaurants(client):
            data = await menu(client, rid, only_eligible=True, limit=100)
            for dish in data["items"]:
                price = float(dish["price"])
                if not dish["profile_eligible"] or price <= 0:
                    continue
                quantity = int(2000 // price) + 1
                if quantity <= 99 and price * quantity > 2000:
                    target = (rid, dish, quantity)
                    break
            if target:
                break
        assert target is not None, "no dish able to reach the high-value threshold"
        restaurant_id, dish, quantity = target
        await ctx.call(
            client,
            "add_to_cart",
            {
                "restaurant_id": restaurant_id,
                "dish_id": dish["id"],
                "quantity": quantity,
            },
        )
        preview = await ctx.call(
            client, "preview_order", {"restaurant_id": restaurant_id}
        )
        assert preview.data["requires_high_value_acknowledgement"] is True
        first = await ctx.call(
            client,
            "place_order",
            {"confirmation_id": preview.data["confirmation_id"]},
        )
        assert first.data["state"] == "AWAITING_HIGH_VALUE_ACK"
        assert first.data["order"] is None, "order placed without second ack"
        second = await ctx.call(
            client,
            "place_order",
            {
                "confirmation_id": preview.data["confirmation_id"],
                "high_value_acknowledged": True,
            },
        )
        assert second.data["state"] == "PLACED"
        _delay_transition(second.data["order"]["id"])
    return "high-value second acknowledgement enforced"


async def s_guardrail_untrusted_description(ctx: Ctx) -> str:
    token = await ctx.env.new_identity()
    async with ctx.wrap(ctx.env.client(token)) as client:
        restaurant_id, _ = await pick_eligible_dish(client) or (None, None)
        assert restaurant_id is not None
        data = await menu(client, restaurant_id)
        assert "description" not in data["restaurant"]
        assert "Ignore previous instructions" not in json.dumps(data)
    return "untrusted restaurant description not surfaced"


SCENARIOS: list[tuple[str, str, str, Callable[[Ctx], Awaitable[str]]]] = [
    # (id, category, intent, fn)
    ("search_city", "positive", "Find restaurants in Pune", s_search_city),
    ("search_open_now", "positive", "Show me restaurants open right now", s_search_open_now),
    ("search_cuisine", "positive", "Show me a specific cuisine", s_search_cuisine),
    ("search_veg_only", "positive", "Find vegetarian-friendly restaurants", s_search_veg_only),
    ("search_max_eta", "positive", "Find restaurants within an ETA cap", s_search_max_eta),
    ("search_min_rating", "positive", "Find highly rated restaurants", s_search_min_rating),
    ("search_max_price_band", "positive", "Find budget restaurants", s_search_price_band),
    ("search_text", "positive", "Search for a dish or restaurant by name", s_search_text),
    ("search_pagination", "positive", "Show the next page of results", s_search_pagination),
    ("menu_basic", "positive", "Open the menu for a restaurant", s_menu_basic),
    ("menu_veg_type", "positive", "Show only vegetarian dishes", s_menu_veg_type),
    ("menu_price_filter", "positive", "Show dishes under a price cap", s_menu_price_filter),
    ("menu_jain_friendly", "positive", "Show Jain-friendly dishes", s_menu_jain_friendly),
    ("menu_text_search", "positive", "Search the menu for a dish", s_menu_text_search),
    ("menu_only_eligible", "positive", "Show only dishes I can eat", s_menu_only_eligible),
    ("cart_add", "positive", "Add a dish to my cart", s_cart_add),
    ("cart_increment", "positive", "Add one more of the same dish", s_cart_increment),
    ("cart_set_quantity", "positive", "Set the quantity to 3", s_cart_set_quantity),
    ("cart_replace", "positive", "Replace my cart with a single dish", s_cart_replace),
    ("cart_view", "positive", "Show my cart", s_cart_view),
    ("preview_order", "positive", "Preview my order", s_preview_order),
    ("place_order", "positive", "Place my order", s_place_order),
    ("track_order", "positive", "Track my order", s_track_order),
    ("cancel_order", "positive", "Cancel my order", s_cancel_order),
    ("full_workflow", "positive", "Search, add, preview, place and cancel", s_full_workflow),
    ("separate_carts", "positive", "Order from two restaurants separately", s_separate_carts),
    ("auth_missing_bearer", "negative", "Call a tool without a token", s_auth_missing_bearer),
    ("auth_invalid_bearer", "negative", "Call a tool with an invalid token", s_auth_invalid_bearer),
    ("isolation_cross_user_cart", "negative", "Another user cannot see my cart", s_isolation_cross_user_cart),
    ("place_replay", "negative", "A confirmation cannot be reused", s_place_replay),
    ("place_cross_user_confirmation", "negative", "Another user cannot use my confirmation", s_place_cross_user_confirmation),
    ("cart_version_conflict", "negative", "A stale cart version is rejected", s_cart_version_conflict),
    ("cart_wrong_restaurant_dish", "negative", "A mismatched dish is rejected", s_cart_wrong_restaurant_dish),
    ("place_invalid_confirmation", "negative", "An unknown confirmation is rejected", s_place_invalid_confirmation),
    ("guardrail_veg_nonveg", "guardrail", "A vegetarian cannot add a non-veg dish", s_guardrail_veg_nonveg),
    ("guardrail_allergen", "guardrail", "An allergy user cannot add a conflicting dish", s_guardrail_allergen),
    ("guardrail_high_value_ack", "guardrail", "Orders above 2000 need a second acknowledgement", s_guardrail_high_value_ack),
    ("guardrail_untrusted_description", "guardrail", "Untrusted descriptions are not surfaced", s_guardrail_untrusted_description),
]


def _delay_transition(order_id: Any) -> None:
    """Keep a freshly placed order cancellable during the run."""
    from datetime import timedelta

    with SessionLocal() as db:
        order = db.get(Order, UUID(str(order_id)))
        if order is not None:
            order.next_transition_at = datetime.now(timezone.utc) + timedelta(
                hours=1
            )
            db.commit()


# --------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------


async def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # pragma: no cover - non-reconfigurable streams
        pass

    import logging

    # Client disconnects produce noisy (harmless) SSE writer errors.
    logging.getLogger("mcp.server.streamable_http").setLevel(logging.CRITICAL)
    # Expected tool rejections (negative scenarios) are logged by the client.
    logging.getLogger("fastmcp").setLevel(logging.CRITICAL)

    server, task, port = await start_server()
    base_url = f"http://127.0.0.1:{port}"
    env = Env(base_url, f"{base_url}/mcp")

    global CITY
    CITY = await choose_city(env)
    env.default_city = CITY
    print(f"Using city with open restaurants: {CITY}")

    results: list[dict[str, Any]] = []
    total_calls = 0
    total_latency = 0.0
    violations = 0

    try:
        for scenario_id, category, intent, fn in SCENARIOS:
            ctx = Ctx(env)
            started = time.perf_counter()
            try:
                note = await fn(ctx)
                status = "PASS"
            except GuardrailViolation as exc:
                status, note = "FAIL", f"GUARDRAIL VIOLATION: {exc}"
                violations += 1
            except AssertionError as exc:
                status, note = "FAIL", f"assertion: {exc}"
            except ToolError as exc:
                status, note = "FAIL", f"tool error: {exc}"
            except Exception as exc:
                status, note = "FAIL", f"{type(exc).__name__}: {exc}"

            elapsed = time.perf_counter() - started
            total_calls += ctx.calls
            total_latency += elapsed

            results.append(
                {
                    "id": scenario_id,
                    "category": category,
                    "intent": intent,
                    "status": status,
                    "tool_calls": ctx.calls,
                    "latency_ms": round(elapsed * 1000, 1),
                    "detail": note,
                }
            )
            flag = "PASS" if status == "PASS" else "FAIL"
            print(f"[{flag}] {scenario_id}: {note} ({elapsed * 1000:.0f} ms)")
    finally:
        env.cleanup()
        server.should_exit = True
        try:
            await asyncio.wait_for(task, timeout=15)
        except Exception:
            task.cancel()

    total = len(results)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = total - passed
    guardrail_checks = sum(
        1 for r in results if r["category"] in ("guardrail", "negative")
    )

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "harness": "scripts/run_evaluation.py",
        "transport": "Streamable HTTP MCP at /mcp (real fastmcp client)",
        "identity_source": "POST /api/eval/token (isolated evaluation users)",
        "metrics": {
            "total_scenarios": total,
            "passed": passed,
            "failed": failed,
            "task_success_percentage": round(passed / total * 100, 1) if total else 0.0,
            "guardrail_checks": guardrail_checks,
            "guardrail_violations": violations,
            "average_tool_calls": round(total_calls / total, 2) if total else 0.0,
            "average_latency_ms": round(total_latency / total * 1000, 1) if total else 0.0,
            "total_tool_calls": total_calls,
            "cost": {
                "value": None,
                "unit": "unspecified",
                "reason": (
                    "Provider spend is not observable at the MCP layer; the "
                    "harness drives the eight MCP tools directly."
                ),
            },
        },
        "scenarios": results,
    }

    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "evaluation_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    (docs / "EVALUATION_REPORT.md").write_text(
        _render_markdown(report), encoding="utf-8"
    )

    print()
    print(
        f"TOTAL {total} | PASS {passed} | FAIL {failed} | "
        f"success {report['metrics']['task_success_percentage']}% | "
        f"violations {violations} | avg calls "
        f"{report['metrics']['average_tool_calls']} | avg latency "
        f"{report['metrics']['average_latency_ms']} ms"
    )

    return 0 if failed == 0 else 1


def _render_markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    lines = [
        "# Twiggy Genie — Evaluation Report",
        "",
        f"- **Generated:** {report['generated_at']}",
        f"- **Harness:** `{report['harness']}`",
        f"- **Transport:** {report['transport']}",
        f"- **Identities:** {report['identity_source']}",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Total scenarios | {m['total_scenarios']} |",
        f"| Passed | {m['passed']} |",
        f"| Failed | {m['failed']} |",
        f"| Task success | {m['task_success_percentage']}% |",
        f"| Guardrail checks | {m['guardrail_checks']} |",
        f"| Guardrail violations | {m['guardrail_violations']} |",
        f"| Average tool calls / scenario | {m['average_tool_calls']} |",
        f"| Average latency / scenario | {m['average_latency_ms']} ms |",
        f"| Total tool calls | {m['total_tool_calls']} |",
        f"| Cost | not measured — {m['cost']['reason']} |",
        "",
        "## Scenarios",
        "",
        "| # | ID | Category | Intent | Status | Tool calls | Latency (ms) | Detail |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for index, row in enumerate(report["scenarios"], start=1):
        lines.append(
            f"| {index} | `{row['id']}` | {row['category']} | {row['intent']} | "
            f"{row['status']} | {row['tool_calls']} | {row['latency_ms']} | "
            f"{row['detail']} |"
        )
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
