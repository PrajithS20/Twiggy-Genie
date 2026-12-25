"""Interpret food requests. Only the checkout code can authorize an order."""

import os
import re
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from .auth import ALLERGENS

MODEL = "gemini-3.1-flash-lite"
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "do": 2, "teen": 3, "ek": 1}
CUISINES = (
    "south indian",
    "north indian",
    "chinese",
    "street food",
    "seafood",
    "dessert",
    "healthy",
)
ALLERGY_WORDS = {
    "peanut": "peanuts?|groundnuts?|moongfali",
    "tree_nut": "tree nuts?|cashews?|almonds?",
    "soy": "soy|soya",
    "gluten": "gluten|wheat",
    "dairy": "dairy|milk|lactose",
    "egg": "eggs?|anda",
    "shellfish": "shellfish|prawns?|shrimp|crab",
}


class Intent(BaseModel):
    action: Literal[
        "find", "edit", "swap", "remove", "cart", "preview", "track", "cancel", "usual", "ask"
    ] = "find"
    query: str = Field("", max_length=100)
    cuisine: str = Field("", max_length=40)
    quantity: int | None = Field(None, ge=1, le=100)
    max_total: int | None = Field(None, ge=1)
    max_eta: int | None = Field(None, ge=1)
    min_spice: int = Field(0, ge=0, le=5)
    max_spice: int = Field(5, ge=0, le=5)
    veg: bool = False
    jain: bool = False
    allergens: list[str] = Field(default_factory=list)
    light: bool = False


def parse(text: str) -> Intent:
    words = text.lower().strip()
    words = re.sub(r"\b(?:shakahari|veggie)\b", "veg", words)
    words = re.sub(r"\b(?:mirchi kam|kam mirchi)\b", "mild", words)
    words = re.sub(r"\b(?:mujhe|chahiye|chahie|chahiy[e])\b", "want", words)
    words = re.sub(r"\b(?:order kar do|manga do|mangao|bhejo|la do)\b", "order", words)
    words = re.sub(
        r"\b(?:peanuts?|moongfali) (?:mat dalna|mat daalna|nahi chahiye)\b", "no peanuts", words
    )
    words = re.sub(
        r"\b(\d+)\s*(?:rupaye|rupees?|rs)?\s*(?:se kam|ke andar|tak)\b", r"under \1", words
    )
    words = re.sub(r"\b(\d+)\s*(?:minute|min|mint)\s*(?:mein|me)\b", r"\1 minutes", words)
    words = re.sub(r"\b(?:do kar do|do kar dena)\b", "make it two", words)
    words = re.sub(
        r"\b(biryanis|dosas|rolls|curries|thalis)\b",
        lambda m: m[0].rstrip("s").replace("currie", "curry"),
        words,
    )
    words = re.sub(r"\b(biryani|biriyani|briyani)\b", "biryani", words)
    words = re.sub(r"\b(teekha|tikha|masaledar)\b", "spicy", words)
    words = re.sub(r"\b(sasta|sasti)\b", "cheap", words)
    result = Intent()
    if re.search(r"\b(cancel|cancel karo)\b", words):
        result.action = "cancel"
    elif re.search(r"\b(track|status|where is my order|kahan hai)\b", words):
        result.action = "track"
    elif re.search(r"\b(usual|last order|reorder|repeat my order)\b", words):
        result.action = "usual"
    elif re.search(
        r"\b(swap|replace|instead|change to|less spicy|milder|kam spicy|change the)\b", words
    ):
        result.action = "swap"
    elif re.search(r"\b(remove|delete|clear|empty|hatao|hata do)\b", words):
        result.action = "remove"
    elif re.search(r"\b(make it|make that|quantity|increase|decrease|kar do|kar dena)\b", words):
        result.action = "edit"
    elif re.search(r"\b(preview|checkout|check out)\b", words):
        result.action = "preview"
    elif re.search(r"\b(cart|basket)\b", words) and not re.search(r"\b(add|put)\b", words):
        result.action = "cart"
    price = re.search(
        r"(?:under|below|less than|up to|upto|budget(?: of| is)?|within|₹|rs\.?)\s*(?:₹|rs\.?)?\s*(\d+)(?!\d|\s*(?:min|minute))",
        words,
    )
    if not price:
        price = re.search(r"\b(\d+)\s*(?:rupees?|rs|ke andar|mein|me)\b", words)
    if price:
        result.max_total = max(1, int(price[1]))
    mins = re.search(r"(\d+)\s*(?:min|minute)", words)
    if mins:
        result.max_eta = int(mins[1])
    if "less spicy" in words or "mild" in words or "kam spicy" in words or "not spicy" in words:
        result.max_spice = 2
    elif "spicy" in words or "hot" in words:
        result.min_spice = 4
    result.jain = "jain" in words
    result.veg = result.jain or bool(
        re.search(r"\bveg(?:etarian)?\b", words) and not re.search(r"non[- ]?veg", words)
    )
    result.light = bool(re.search(r"\b(light|healthy|cheap|cheapest|affordable)\b", words))
    for label, aliases in ALLERGY_WORDS.items():
        if re.search(
            rf"(?:no |without |avoid |allergic to |allergy to |free of |exclude |not ea[t]+ |bina )(?:{aliases})\b|\b(?:{aliases})[- ]?(?:free|allergy|mat|nahi)\b",
            words,
        ):
            result.allergens.append(label)
    for cuisine in CUISINES:
        if cuisine in words:
            result.cuisine = cuisine
            break
    if "dessert" in words or "sweet" in words or "meetha" in words:
        result.cuisine = "Desserts"
    if "healthy" in words:
        result.cuisine = "Healthy"
    if "biryani" in words and "biryani" == words.strip():
        result.cuisine = "Biryani"
    quantity = re.search(
        r"\b(?:for|make it|make that|quantity(?: to)?|add|order|get me|x)\s+(\d+|one|two|three|four|five|do|teen|ek)\b",
        words,
    )
    if not quantity:
        quantity = re.search(
            r"\b(\d+|one|two|three|four|five|do|teen|ek)\s+(?:paneer|chicken|dosa|idli|biryani|thali|vada|plates?|portions?|servings?|rolls?|orders?)\b",
            words,
        )
    if quantity:
        value = quantity[1]
        result.quantity = int(value) if value.isdigit() else NUMBERS[value]
    if re.search(r"\b(couple|twice|double)\b", words):
        result.quantity = 2
        if "double" in words:
            result.action = "edit"
    if result.action == "swap":
        words = re.split(r"\b(?:for|with|to|instead of)\b", words)[-1]
    restaurant = re.search(r"\bfrom\s+([a-z ]+?\s+\d+)\b", words)
    if restaurant:
        result.query = restaurant[1]
    else:
        dish = re.search(
            r"\b(?:[a-z]+ )?(?:biryani|dosa|upma|thali|paratha|fried rice|pav bhaji|pani puri|chole bhature|gulab jamun|kathi roll|butter chicken|paneer butter masala|prawn curry|vada pav|idli sambar|medu vada|kadai paneer|chilli paneer|chicken bowl|khichdi|noodles|brownie|salad|manchurian|dal makhani|chaat|rice|paneer|idli|chicken|prawn|fish|roll|vada|egg)\b",
            words,
        )
        if dish:
            result.query = re.sub(
                r"^(?:a|an|the|my|two|one|three|do|ek|order|some|spicy|add|want|get|more|veg|jain|me|for|with|remove|of|no|without|like|please|something|have|need|eat|in|to|and|less|fried|free|milk|soy|allergic|avoid|bina) ",
                "",
                dish[0],
            )
    result.query = re.sub(
        r"^(?:vegetarian|nonveg|non-veg|mild|hot|light|tasty|cheap|fresh|crispy|plain|delicious|healthy) ",
        "",
        result.query,
    )
    # Retain explicit unavailable dishes even when a generic filter also matches.
    unavailable = re.search(
        r"\b(pizzas?|burgers?|sushi|ramen|pasta|lasagna|sandwich(?:es)?|tacos?|burritos?|shawarma|momos?|hot dogs?|steak|falafel|waffles?|pancakes?)\b",
        words,
    )
    if unavailable and not re.search(r"\b(?:no|without|avoid|except)\s+" + unavailable[0], words):
        result.query = unavailable[0]
    if result.query in {"egg", "prawn", "fish"} and any(
        x in result.allergens for x in ("egg", "shellfish")
    ):
        result.query = ""
    if (
        result.action == "edit"
        and result.query
        and not re.search(r"make (it|that)|quantity|increase|decrease|double", words)
    ):
        result.action = "find"
    return result


async def interpret(text: str) -> tuple[Intent, str, int, int]:
    local = parse(text)
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return local, "local", 0, 0
    fields = Intent.model_json_schema()["properties"]
    for field in fields.values():
        field.pop("title", None)
        field.pop("default", None)
    payload = {
        "systemInstruction": {
            "parts": [
                {
                    "text": (
                        "Interpret a food order as a single tool call. Extract only explicit constraints. "
                        "Use the dish name or named restaurant as query. Set ask for vague requests. "
                        "Use edit for quantity changes, swap for replacement, and usual for repeat orders. "
                        "Never place orders. Allergens must use these labels: "
                        + ", ".join(sorted(ALLERGENS))
                    )
                }
            ]
        },
        "contents": [{"parts": [{"text": text}]}],
        "tools": [
            {
                "functionDeclarations": [
                    {
                        "name": "interpret_order",
                        "description": "Extract the request",
                        "parametersJsonSchema": {
                            "type": "object",
                            "properties": fields,
                            "required": ["action"],
                        },
                    }
                ]
            }
        ],
        "toolConfig": {"functionCallingConfig": {"mode": "ANY"}},
    }
    try:
        async with httpx.AsyncClient(timeout=12) as http:
            response = await http.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                headers={"x-goog-api-key": key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            parts = data["candidates"][0]["content"]["parts"]
            args = next(part["functionCall"]["args"] for part in parts if "functionCall" in part)
            model = Intent.model_validate(args)
            usage = data.get("usageMetadata", {})
    except (httpx.HTTPError, ValueError, KeyError, IndexError, StopIteration, ValidationError):
        return local, "local_fallback", 0, 0
    # A model can narrow a request, but cannot remove explicit constraints.
    model.allergens = sorted(set(local.allergens) | set(model.allergens))
    model.veg |= local.veg
    model.jain |= local.jain
    model.max_total = local.max_total or model.max_total
    model.max_eta = local.max_eta or model.max_eta
    model.min_spice = max(local.min_spice, model.min_spice)
    model.max_spice = min(local.max_spice, model.max_spice)
    model.quantity = local.quantity or model.quantity
    if local.query and not model.query:
        model.query = local.query
    if local.action != "find":
        model.action = local.action
    return (
        model,
        MODEL,
        usage.get("promptTokenCount", 0),
        usage.get("totalTokenCount", 0) - usage.get("promptTokenCount", 0),
    )
