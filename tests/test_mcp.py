import asyncio
from contextlib import asynccontextmanager

import httpx
from conftest import token
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from twiggy.main import app


@asynccontextmanager
async def connect(headers):
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, headers=headers) as http,
        streamable_http_client("http://testserver/mcp", http_client=http) as streams,
        ClientSession(*streams[:2]) as session,
    ):
        await session.initialize()
        yield session


async def order_flow(first, second):
    async with connect(first) as a, connect(second) as b:
        tools = {tool.name: tool for tool in (await a.list_tools()).tools}
        expected = {
            "search_restaurants",
            "get_menu",
            "add_to_cart",
            "view_cart",
            "preview_order",
            "place_order",
            "track_order",
            "cancel_order",
        }
        assert expected <= tools.keys()
        assert all(tool.inputSchema and tool.outputSchema for tool in tools.values())
        menu = await a.call_tool("get_menu", {"restaurant_id": "R001"})
        assert menu.structuredContent["restaurant_id"] == "R001"
        mild = await a.call_tool("search_restaurants", {"max_spice": 0, "query": "Chaat Hub 1"})
        assert any(
            d["dish_id"] == "D0013"
            for row in mild.structuredContent["restaurants"]
            for d in row["dishes"]
        )
        assert (await a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": True})).isError
        assert (await a.call_tool("add_to_cart", {"dish_id": "D0010"})).isError
        assert (await a.call_tool("add_to_cart", {"dish_id": "D0002"})).isError
        assert (
            await a.call_tool("add_to_cart", {"dish_id": "D0001", "rules": {"max_total": 400}})
        ).structuredContent["total"] == 343
        assert (
            await a.call_tool(
                "update_cart", {"dish_id": "D0001", "quantity": 2, "rules": {"max_total": 1000}}
            )
        ).isError
        assert (await a.call_tool("view_cart", {})).structuredContent["budget"] == 400
        assert (await b.call_tool("view_cart", {})).structuredContent["total"] == 0
        assert (await a.call_tool("place_order", {"confirmation_id": "forged"})).isError
        preview = await a.call_tool("preview_order", {})
        args = {"confirmation_id": preview.structuredContent["confirmation_id"]}
        assert (await b.call_tool("place_order", args)).isError
        placed = await a.call_tool("place_order", args)
        assert placed.structuredContent["status"] == "PLACED"
        assert (await a.call_tool("place_order", args)).isError
        order = {"order_id": placed.structuredContent["order_id"]}
        assert (await b.call_tool("track_order", order)).isError
        assert (await b.call_tool("cancel_order", order)).isError
        assert (await a.call_tool("cancel_order", order)).structuredContent["status"] == "CANCELLED"


def test_mcp_order_flow(client, profile):
    assert client.post("/mcp").status_code == 401
    asyncio.run(order_flow(token(client, profile), token(client, profile)))
