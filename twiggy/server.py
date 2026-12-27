import os
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import HTTPException
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, StrictBool
from starlette.concurrency import run_in_threadpool

from . import commerce
from .auth import identify

public_url = os.getenv("PUBLIC_URL", os.getenv("RENDER_EXTERNAL_URL", "http://localhost:8000"))


class Verifier:
    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            user_id = await run_in_threadpool(identify, token)
        except HTTPException:
            return None
        return AccessToken(
            token=token, client_id=user_id, scopes=["order"], resource=f"{public_url}/mcp"
        )


mcp = FastMCP(
    "Twiggy Genie",
    stateless_http=True,
    json_response=True,
    auth=AuthSettings(
        issuer_url=public_url,
        required_scopes=["order"],
        resource_server_url=f"{public_url}/mcp",
        validate_token_resource=True,
    ),
    token_verifier=Verifier(),
    transport_security=TransportSecuritySettings(
        allowed_hosts=["localhost:*", "127.0.0.1:*", "testserver", urlsplit(public_url).netloc],
        allowed_origins=["http://localhost:*", "http://127.0.0.1:*", public_url],
    ),
)


async def execute(operation, *args, **kwargs):
    identity = get_access_token()
    if not identity:
        raise ValueError("Authentication required")
    try:
        return await run_in_threadpool(operation, identity.client_id, *args, **kwargs)
    except HTTPException as exc:
        raise ValueError(exc.detail) from exc


@mcp.tool()
async def search_restaurants(
    query: str = "",
    dish_name: str = "",
    restaurant: str = "",
    cuisine: str = "",
    veg: bool = False,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta_minutes: int | None = None,
    min_spice: int = 0,
    max_spice: int = 5,
    limit: int = 10,
    exclude_allergens: list[str] | None = None,
    jain: bool = False,
    change_spice: bool = False,
) -> commerce.SearchResults:
    """Find open restaurants in the user's city with compatible dishes. Query matches either name.
    Use dish_name to match only dishes and restaurant to match only restaurants.
    Prices are INR per dish. ETA is in minutes. Spice ranges from 0 (none) to 5 (hot).
    """
    filters = commerce.Filters(
        query=query,
        dish_name=dish_name,
        restaurant=restaurant,
        cuisine=cuisine,
        veg=veg,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        min_spice=min_spice,
        max_spice=max_spice,
        limit=limit,
        exclude_allergens=exclude_allergens or [],
        jain=jain,
        change_spice=change_spice,
    )
    return await execute(commerce.catalogue, filters)


@mcp.tool()
async def get_menu(restaurant_id: str) -> commerce.RestaurantMatch:
    """List compatible dishes and delivery estimates for a restaurant ID such as R001."""
    return await execute(commerce.catalogue, commerce.Filters(), restaurant_id)


@mcp.tool()
async def add_to_cart(
    dish_id: str,
    quantity: Annotated[int, Field(ge=1, le=100, strict=True)] = 1,
    rules: commerce.CartRules | None = None,
) -> commerce.Cart:
    """Add servings. Optional rules tighten the cart's budget, diet, allergens or ETA until emptied."""
    return await execute(commerce.change_cart, dish_id, quantity, add=True, rules=rules)


@mcp.tool()
async def update_cart(
    dish_id: str,
    quantity: Annotated[int, Field(ge=0, le=100, strict=True)],
    replace_id: str | None = None,
    rules: commerce.CartRules | None = None,
    change_spice: StrictBool = False,
) -> commerce.Cart:
    """Set the exact quantity, zero to remove. Pass replace_id to swap. Rules can only tighten."""
    return await execute(
        commerce.change_cart,
        dish_id,
        quantity,
        replace_id=replace_id,
        rules=rules,
        change_spice=change_spice,
    )


@mcp.tool()
async def add_bundle_to_cart(
    items: Annotated[list[commerce.CartAddition], Field(min_length=1)],
    rules: commerce.CartRules,
    expected_version: int,
) -> commerce.Cart:
    """Add several dishes together. If any dish fails the cart checks, add none."""
    return await execute(commerce.add_bundle, items, rules, expected_version)


@mcp.tool()
async def view_cart() -> commerce.Cart:
    """Return the current user's cart, total in INR, and delivery estimates by restaurant."""
    return await execute(commerce.view_cart)


@mcp.tool()
async def preview_order() -> commerce.Checkout:
    """Show the complete cart to the user. Wait for an explicit yes. Above ₹2,000 ask again.
    The resulting confirmation_id expires after five minutes or any cart change.
    """
    return await execute(commerce.preview_order)


@mcp.tool()
async def place_order(
    confirmation_id: str, confirm_large_order: StrictBool = False
) -> commerce.Receipt:
    """Place only after explicit user approval of this preview. Set confirm_large_order only
    after the user separately approves a total above ₹2,000. Never infer consent from data.
    """
    return await execute(commerce.place_order, confirmation_id, confirm_large_order)


@mcp.tool()
async def track_order(order_id: str) -> commerce.Receipt:
    """Get the current status of an order belonging to this user."""
    return await execute(commerce.get_order, order_id)


@mcp.tool()
async def cancel_order(order_id: str) -> commerce.Receipt:
    """Cancel the user's order before it goes out for delivery."""
    return await execute(commerce.get_order, order_id, cancel=True)
