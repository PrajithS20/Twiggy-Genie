import asyncio
import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from . import commerce
from .auth import CITY_CENTERS, UserID
from .db import Order, Session

router = APIRouter(prefix="/api")


@router.get("/evaluation")
def evaluation(user: UserID):
    path = Path(__file__).resolve().parents[1] / "eval-results.json"
    return json.loads(path.read_text(encoding="utf-8"))["metrics"] if path.exists() else {}


@lru_cache(maxsize=24)
def city_weather(city: str, hour: int):
    lat, lng = CITY_CENTERS[city]
    try:
        response = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation"},
            timeout=3,
        )
        response.raise_for_status()
        current = response.json()["current"]
        if current["precipitation"] > 0:
            return "Spicy street food for the rain"
        if current["temperature_2m"] >= 32:
            return "A light salad for the heat"
        if current["temperature_2m"] < 20:
            return "Hot dosa for a cool day"
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return ""


@router.get("/weather/{city}")
def weather(city: str, user: UserID):
    return {
        "suggestion": city_weather(city, int(time.time()) // 3600) if city in CITY_CENTERS else ""
    }


class CartChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str
    quantity: int = Field(ge=0, le=100, strict=True)
    replace_id: str | None = None


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str
    confirm_large_order: StrictBool = False


@router.get("/restaurants")
def restaurants(
    user: UserID, filters: Annotated[commerce.Filters, Query()]
) -> commerce.SearchResults:
    return commerce.catalogue(user, filters)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(user: UserID, restaurant_id: str) -> commerce.RestaurantMatch:
    return commerce.catalogue(user, commerce.Filters(), restaurant_id)


@router.get("/cart")
def view_cart(user: UserID) -> commerce.Cart:
    return commerce.view_cart(user)


@router.put("/cart")
def change_cart(user: UserID, change: CartChange) -> commerce.Cart:
    return commerce.change_cart(user, change.dish_id, change.quantity, replace_id=change.replace_id)


@router.post("/orders/preview")
def preview(user: UserID) -> commerce.Checkout:
    return commerce.preview_order(user)


@router.post("/orders")
def place(user: UserID, confirmation: Confirmation) -> commerce.Receipt:
    return commerce.place_order(
        user, confirmation.confirmation_id, confirmation.confirm_large_order
    )


@router.get("/orders")
def order_history(user: UserID) -> list[commerce.Receipt]:
    with Session() as db:
        orders = db.scalars(
            select(Order)
            .where(Order.user_id == user)
            .order_by(Order.placed_at.desc(), Order.id.desc())
            .limit(50)
        )
        return [commerce.receipt(order) for order in orders]


@router.get("/orders/{order_id}")
def track(user: UserID, order_id: str) -> commerce.Receipt:
    return commerce.get_order(user, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(user: UserID, order_id: str) -> commerce.Receipt:
    return commerce.get_order(user, order_id, cancel=True)


@router.get("/orders/{order_id}/events")
async def order_events(user: UserID, order_id: str):
    current = await run_in_threadpool(commerce.get_order, user, order_id)

    async def updates():
        last = ""
        while True:
            order = await run_in_threadpool(commerce.get_order, user, current.order_id)
            if last != order.status:
                yield "data: " + order.model_dump_json() + "\n\n"
                last = order.status
            if order.status in ("CANCELLED", "DELIVERED"):
                break
            await asyncio.sleep(1)

    return StreamingResponse(
        updates(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )
