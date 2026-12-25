"""Check an actual HTTP deployment with a fresh, isolated evaluator account."""

import argparse
import asyncio

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def check(base_url: str):
    profile = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(f"{base_url}/api/eval/token", json=profile)
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]
        async with (
            streamable_http_client(f"{base_url}/mcp", http_client=client) as streams,
            ClientSession(*streams[:2]) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            print("Tools:", ", ".join(tool.name for tool in tools.tools))

            async def call(name, **args):
                result = await session.call_tool(name, args)
                if result.isError:
                    raise RuntimeError(f"{name} failed: {result.content}")
                return result.structuredContent

            search = await call("search_restaurants", query="Mysore Masala Dosa", max_price=350)
            assert search["restaurants"]
            menu = await call("get_menu", restaurant_id="R001")
            assert any(row["dish_id"] == "D0001" for row in menu["dishes"])
            assert (await session.call_tool("add_to_cart", {"dish_id": "D0010"})).isError
            assert (await call("view_cart"))["total"] == 0
            await call("add_to_cart", dish_id="D0001", quantity=1)
            preview = await call("preview_order")
            assert preview["cart"]["total"] == 343
            order = await call("place_order", confirmation_id=preview["confirmation_id"])
            tracked = await call("track_order", order_id=order["order_id"])
            assert tracked["status"] == "PLACED"
            cancelled = await call("cancel_order", order_id=order["order_id"])
            assert cancelled["status"] == "CANCELLED"
            print("PASS: search, menu, allergen rejection, cart, preview, place, track, cancel")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base_url", nargs="?", default="http://127.0.0.1:8000")
    asyncio.run(check(parser.parse_args().base_url.rstrip("/")))
