import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .auth import UserID, bearer, digest
from .db import Conversation, Order, Session, User
from .language import Intent, interpret

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)
YES = {"yes", "yes please", "yes, please", "haan", "ha", "han", "ji haan", "yes confirm"}
NO = {"no", "no thanks", "nahi", "nahin", "stop", "don't order", "do not order"}


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    dish_id: str | None = Field(None, pattern=r"^D\d{4}$")
    order_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    more: bool = False


def read_state(key, user_id):
    with Session() as db:
        row = db.get(Conversation, key)
        user = db.get(User, user_id)
        last = db.scalar(
            select(Order)
            .where(Order.user_id == user_id, ~Order.cancelled)
            .order_by(Order.placed_at.desc(), Order.id.desc())
            .limit(1)
        )
        return row.state if row else {}, user.profile, last


def save_state(key, state):
    with Session.begin() as db:
        db.merge(Conversation(token_digest=key, state=state))


@asynccontextmanager
async def connect(app, token):
    # Use the same MCP protocol and bearer checks without a second public network hop.
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"}
        ) as client,
        streamable_http_client("http://localhost:8000/mcp", http_client=client) as streams,
        ClientSession(*streams[:2]) as session,
    ):
        await session.initialize()
        yield session


class ToolFailure(Exception):
    pass


def summary(cart):
    lines = [f"{item['quantity']} × {item['name']} · ₹{item['subtotal']}" for item in cart["items"]]
    return "\n".join(lines + [f"Total ₹{cart['total']} · ETA {cart['eta_minutes']} min"])


class Genie:
    def __init__(self, session, state, profile, last, events, message):
        self.message = message
        self.recommendations = []
        self.has_more = False
        self.session = session
        self.state = state
        self.profile = profile
        self.last = last
        self.events = events
        self.mode = "local"
        self.tokens = (0, 0)
        self.cart = None
        self.order = None

    async def call(self, tool, **args):
        self.events.put_nowait({"type": "tool", "name": tool})
        result = await self.session.call_tool(tool, args)
        self.events.put_nowait({"type": "tool_result", "name": tool, "ok": not result.isError})
        if result.isError:
            raise ToolFailure(result.content[0].text.split("Error executing tool ")[-1])
        return result.structuredContent

    async def preview(self):
        if not self.cart["items"]:
            return "empty", "Your cart is empty. What would you like to eat?"
        if self.cart["total"] > self.state.get("max_total", self.profile["budget"]):
            return (
                "refuse",
                "The cart exceeds your requested budget. Reduce the quantity before ordering.",
            )
        for item in self.cart["items"]:
            if (
                set(item["allergens"]) & set(self.state.get("allergens", []))
                or (self.state.get("veg") and item["veg_type"] != "veg")
                or (self.state.get("jain") and not item["jain_friendly"])
                or (self.state.get("max_eta") and item["eta_minutes"] > self.state["max_eta"])
            ):
                return (
                    "refuse",
                    "The cart no longer matches your request. Please remove the conflicting dish.",
                )
        preview = await self.call("preview_order")
        self.cart = preview["cart"]
        self.state["preview"] = preview["confirmation_id"]
        self.state["large"] = preview["requires_second_confirmation"]
        self.state["second"] = False
        return "preview", "Here’s your cart\n" + summary(
            self.cart
        ) + "\nReply yes to place this order."

    async def approve(self):
        if not self.state.get("preview"):
            return "ask", "Which order would you like to confirm? I’ll show you a preview first."
        if self.state.get("large") and not self.state.get("second"):
            self.state["second"] = True
            return (
                "reconfirm",
                f"The total is ₹{self.cart['total']}, above ₹2,000. Reply yes again to confirm.",
            )
        key = self.state.pop("preview")
        self.order = await self.call(
            "place_order", confirmation_id=key, confirm_large_order=self.state.get("second", False)
        )
        self.state.clear()
        self.cart = await self.call("view_cart")
        return "placed", f"Order placed for ₹{self.order['cart']['total']}. I’ll track it here."

    async def edit(self, intent):
        items = self.cart["items"]
        if not items:
            return "ask", "Which dish would you like to add first?"
        if intent.action == "remove" and not intent.query:
            for item in items:
                self.cart = await self.call("update_cart", dish_id=item["dish_id"], quantity=0)
            self.state.clear()
            return "empty", "Your cart is empty."
        selected = [d for d in items if not intent.query or intent.query in d["name"].lower()]
        if len(selected) != 1:
            return "ask", "Which item in your cart should I change?"
        if intent.action == "edit" and not intent.quantity:
            return "ask", "How many servings would you like?"
        quantity = intent.quantity if intent.action == "edit" else 0
        limit = self.state.get("max_total", self.profile["budget"])
        item = selected[0]
        total = self.cart["total"] - item["subtotal"] + quantity * item["price"]
        if total > limit:
            return (
                "refuse",
                f"That would cost ₹{total}, above your ₹{limit} limit. How many servings would you like?",
            )
        self.cart = await self.call("update_cart", dish_id=item["dish_id"], quantity=quantity)
        return await self.preview()

    async def find(self, intent, text):
        items = self.cart["items"]
        swapping = intent.action == "swap"
        old = None
        if swapping:
            if len(items) == 1:
                old = items[0]
            else:
                matches = [
                    d
                    for d in items
                    if any(w in text.lower() for w in d["name"].lower().split() if len(w) > 3)
                ]
                if len(matches) != 1:
                    return "ask", "Which dish should I replace?"
                old = matches[0]
            if "less spicy" in text.lower() or "kam spicy" in text.lower():
                if old["spice_level"] == 0:
                    return "refuse", "This dish already has a spice level of zero."
                intent.max_spice = min(intent.max_spice, old["spice_level"] - 1)
        if not any(
            (
                intent.query,
                intent.cuisine,
                intent.veg,
                intent.jain,
                intent.light,
                intent.max_total,
                intent.max_eta,
                intent.min_spice,
                intent.max_spice < 5,
                swapping,
            )
        ):
            return (
                "ask",
                "What kind of food would you like, for example a dosa, biryani, or dessert?",
            )
        quantity = intent.quantity or (old["quantity"] if old else 1)
        limit = min(
            self.profile["budget"],
            self.state.get("max_total", self.profile["budget"]),
            intent.max_total or self.profile["budget"],
        )
        remaining = limit - self.cart["total"] + (old["subtotal"] if old else 0)
        if remaining < quantity:
            return "refuse", f"Your ₹{limit} limit leaves too little for that order."
        excluded = sorted(set(self.state.get("allergens", [])) | set(intent.allergens))
        veg = intent.veg or self.state.get("veg", False)
        jain = intent.jain or self.state.get("jain", False)
        eta = min(
            [n for n in (self.state.get("max_eta"), intent.max_eta) if n is not None], default=None
        )
        if any(
            set(d["allergens"]) & set(excluded)
            or (veg and d["veg_type"] != "veg")
            or (jain and not d["jain_friendly"])
            or (eta and d["eta_minutes"] > eta)
            for d in items
            if d != old
        ):
            return (
                "refuse",
                "Your current cart conflicts with that request. Please remove the conflicting item first.",
            )
        search = await self.call(
            "search_restaurants",
            query=intent.query,
            cuisine=intent.cuisine,
            min_spice=intent.min_spice,
            max_spice=intent.max_spice,
            max_price=remaining // quantity,
            max_eta_minutes=eta,
            veg=veg,
            jain=jain,
            exclude_allergens=excluded,
            limit=20,
        )
        candidates = [
            (r, d)
            for r in search["restaurants"]
            for d in r["dishes"]
            if (
                not items
                or (old and len(items) == 1)
                or r["restaurant_id"] == self.cart["restaurant_id"]
            )
            and (not old or self.message.dish_id or old["dish_id"] != d["dish_id"])
        ]
        if not candidates:
            label = intent.query or intent.cuisine or "a matching dish"
            self.state["alternative"] = intent.model_dump()
            return (
                "refuse",
                f"I couldn’t find {label} within your preferences and ₹{limit} limit. Would you like to see alternatives?",
            )
        self.state.pop("alternative", None)
        ranked = sorted(
            candidates,
            key=lambda pair: (
                pair[1]["price"] if intent.light else -pair[1]["rating"],
                pair[1]["eta_minutes"],
                -pair[0]["rating"],
                pair[1]["price"],
            ),
        )
        distinct = {}
        for restaurant, dish in ranked:
            distinct.setdefault(dish["name"].split(" (")[0], (restaurant, dish))
        options = list(distinct.values())
        offset = self.state.get("offset", 0) if self.message.dish_id else 0
        if self.message.more:
            offset = self.state.get("offset", 0) + 3
        if offset >= len(options):
            offset = 0
        page = options[offset : offset + 3]
        self.has_more = len(options) > 3
        self.state.update(
            offset=offset, search=intent.model_dump(), choices=[d["dish_id"] for _, d in page]
        )
        for restaurant, dish in page:
            checks = [
                "Restaurant open",
                f"Spice level {dish['spice_level']}/5",
                f"₹{limit - self.cart['total'] + (old['subtotal'] if old else 0) - quantity * dish['price']} left in budget",
            ]
            if dish["veg_type"] == "veg":
                checks.append("Vegetarian")
            if jain or self.profile["diet"] == "jain":
                checks.append("Jain-friendly")
            for allergen in sorted(set(excluded) | set(self.profile["allergens"])):
                checks.append(f"No {allergen.replace('_', ' ')} listed")
            if eta:
                checks.append(f"{eta - dish['eta_minutes']} min within your delivery limit")
            self.recommendations.append(
                {**dish, "restaurant": restaurant["name"], "checks": checks}
            )
        if self.message.more:
            return "options", "Here are more matching dishes. Choose one to update your cart."
        choice = self.message.dish_id
        if choice and not any(d["dish_id"] == choice for _, d in options):
            return "refuse", "That option is no longer available. Please choose a current dish."
        restaurant, dish = next(((r, d) for r, d in options if d["dish_id"] == choice), page[0])
        if old:
            self.cart = await self.call(
                "update_cart", dish_id=dish["dish_id"], quantity=quantity, replace_id=old["dish_id"]
            )
        else:
            self.cart = await self.call("add_to_cart", dish_id=dish["dish_id"], quantity=quantity)
        self.state.update(max_total=limit, allergens=excluded, veg=veg, jain=jain, max_eta=eta)
        status, message = await self.preview()
        if status == "preview":
            count = len(page)
            message = f"I found {count} matching {'dishes' if count != 1 else 'dish'}. I’ve added {dish['name']}. Reply yes to place this order."
        return status, message

    async def turn(self, text):
        normalized = text.lower().strip(" .!?")
        self.cart = await self.call("view_cart")
        if self.message.more or self.message.dish_id:
            if not self.state.get("search") or (
                self.message.dish_id and self.message.dish_id not in self.state.get("choices", [])
            ):
                return "ask", "Please search again to see current options."
            intent = Intent.model_validate(self.state["search"])
            if self.cart["items"]:
                intent.action = "swap"
                if len(self.cart["items"]) == 1:
                    intent.quantity = self.cart["items"][0]["quantity"]
            if self.message.dish_id:
                self.state.pop("preview", None)
            return await self.find(intent, text)
        if self.state.get("alternative") and normalized in YES | {
            "show alternatives",
            "alternatives",
        }:
            intent = Intent.model_validate(self.state.pop("alternative"))
            intent.query = ""
            intent.cuisine = ""
            intent.light = True
            self.message.more = True
            self.state["offset"] = -3
            return await self.find(intent, text)
        self.state.pop("alternative", None)
        if normalized in YES:
            return await self.approve()
        self.state.pop("preview", None)
        if normalized in NO:
            return "declined", "Okay, I’ll keep the cart without placing an order."
        if not self.cart["items"]:
            self.state.clear()
        intent, self.mode, *self.tokens = await interpret(text)
        if self.message.order_id:
            self.order = await self.call("track_order", order_id=self.message.order_id)
            if self.cart["items"]:
                return "ask", "Clear your cart before repeating a past order."
            for item in self.order["cart"]["items"]:
                self.cart = await self.call(
                    "add_to_cart", dish_id=item["dish_id"], quantity=item["quantity"]
                )
            self.order = None
            return await self.preview()
        if intent.action in ("track", "cancel"):
            if not self.last:
                return "ask", "Which order do you mean? I don’t see a recent order."
            tool = "track_order" if intent.action == "track" else "cancel_order"
            self.order = await self.call(tool, order_id=self.last.id)
            return "order", "Your order is " + self.order["status"].lower().replace("_", " ") + "."
        if intent.action == "usual":
            if not self.last or self.cart["items"]:
                return (
                    "ask",
                    "What would you like to order? I need an empty cart and a previous order to repeat it.",
                )
            for item in self.last.snapshot["items"]:
                self.cart = await self.call(
                    "add_to_cart", dish_id=item["dish_id"], quantity=item["quantity"]
                )
            return await self.preview()
        if intent.action == "cart":
            return "cart", summary(self.cart) if self.cart["items"] else "Your cart is empty."
        if intent.action == "preview":
            return await self.preview()
        if intent.action in ("edit", "remove"):
            return await self.edit(intent)
        if intent.action == "ask":
            return "ask", "What kind of food would you like?"
        return await self.find(intent, text)


async def respond(app, user_id, token, message, events):
    key = digest(token)
    state, profile, last = await run_in_threadpool(read_state, key, user_id)
    async with connect(app, token) as session:
        genie = Genie(session, state, profile, last, events, message)
        try:
            status, reply = await genie.turn(message.text)
        except ToolFailure as exc:
            state.pop("preview", None)
            status, reply = "refuse", str(exc)
        await run_in_threadpool(save_state, key, state)
        return {
            "type": "done",
            "status": status,
            "reply": reply,
            "cart": genie.cart,
            "order": genie.order,
            "recommendations": genie.recommendations,
            "has_more": genie.has_more,
            "alternative": bool(state.get("alternative")),
            "limit": state.get("max_total", profile["budget"]),
            "mode": genie.mode,
            "input_tokens": genie.tokens[0],
            "output_tokens": genie.tokens[1],
        }


async def stream(app, user_id, token, text):
    events = asyncio.Queue()

    async def process():
        try:
            result = await respond(app, user_id, token, text, events)
        except (ExceptionGroup, SQLAlchemyError, ValueError, KeyError, httpx.HTTPError) as exc:
            logger.error("Chat stream failed: %s", type(exc).__name__)
            result = {
                "type": "error",
                "reply": "I couldn’t finish that request. Check your cart before trying again.",
            }
        events.put_nowait(result)

    task = asyncio.create_task(process())
    try:
        while True:
            event = await events.get()
            if event["type"] == "done":
                for word in re.findall(r"\S+\s*", event["reply"]):
                    yield "data: " + json.dumps({"type": "text", "text": word}) + "\n\n"
                    await asyncio.sleep(0.012)
            yield "data: " + json.dumps(event) + "\n\n"
            if event["type"] in ("done", "error"):
                break
    finally:
        task.cancel()


@router.post("/chat")
async def chat(
    request: Request,
    body: Message,
    user_id: UserID,
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)],
):
    return StreamingResponse(
        stream(request.app, user_id, credentials.credentials, body),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )
