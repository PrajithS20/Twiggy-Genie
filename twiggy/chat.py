import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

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

from . import memory
from .auth import UserID, bearer, digest
from .commerce import CartRules, MenuItem
from .db import Conversation, Order, Session, User
from .language import Intent, browsing, dish_requests, interpret, normalize_request, parse

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)
YES = {"yes", "yes please", "yes, please", "haan", "ha", "han", "ji haan", "yes confirm"}
NO = {"no", "no thanks", "nahi", "nahin", "stop", "don't order", "do not order"}
GO_AHEAD = re.compile(r"(?:(?:yes|yeah|sure|okay|ok)\s+)?(?:please\s+)?go ahead(?: and)?")
ORDINALS = {"first": 0, "second": 1, "third": 2}
CHECKOUT = re.compile(
    r"(?:(?:yes|yeah|sure|okay|ok|nothing|haan)\s+)*"
    r"(?:i already ordered everything\s+)?(?:(?:just|please)\s+)*"
    r"(?:place (?:(?:the|my|this) )?order|place it|confirm (?:the |my |this )?order|(?<= )order)"
    r"(?:\s+please)?"
)


class Message(BaseModel):
    sort: Literal["match", "cheap", "fast", "rating", "mild"] | None = None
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


def yesterday_order(user_id):
    local = timezone(timedelta(hours=5, minutes=30))
    midnight = datetime.now(local).replace(hour=0, minute=0, second=0, microsecond=0)
    with Session() as db:
        return db.scalar(
            select(Order)
            .where(
                Order.user_id == user_id,
                ~Order.cancelled,
                Order.placed_at >= int((midnight - timedelta(days=1)).timestamp()),
                Order.placed_at < int(midnight.timestamp()),
            )
            .order_by(Order.placed_at.desc(), Order.id.desc())
            .limit(1)
        )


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


def delivery_summary(cart):
    return [
        *(f"{d['restaurant']} · {d['eta_minutes']} min" for d in cart["deliveries"]),
        f"All dishes arrive in about {cart['eta_minutes']} min",
    ]


def summary(cart):
    lines = [f"{item['quantity']} × {item['name']} · ₹{item['subtotal']}" for item in cart["items"]]
    if len(cart["deliveries"]) > 1:
        return "\n".join([*lines, f"Total ₹{cart['total']}", *delivery_summary(cart)])
    return "\n".join(lines + [f"Total ₹{cart['total']} · ETA {cart['eta_minutes']} min"])


class Genie:
    def __init__(self, session, state, profile, last, events, message, user_id):
        self.user_id = user_id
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
        safe_args = {
            k: v
            for k, v in args.items()
            if k not in ("confirmation_id", "order_id", "query", "restaurant", "dish_name")
        }
        self.events.put_nowait({"type": "tool", "name": tool, "args": safe_args})
        start = time.perf_counter()
        result = await self.session.call_tool(tool, args)
        data = result.structuredContent or {}
        outcome = {}
        if "restaurants" in data:
            outcome = {
                "restaurants": len(data["restaurants"]),
                "dishes": sum(len(r["dishes"]) for r in data["restaurants"]),
            }
        elif "items" in data or "cart" in data:
            cart = data.get("cart", data)
            outcome = {
                "total": cart["total"],
                "servings": sum(d["quantity"] for d in cart["items"]),
                "eta_minutes": cart["eta_minutes"],
            }
            if "status" in data:
                outcome["status"] = data["status"]
        self.events.put_nowait(
            {
                "type": "tool_result",
                "name": tool,
                "ok": not result.isError,
                "ms": round((time.perf_counter() - start) * 1000),
                "result": outcome,
            }
        )
        if result.isError:
            raise ToolFailure(result.content[0].text.split("Error executing tool ")[-1])
        return result.structuredContent

    async def preview(self):
        if not self.cart["items"]:
            return "empty", "Your cart is empty. What would you like to eat?"
        preview = await self.call("preview_order")
        self.cart = preview["cart"]
        self.state["preview"] = preview["confirmation_id"]
        self.state["large"] = preview["requires_second_confirmation"]
        self.state["second"] = False
        return "preview", "Here’s your cart\n" + summary(
            self.cart
        ) + "\nReply yes to place this order."

    async def restore_cart(self, lines, rules):
        self.cart = await self.call(
            "add_bundle_to_cart",
            items=[{"dish_id": d["dish_id"], "quantity": d["quantity"]} for d in lines],
            rules=rules.model_dump(),
            expected_version=self.cart["version"],
        )
        return await self.preview()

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
        placed = self.order["cart"]
        reply = f"Order placed for ₹{placed['total']}. I’ll track it here."
        if len(placed["deliveries"]) > 1:
            reply = "\n".join([reply, *delivery_summary(placed)])
        return "placed", reply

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
            if intent.action == "edit" and intent.quantity:
                self.state["quantity_edit"] = intent.model_dump()
            return "ask", "Which item in your cart should I change?"
        if intent.action == "edit" and not intent.quantity:
            return "ask", "How many servings would you like?"
        quantity = intent.quantity if intent.action == "edit" else 0
        limit = min(self.cart["budget"], intent.max_total or self.cart["budget"])
        item = selected[0]
        total = self.cart["total"] - item["subtotal"] + quantity * item["price"]
        if total > limit:
            return (
                "refuse",
                f"That would cost ₹{total}, above your ₹{limit} limit. How many servings would you like?",
            )
        self.cart = await self.call(
            "update_cart",
            dish_id=item["dish_id"],
            quantity=quantity,
            rules=self.rules(intent).model_dump(),
        )
        self.state.pop("choices", None)
        self.state.pop("recommendations", None)
        return await self.preview()

    def rules(self, intent, change_spice=False):
        current = CartRules.model_validate(self.cart["rules"])
        if change_spice:
            current.min_spice, current.max_spice = 0, 5
        return current.tighten(CartRules.model_validate(intent.model_dump()))

    async def multiple(self, text, requests, inherited_rules=None):
        if len(requests) > 6:
            return "ask", "Could you give me up to six dishes per request?"
        rules = self.rules(parse(text))
        if inherited_rules:
            rules = rules.tighten(CartRules.model_validate(inherited_rules))
        for intent, _ in requests:
            rules = rules.tighten(CartRules.model_validate(intent.model_dump()))
        budget = min(self.cart["budget"], rules.max_total or self.cart["budget"])
        remaining = budget - self.cart["total"]
        pending = []
        available = []
        notes = []
        unavailable = False
        for intent, browse in requests:
            quantity = intent.quantity or 1
            # Availability questions use the full limit. Additions must fit the existing cart.
            maximum = max(1, (budget if browse else remaining) // quantity)
            search = await self.call(
                "search_restaurants",
                dish_name=intent.query,
                restaurant=intent.restaurant,
                cuisine=intent.cuisine if not intent.query else "",
                max_price=maximum,
                max_eta_minutes=rules.max_eta,
                min_spice=rules.min_spice,
                max_spice=rules.max_spice,
                veg=rules.veg,
                jain=rules.jain,
                exclude_allergens=rules.allergens,
                limit=50,
            )
            options = {}
            for restaurant in search["restaurants"]:
                dishes = [
                    d for d in restaurant["dishes"] if rules.allows(MenuItem.model_validate(d))
                ]
                if dishes:
                    options[restaurant["restaurant_id"]] = min(dishes, key=lambda d: d["price"])
            if not options:
                notes.append(
                    f"I couldn’t find {intent.query or 'a dessert'} in {self.profile['city']} within your limits."
                )
                unavailable |= not browse
            elif browse:
                best = min(options.values(), key=lambda dish: dish["price"])
                notes.append(f"{best['name']} is available for ₹{best['price']}.")
            else:
                pending.append((quantity, options))
                available.append(intent)
        if unavailable or not pending:
            if available:
                self.state["available_dishes"] = {
                    "dishes": [intent.model_dump() for intent in available],
                    "rules": rules.model_dump(),
                }
                notes.append(
                    f"I did find {', '.join(intent.query or 'dessert' for intent in available)}. "
                    "Would you like me to review what’s available?"
                )
            return ("refuse" if unavailable else "availability"), " ".join(notes)
        restaurants = set.intersection(*(set(options) for _, options in pending))
        totals = {
            restaurant: sum(
                quantity * options[restaurant]["price"] for quantity, options in pending
            )
            for restaurant in restaurants
        }
        eligible = [restaurant for restaurant, total in totals.items() if total <= remaining]
        # Prefer one delivery when possible. Otherwise the cheapest eligible dish
        # for each request gives the lowest combined price across restaurants.
        restaurant = min(eligible, key=lambda key: (totals[key], key)) if eligible else None
        chosen = [
            options[restaurant]
            if restaurant
            else min(options.values(), key=lambda d: (d["price"], d["eta_minutes"], d["dish_id"]))
            for _, options in pending
        ]
        if (
            sum(quantity * dish["price"] for (quantity, _), dish in zip(pending, chosen))
            > remaining
        ):
            reason = "I found the dishes, but they don’t fit together within your remaining budget."
            return "refuse", " ".join([*notes, reason, "Which dish would you like to start with?"])
        items = [
            {"dish_id": dish["dish_id"], "quantity": quantity}
            for (quantity, _), dish in zip(pending, chosen)
        ]
        if len(items) == 1:
            self.cart = await self.call("add_to_cart", **items[0], rules=rules.model_dump())
        else:
            self.cart = await self.call(
                "add_bundle_to_cart",
                items=items,
                rules=rules.model_dump(),
                expected_version=self.cart["version"],
            )
        status, reply = await self.preview()
        return status, "\n".join([*notes, reply])

    async def find(self, intent, text, *, cheaper=False, similar_to=None, alternative=False):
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
                intent.restaurant,
                intent.exclude_foods,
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
        change_spice = bool(old and (intent.max_spice < 5 or intent.min_spice > 0))
        rules = self.rules(intent, change_spice)
        limit = min(self.cart["budget"], rules.max_total or self.cart["budget"])
        remaining = limit - self.cart["total"] + (old["subtotal"] if old else 0)
        if cheaper and old:
            remaining = min(remaining, old["subtotal"] - 1)
        if remaining < quantity:
            return "refuse", f"Your ₹{limit} limit leaves too little for that order."
        excluded = rules.allergens
        veg, jain, eta = rules.veg, rules.jain, rules.max_eta
        if any(not rules.allows(MenuItem.model_validate(d)) for d in items if d != old):
            return (
                "refuse",
                "Your current cart conflicts with that request. Please remove the conflicting item first.",
            )
        search = await self.call(
            "search_restaurants",
            dish_name=intent.query,
            restaurant=intent.restaurant,
            cuisine=intent.cuisine,
            min_spice=rules.min_spice,
            max_spice=rules.max_spice,
            change_spice=change_spice,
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
                not old
                or self.message.dish_id
                or self.state.get("browsing")
                or old["dish_id"] != d["dish_id"]
            )
            and d["dish_id"] != similar_to
            and not any(food in d["name"].casefold() for food in rules.exclude_foods)
            and (not cheaper or d["price"] * quantity < old["subtotal"])
        ]
        if not candidates:
            label = intent.query or intent.cuisine or intent.restaurant or "a matching dish"
            if re.search(r"\d", label):
                label = label.title()
            scope = f"in {self.profile['city']}"
            if self.message.dish_id:
                return "refuse", "That option is no longer available. Please search again."
            if alternative:
                return (
                    "refuse",
                    f"No dishes fit your ₹{limit} limit and preferences. Would you like to change the budget or delivery time?",
                )
            self.state["alternative"] = intent.model_dump()
            if intent.restaurant and intent.query:
                scope = f"at {intent.restaurant.title()} in {self.profile['city']}"
            if intent.query or intent.cuisine or intent.restaurant:
                protein = re.search(r"\b(chicken|mutton|paneer|fish|prawn|egg)\b", intent.query)
                related = protein[0] if protein and protein[0] != intent.query else ""
                substitute = intent.model_copy(
                    update={"query": related, "cuisine": "", "restaurant": "", "light": True}
                )
                if intent.cuisine.casefold() == "desserts":
                    substitute.cuisine = intent.cuisine
                    substitute.query = ""
                self.state["browsing"] = True
                self.message.more = True
                self.state["offset"] = -3
                await self.find(substitute, text, alternative=True)
                if self.recommendations:
                    self.state["alternative"] = substitute.model_dump()
                    category = f"other {related} dishes" if related else "alternatives"
                    if intent.restaurant:
                        category = "options from other restaurants"
                    if quantity > 1:
                        return (
                            "refuse",
                            (
                                f"I couldn’t find {label} {scope} for {quantity} servings within ₹{limit}. "
                                f"Here are {category} that fit your preferences. Choose one to review it."
                            ),
                        )
                    return (
                        "refuse",
                        f"I couldn’t find {label} {scope} within your limits. Here are {category} that fit your preferences. Choose one to review it.",
                    )
                self.state.pop("alternative", None)
                self.state.pop("choices", None)
                self.state.pop("recommendations", None)
                self.state.pop("search", None)
                if intent.cuisine.casefold() == "desserts":
                    allergens = sorted(set(excluded) | set(self.profile["allergens"]))
                    restriction = (
                        " without " + ", ".join(a.replace("_", " ") for a in allergens)
                        if allergens
                        else ""
                    )
                    return (
                        "refuse",
                        (
                            f"I couldn’t find a dessert {scope} under ₹{limit}{restriction}. "
                            "Would you like to try a different category?"
                        ),
                    )
                if quantity > 1:
                    return (
                        "refuse",
                        (
                            f"I couldn’t find {label} {scope} for {quantity} servings within ₹{limit}. "
                            "Would you like to try another dish?"
                        ),
                    )
                return (
                    "refuse",
                    f"I couldn’t find {label} {scope} within your limits. Would you like to try another dish?",
                )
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
        sort = self.message.sort or (
            self.state.get("sort", "match")
            if self.message.more or self.message.dish_id
            else "match"
        )
        criteria = {
            "cheap": lambda p: p[1]["price"],
            "fast": lambda p: p[1]["eta_minutes"],
            "rating": lambda p: -p[1]["rating"],
            "mild": lambda p: p[1]["spice_level"],
        }
        if sort != "match":
            ranked.sort(key=criteria[sort])
        distinct = {}
        for restaurant, dish in ranked:
            distinct.setdefault(dish["name"].split(" (")[0], (restaurant, dish))
        options = list(distinct.values())
        labels = {}
        if sort == "match" and options:
            featured = []
            for label, key in (
                ("Best match", None),
                ("Fastest", criteria["fast"]),
                ("Best value", criteria["cheap"]),
            ):
                pair = min(ranked, key=key) if key else options[0]
                labels.setdefault(pair[1]["dish_id"], []).append(label)
                if pair not in featured:
                    featured.append(pair)
            names = {pair[1]["name"].split(" (")[0] for pair in featured}
            options = featured + [
                pair for pair in options if pair[1]["name"].split(" (")[0] not in names
            ]
        offset = self.state.get("offset", 0) if self.message.dish_id else 0
        if self.message.more and not self.message.sort:
            offset = self.state.get("offset", 0) + 3
        if offset >= len(options):
            offset = 0
        page = options[offset : offset + 3]
        self.has_more = len(options) > 3
        self.state.update(
            offset=offset,
            sort=sort,
            search=intent.model_dump(),
            choices=[d["dish_id"] for _, d in page],
            cheaper=cheaper,
            similar_to=similar_to,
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
                {
                    **dish,
                    "restaurant": restaurant["name"],
                    "checks": checks,
                    "labels": labels.get(dish["dish_id"], []),
                }
            )
        self.state["recommendations"] = self.recommendations
        if self.message.more or self.message.sort:
            if self.state.get("browsing"):
                label = intent.query or intent.cuisine or intent.restaurant or "food"
                if old:
                    return (
                        "options",
                        f"Here are matching {label} options. Choose one to replace {old['name']} in your cart.",
                    )
                return (
                    "options",
                    f"Here are matching {label} options. Choose one to add it to your cart.",
                )
            return "options", "Here are more matching dishes. Choose one to update your cart."
        choice = self.message.dish_id
        if choice and not any(d["dish_id"] == choice for _, d in options):
            return "refuse", "That option is no longer available. Please choose a current dish."
        restaurant, dish = next(((r, d) for r, d in options if d["dish_id"] == choice), page[0])
        if old:
            self.cart = await self.call(
                "update_cart",
                dish_id=dish["dish_id"],
                quantity=quantity,
                replace_id=old["dish_id"],
                change_spice=change_spice,
                rules=rules.model_dump(),
            )
        else:
            self.cart = await self.call(
                "add_to_cart", dish_id=dish["dish_id"], quantity=quantity, rules=rules.model_dump()
            )
        status, message = await self.preview()
        if status == "preview":
            count = len(page)
            message = f"I found {count} matching {'dishes' if count != 1 else 'dish'}.\n{message}"
        return status, message

    def explain(self, cheapest):
        options = self.state.get("recommendations", [])
        if cheapest and options:
            dish = min(options, key=lambda d: d["price"])
            return (
                "info",
                f"{dish['name']} from {dish['restaurant']} is cheapest at ₹{dish['price']} per serving.",
            )
        selected = {item["dish_id"] for item in self.cart["items"]}
        dish = next((d for d in options if d["dish_id"] in selected), None)
        if not dish:
            return "ask", "Which recommendation would you like to review?"
        checks = ", ".join(dish["checks"])
        return (
            "info",
            f"{dish['name']} has a {dish['rating']} rating and a {dish['eta_minutes']} min ETA. {checks}.",
        )

    async def turn(self, text):
        text = normalize_request(text)
        normalized = text.lower().strip(" .!?")
        clean = " ".join(re.sub(r"[,!.?]+", " ", normalized).split())
        explicit_checkout = CHECKOUT.fullmatch(clean) or CHECKOUT.fullmatch(
            re.sub(r"(?:go ahead) and ", "", clean, count=1)
        )
        agreed = normalized in YES or bool(GO_AHEAD.fullmatch(clean))
        agreed |= bool(re.fullmatch(r"(?:ji )?(?:haan|han|ha)(?: ji| please| place order)?", clean))
        approved = agreed or explicit_checkout
        self.cart = await self.call("view_cart")
        if self.state.get("version") != self.cart["version"]:
            if (
                approved
                and self.state.get("preview")
                and self.cart["group_version"] > self.state.get("version", 0)
            ):
                self.state.clear()
                return (
                    "ask",
                    "A guest changed your cart. Please review the updated order before confirming.",
                )
            self.state.clear()
        if (
            normalized in NO
            or clean
            in {"nahi ji", "ji nahi", "nahi please", "nahi order", "order nahi", "nahi place order"}
            or re.fullmatch(
                r"(?:(?:no|nahi|nahin)\s+)?(?:don't|don’t|do not)\s+(?:place(?: (?:the|my|this) order| it)?|order)",
                clean,
            )
        ):
            for key in ("preview", "available_dishes", "alternative", "quantity_edit"):
                self.state.pop(key, None)
            return "declined", "Okay, I’ll keep the cart without placing an order."
        ordinal = re.fullmatch(r"(?:the )?(first|second|third)(?: option| one)?", normalized)
        if ordinal and not self.message.dish_id:
            choices = self.state.get("choices", [])
            index = ORDINALS[ordinal[1]]
            if index >= len(choices):
                return "ask", "That option isn’t in the current list. Which dish would you like?"
            self.message.dish_id = choices[index]
        if self.message.more or self.message.dish_id or self.message.sort:
            if not self.state.get("search") or (
                self.message.dish_id and self.message.dish_id not in self.state.get("choices", [])
            ):
                return "ask", "Please search again to see current options."
            intent = Intent.model_validate(self.state["search"])
            if self.cart["items"] and not self.state.get("browsing"):
                intent.action = "swap"
                if len(self.cart["items"]) == 1:
                    intent.quantity = self.cart["items"][0]["quantity"]
            if self.message.dish_id:
                self.state.pop("preview", None)
                self.state.pop("alternative", None)
            if self.message.sort:
                self.message.more = True
                self.state.pop("alternative", None)
            return await self.find(
                intent,
                text,
                cheaper=self.state.get("cheaper", False),
                similar_to=self.state.get("similar_to"),
            )
        if approved and self.state.get("preview"):
            return await self.approve()
        if explicit_checkout:
            return await self.preview()
        available = self.state.pop("available_dishes", None)
        if agreed and available:
            return await self.multiple(
                "",
                [(Intent.model_validate(dish), False) for dish in available["dishes"]],
                inherited_rules=available["rules"],
            )
        if self.state.get("alternative") and normalized in YES | {
            "show alternatives",
            "alternatives",
        }:
            intent = Intent.model_validate(self.state.pop("alternative"))
            intent.light = True
            self.message.more = True
            self.state["offset"] = -3
            return await self.find(intent, text)
        self.state.pop("alternative", None)
        if agreed:
            return await self.approve()
        if re.search(
            r"\b(?:which|what|is)\b.*\b(?:cheapest|least expensive|lowest price)\b", normalized
        ):
            return self.explain(True)
        if re.search(
            r"\bwhy\b.*\b(?:recommend|suggest|choose|pick|selected|this|that)\b", normalized
        ):
            return self.explain(False)
        self.state.pop("preview", None)
        pending_edit = self.state.pop("quantity_edit", None)
        if pending_edit:
            target = parse(text)
            if (
                target.query
                and any(target.query in item["name"].casefold() for item in self.cart["items"])
                and target.action == "find"
                and re.fullmatch(rf"(?:the )?{re.escape(target.query)}(?: please)?", normalized)
            ):
                edit = Intent.model_validate(pending_edit)
                edit.query = target.query
                return await self.edit(edit)
        if not self.cart["items"]:
            self.state.clear()
        if re.search(r"\b(?:with|and) (?:a |some )?side\s*di?s?h\b", normalized):
            return "ask", "What side dish would you like with that?"
        if re.search(r"\bdry\b.*\b(?:fry|fried)\b", normalized):
            intent = parse(text)
            intent.query = "fried"
            self.state["browsing"] = True
            self.message.more = True
            self.state["offset"] = -3
            if len(self.cart["items"]) == 1:
                intent.action = "swap"
            status, reply = await self.find(intent, text)
            return status, "The menu doesn’t label dishes as dry. " + reply
        requests = dish_requests(text)
        if requests and not self.message.order_id:
            return await self.multiple(text, requests)
        if re.search(r"\bsimilar\b.*\byesterday\b", normalized):
            if not self.profile.get("memory", True):
                return "ask", "Order memory is off. What dish would you like?"
            previous = await run_in_threadpool(yesterday_order, self.user_id)
            if not previous:
                return (
                    "ask",
                    "I found no order from yesterday. What dish should I use as a starting point?",
                )
            if len(previous.snapshot["items"]) != 1:
                return (
                    "ask",
                    "Which dish from yesterday’s order would you like something similar to?",
                )
            dish = previous.snapshot["items"][0]
            name = dish["name"].split(" (")[0]
            intent = parse(text)
            intent.query = name
            intent.action = "swap" if self.cart["items"] else "find"
            self.message.more = True
            self.state["offset"] = -3
            return await self.find(intent, text, similar_to=dish["dish_id"])
        if (
            re.search(r"\b(?:cheaper|less expensive|lower the cost)\b", normalized)
            and self.cart["items"]
        ):
            intent = parse(text)
            if len(self.cart["items"]) > 1 and not intent.query:
                return "ask", "Which dish should I replace with a cheaper option?"
            intent.action = "swap"
            intent.light = True
            if not intent.query and not intent.cuisine:
                previous = self.state.get("search", {})
                intent.min_spice = previous.get("min_spice", 0)
                intent.max_spice = previous.get("max_spice", 5)
            return await self.find(intent, text, cheaper=True)
        intent, self.mode, *self.tokens = await interpret(text)
        if (
            browsing(text)
            and not self.message.order_id
            and intent.action in ("find", "ask", "cart")
        ):
            intent.action = "find"
            if not (
                intent.query
                or intent.cuisine
                or intent.restaurant
                or intent.veg
                or intent.jain
                or intent.max_total
                or intent.max_eta
                or intent.min_spice
                or intent.max_spice < 5
                or intent.exclude_foods
                or intent.allergens
            ):
                return "ask", "Which dish or cuisine would you like to check?"
            self.state["browsing"] = True
            self.message.more = True
            self.state["offset"] = -3
            return await self.find(intent, text)
        self.state.pop("browsing", None)
        if self.message.order_id:
            self.order = await self.call("track_order", order_id=self.message.order_id)
            if self.cart["items"]:
                return "ask", "Clear your cart before repeating a past order."
            lines = self.order["cart"]["items"]
            self.order = None
            return await self.restore_cart(lines, self.rules(intent))
        if intent.action in ("track", "cancel"):
            if not self.last:
                return "ask", "Which order do you mean? I don’t see a recent order."
            tool = "track_order" if intent.action == "track" else "cancel_order"
            self.order = await self.call(tool, order_id=self.last.id)
            return "order", "Your order is " + self.order["status"].lower().replace("_", " ") + "."
        if intent.action == "usual":
            if not self.profile.get("memory", True):
                return "ask", "Order memory is off. What would you like to order?"
            match = re.search(r"\bfrom\s+(.+)", normalized)
            restaurant = match[1] if match else ""
            usual = await run_in_threadpool(memory.usual, self.user_id, restaurant)
            if restaurant and not usual:
                return (
                    "ask",
                    "I couldn’t match a single restaurant in your order history. Which restaurant did you mean?",
                )
            if not usual or self.cart["items"]:
                return (
                    "ask",
                    "What would you like to order? I need an empty cart and a previous order to repeat it.",
                )
            requested = self.rules(intent)
            if sum(item["subtotal"] for item in usual) > min(
                self.cart["budget"], requested.max_total or self.cart["budget"]
            ) or any(not requested.allows(MenuItem.model_validate(item)) for item in usual):
                return (
                    "refuse",
                    "Your usual conflicts with your current limits. Would you like to try a different dish?",
                )
            return await self.restore_cart(usual, requested)
        if intent.action == "cart":
            return "cart", summary(self.cart) if self.cart["items"] else "Your cart is empty."
        if intent.action == "preview":
            return await self.preview()
        if intent.action in ("edit", "remove"):
            if (
                intent.action == "remove"
                and not intent.query
                and not re.search(r"\b(?:clear|empty|everything|all|hatao|hata do)\b", normalized)
                and not (len(self.cart["items"]) == 2 and re.search(r"\bboth\b", normalized))
            ):
                return "ask", "Which item should I remove?"
            return await self.edit(intent)
        if intent.action == "ask":
            return "ask", "What kind of food would you like?"
        if (
            intent.action == "find"
            and intent.query
            and not intent.restaurant
            and re.search(r"\b(?:another|one more|more)\b", normalized)
        ):
            matching = [
                item for item in self.cart["items"] if intent.query in item["name"].casefold()
            ]
            if len(matching) == 1:
                line = matching[0]
                self.cart = await self.call(
                    "add_to_cart",
                    dish_id=line["dish_id"],
                    quantity=intent.quantity or 1,
                    rules=self.rules(intent).model_dump(),
                )
                return await self.preview()
        if (
            self.cart["items"]
            and intent.action == "find"
            and not re.search(
                r"\b(?:add|also|another|plus|more|along with|as well|extra|too)\b", normalized
            )
        ):
            if not (
                intent.query
                or intent.cuisine
                or intent.restaurant
                or intent.veg
                or intent.jain
                or intent.max_total
                or intent.max_eta
                or intent.min_spice
                or intent.max_spice < 5
                or intent.light
                or intent.exclude_foods
            ):
                return "ask", "What would you like to change in your cart?"
            if len(self.cart["items"]) > 1:
                return "ask", "Would you like to add this or replace a dish in your cart?"
            intent.action = "swap"
        return await self.find(intent, text)


async def respond(app, user_id, token, message, events):
    key = digest(token)
    state, profile, last = await run_in_threadpool(read_state, key, user_id)
    async with connect(app, token) as session:
        genie = Genie(session, state, profile, last, events, message, user_id)
        try:
            status, reply = await genie.turn(message.text)
        except ToolFailure as exc:
            state.pop("preview", None)
            status, reply = "refuse", str(exc)
        state["version"] = genie.cart["version"]
        await run_in_threadpool(save_state, key, state)
        return {
            "type": "done",
            "status": status,
            "reply": reply,
            "cart": genie.cart,
            "order": genie.order,
            "recommendations": genie.recommendations,
            "has_more": genie.has_more,
            "confirmation_pending": bool(state.get("preview")),
            "alternative": bool(state.get("alternative")),
            "limit": genie.cart["budget"],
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
