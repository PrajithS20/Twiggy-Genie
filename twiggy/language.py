"""Interpret food requests. Only the checkout code can authorize an order."""

import asyncio
import json
import logging
import os
import re
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from .auth import ALLERGENS
from .db import DATA

MODEL = "gemini-3.1-flash-lite"
logger = logging.getLogger(__name__)
MENU_NAMES = {
    dish["name"].casefold()
    for dish in json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
}
MENU_NAMES.update(name.split(" (")[0] for name in tuple(MENU_NAMES))
MENU_NAMES.update(
    ("chicken biryani", "chicken roll", "chicken bowl", "fried rice", "hakka noodles")
)
DISH_NAMES = re.compile(
    r"\b(?:"
    + "|".join(re.escape(n) for n in sorted(MENU_NAMES, key=len, reverse=True))
    + r")(?!\w)"
)
FOODS = re.compile(
    r"\b(?:biryani|dosa|upma|thali|paratha|paneer|idli|chicken|prawn|fish|roll|vada|egg|"
    r"mutton|rice|noodles|brownie|salad|manchurian|khichdi|chaat|crab|custard|"
    r"pizza|burger|sushi|ramen|pasta|lasagna|sandwich|tacos?|burritos?|shawarma|momos?|"
    r"hot dogs?|steak|falafel|waffles?|pancakes?)\b"
)


def dish_query(words):
    """Keep the complete dish name, including a number used as part of a name."""
    if re.search(r"\b(?:chicken tandoori|tandoori chicken)\b", words):
        return "tandoori chicken"
    if re.search(r"\b(?:fry|fried) items\b|\bfried food\b", words):
        return "fried"
    if re.search(r"\bdry (?:items|food|dishes)\b", words):
        return "dry"
    specific = re.search(
        r"\b(?:chicken|paneer|gobi|mutton|fish|egg|prawn|veg)[ -](?:\d{1,3}|curry|fry|burger|tikka|"
        r"sandwich|pizza|kebab|kabab|noodles|fried rice|masala|gravy|soup|wrap|momos?)\b",
        words,
    )
    if specific:
        return specific[0].replace("-", " ")
    exact = DISH_NAMES.search(words)
    if exact:
        return exact[0]
    match = FOODS.search(words)
    return match[0] if match else ""


def normalize_request(text: str) -> str:
    """Normalize spoken Hindi before intent parsing and explicit confirmation checks."""
    text = text.translate(str.maketrans("०१२३४५६७८९।", "0123456789."))
    words = {
        "हाँ": "haan",
        "हां": "haan",
        "जी": "ji",
        "नहीं": "nahi",
        "नही": "nahi",
        "ऑर्डर": "order",
        "आर्डर": "order",
        "कर दो": "kar do",
        "कर दीजिए": "kar do",
        "कर दें": "kar do",
        "करें": "kar do",
        "करिए": "kar do",
        "कर देना": "kar do",
        "कर दीजिये": "kar do",
        "दो कर दो": "make it two",
        "दो कर दीजिए": "make it two",
        "दो कर दें": "make it two",
        "मत करो": "do not",
        "मत करना": "do not",
        "मुझे": "want",
        "चाहिए": "want",
        "चाहिये": "want",
        "और": "and",
        "एक": "one",
        "दो": "two",
        "तीन": "three",
        "चार": "four",
        "पाँच": "five",
        "डोसा": "dosa",
        "दोसा": "dosa",
        "मसाला": "masala",
        "इडली": "idli",
        "सांभर": "sambar",
        "साम्भर": "sambar",
        "बिरयानी": "biryani",
        "बिरियानी": "biryani",
        "चिकन": "chicken",
        "मटन": "mutton",
        "पनीर": "paneer",
        "गुलाब जामुन": "gulab jamun",
        "रसमलाई": "rasmalai",
        "मिठाई": "dessert",
        "मीठा": "sweet",
        "थाली": "thali",
        "पराठा": "paratha",
        "वड़ा": "vada",
        "चावल": "rice",
        "अंडा": "egg",
        "अंडे": "egg",
        "मछली": "fish",
        "शाकाहारी": "veg",
        "वेज": "veg",
        "जैन": "jain",
        "तीखा": "spicy",
        "कम मिर्च": "mild",
        "मूंगफली": "peanuts",
        "मूँगफली": "peanuts",
        "दूध": "milk",
        "बिना": "without",
        "के बिना": "without",
        "मत डालना": "no",
        "एलर्जी": "allergy",
        "से एलर्जी है": "allergy",
        "रुपये": "rupees",
        "रुपए": "rupees",
        "से कम": "under",
        "के अंदर": "under",
        "मिनट": "minutes",
        "में": "in",
        "दिखाओ": "show",
        "दिखाइए": "show",
        "पहला": "first",
        "पहली": "first",
        "दूसरा": "second",
        "दूसरी": "second",
        "तीसरा": "third",
        "कार्ट": "cart",
        "कार्ट दिखाओ": "show cart",
        "कार्ट दिखाइए": "show cart",
        "हटाओ": "remove",
        "हटा दो": "remove",
        "दोनों": "both",
        "बदल दो": "swap",
        "रद्द": "cancel",
        "कहाँ है": "where is my order",
        "जोड़ दो": "add",
        "जोड़ें": "add",
        "करो": "kar do",
        "करना": "kar do",
    }
    text = re.sub(r"(?:ऑर्डर|आर्डर)\s+मत\s+(?:करो|करना|करिए|करें)", "do not order", text)
    if re.search(r"[\u0900-\u097f]", text):
        phrases = "|".join(sorted(words, key=len, reverse=True))
        text = re.sub(
            rf"(?<![\w\u0900-\u097f])(?:{phrases})(?![\w\u0900-\u097f])",
            lambda m: words[m[0]],
            text,
        )
    text = re.sub(r"\baur\b", "and", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:pehla|pehli|pahla)\b", "first", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:dusra|doosra|dusri)\b", "second", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:teesra|tisra)\b", "third", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:order kar (?:do|dijiye|dena)|order karo)\b", "place order", text, flags=re.IGNORECASE
    )
    text = re.sub(
        r"\b(?:mat order karo|order mat karo|order mat karna)\b",
        "do not order",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\b(?:do|two) kar do\b", "make it two", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(peanuts?|moongfali|milk|egg) (?:nahi|nahin)(?: chahiye| want)?\b",
        r"no \1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(?:order do not|order mat kar do)\b", "do not order", text, flags=re.IGNORECASE
    )
    text = re.sub(
        r"\b(dosa|idli|biryani|paneer|chicken|gulab jamun) (?:nahi|nahin)(?: want| chahiye)?\b",
        r"no \1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\b(\d+) minutes in\b", r"in \1 minutes", text)
    text = re.sub(r"\b(peanuts?|milk|egg) (?:without|no|allergy)\b", r"no \1", text)
    text = re.sub(r"\b(?:order|place order) cancel\b", "cancel order", text)
    text = re.sub(r"\b(?:order|my order) where is my order\b", "where is my order", text)
    text = re.sub(r"\b(?:dikhao|dikhaiye)\b", "show", text, flags=re.IGNORECASE)
    text = re.sub(r"^(.+)\s+show$", r"show \1", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(\d+)\s*(?:rupees?|rupaye|rs)?\s*(?:under|se kam|ke andar)\b",
        r"under \1",
        text,
        flags=re.IGNORECASE,
    )
    return text.strip()


def dish_requests(text):
    """Recognize coordinated dish requests while leaving single-dish modifiers intact."""
    if re.search(r"\b(?:swap|replace|remove|make it|make that)\b", text, re.IGNORECASE):
        return []
    clauses = re.split(r"\s+(?:and|plus|along with|as well as)\s+|,\s+", text, flags=re.IGNORECASE)
    if len(clauses) < 2:
        return []
    parts = []
    excluded_dish = False
    for clause in clauses:
        clause = re.sub(r"^\s*no[,]?\s+(?=i\s)", "", clause, flags=re.IGNORECASE)
        negative = re.match(
            r"\s*(?:no|without|except|avoid|skip|do not add|don['’]t add)\s+(.+)",
            clause,
            re.IGNORECASE,
        )
        if negative:
            excluded_dish |= bool(dish_query(negative[1].lower()))
            continue
        request = parse(clause)
        if request.query or request.cuisine == "Desserts":
            parts.append(
                (
                    request,
                    bool(
                        re.search(
                            r"\b(?:is there|are there|do you have|available|show me)\b",
                            clause,
                            re.IGNORECASE,
                        )
                    ),
                )
            )
    if len(parts) < 2 and not excluded_dish:
        return []
    browse = browsing(clauses[0]) and not re.search(
        r"\b(?:order|want|get me|add)\b", text, re.IGNORECASE
    )
    return [(request, browse or availability) for request, availability in parts]


def browsing(text):
    words = text.casefold().strip(" .!?")
    if re.search(
        r"\b(?:add|order|buy|place|put|get me|bring|replace|swap|remove|cancel|track|make it|instead|changed my mind)\b",
        words,
    ):
        return False
    return bool(
        re.search(
            r"\b(?:is there|are there|do you have|have you got|can i see|show me|what .*available|available|availability|in stock|on the menu|kya hai|milta hai)\b",
            words,
        )
        or re.match(r"^(?:any|which|what|show|list|find|browse|look for|search for)\b", words)
        or text.strip().endswith("?")
        or words in ("biryani", "chicken", "mutton", "paneer", "dosa", "dessert", "desserts")
    )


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
    restaurant: str = Field("", max_length=100)
    exclude_foods: list[str] = Field(default_factory=list)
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
        r"\b(biryanis|dosas|rolls|curries|thalis|jamuns)\b",
        lambda m: m[0].rstrip("s").replace("currie", "curry"),
        words,
    )
    words = re.sub(r"\b(biryani|biriyani|briyani)\b", "biryani", words)
    words = re.sub(r"\bchicken\s+sixty[ -]five\b", "chicken 65", words)
    words = re.sub(r"\b(pizza|burger|sandwich)(?:s|es)\b", r"\1", words)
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
        r"\b(swap|replace|instead|change to|less spicy|milder|kam spicy|change the|changed my mind)\b",
        words,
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
    split = re.search(
        r"\b(\d+|one|two|three|four|five) for (?:me|myself) and (\d+|one|two|three|four|five) for\b",
        words,
    )
    if split:
        result.quantity = sum(int(n) if n.isdigit() else NUMBERS[n] for n in split.groups())
        result.action = "edit"
    if re.search(r"\b(couple|twice|double)\b", words):
        result.quantity = 2
        if "double" in words:
            result.action = "edit"
    if result.action == "remove":
        words = re.split(r"\b(?:remove|delete)\b", words)[-1].strip()
    if result.action == "swap":
        words = re.split(r"\b(?:for|with|to|instead of)\b", words)[-1]
    restaurant = re.search(r"\b(?:from|at)\s+([a-z ]+?\s+\d+)\b", words)
    if restaurant:
        result.restaurant = restaurant[1]
        words = words[: restaurant.start()] + words[restaurant.end() :]
    exclusions = (
        r"\b(?:no|without|avoid|except|allergic to)\s+(chicken|egg|fish|prawns?|paneer|mutton)\b"
    )
    result.exclude_foods = [name.removesuffix("s") for name in re.findall(exclusions, words)]
    result.query = dish_query(re.sub(exclusions, "", words))
    if result.query and result.quantity is None:
        count = re.search(rf"\b(\d+|{'|'.join(NUMBERS)})\s+(?:{re.escape(result.query)})\b", words)
        if count:
            value = count[1]
            result.quantity = min(100, int(value)) if value.isdigit() else NUMBERS[value]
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
    fields.pop("restaurant")
    fields.pop("exclude_foods")
    for field in fields.values():
        field.pop("title", None)
        field.pop("default", None)
    payload = {
        "systemInstruction": {
            "parts": [
                {
                    "text": (
                        "Interpret a food order as a single tool call. Extract only explicit constraints. "
                        "Use query only for a specific dish name or named restaurant. Leave query empty "
                        "for meal times, general food categories, texture, diet and dietary restrictions. "
                        "Use cuisine only for an explicitly requested cuisine from this list: "
                        "South Indian, North Indian, Chinese, Biryani, Street Food, Healthy, Seafood, Desserts. "
                        "Use find for food requests with "
                        "any dietary, price, time or spice criteria. Ask only if the request is vague. "
                        "Use cart only when the user asks to see an existing cart. "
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
        async with httpx.AsyncClient(timeout=httpx.Timeout(24, connect=5)) as http:
            for attempt in range(2):
                try:
                    response = await http.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                        headers={"x-goog-api-key": key},
                        json=payload,
                    )
                except (httpx.TimeoutException, httpx.NetworkError):
                    if attempt:
                        raise
                    await asyncio.sleep(1)
                    continue
                if not attempt and response.status_code in (429, 500, 502, 503, 504):
                    retry_after = response.headers.get("Retry-After", "2")
                    if retry_after.isdecimal() and int(retry_after) <= 10:
                        await asyncio.sleep(int(retry_after))
                        continue
                break
            response.raise_for_status()
            data = response.json()
            parts = data["candidates"][0]["content"]["parts"]
            args = next(part["functionCall"]["args"] for part in parts if "functionCall" in part)
            model = Intent.model_validate(args)
            usage = data.get("usageMetadata", {})
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        IndexError,
        StopIteration,
        ValidationError,
    ) as exc:
        reason = (
            exc.response.status_code
            if isinstance(exc, httpx.HTTPStatusError)
            else type(exc).__name__
        )
        logger.warning("Gemini intent extraction failed (%s)", reason)
        return local, "local_fallback", 0, 0
    # A model can narrow a request, but cannot remove explicit constraints.
    model.allergens = sorted(set(local.allergens) | set(model.allergens))
    model.veg |= local.veg
    model.jain |= local.jain
    model.max_total = min(filter(None, (local.max_total, model.max_total)), default=None)
    model.max_eta = min(filter(None, (local.max_eta, model.max_eta)), default=None)
    model.min_spice = max(local.min_spice, model.min_spice)
    model.max_spice = min(local.max_spice, model.max_spice)
    model.quantity = local.quantity or model.quantity
    model.restaurant = local.restaurant
    model.exclude_foods = local.exclude_foods
    if local.query or local.restaurant:
        model.query = local.query
        if not local.cuisine:
            model.cuisine = ""
    elif re.fullmatch(
        r"(?:(?:quick|crispy|light|healthy|vegetarian|jain|spicy|tasty|cheap|sweet|south indian) )*(?:breakfast|lunch|dinner|food|meal|snack|desserts?|something|anything|dish|option)",
        model.query.strip(),
        re.IGNORECASE,
    ):
        model.query = ""
    if local.cuisine:
        model.cuisine = local.cuisine
    elif not local.query and not local.restaurant:
        # A model may combine a cuisine and a diet, e.g. "Biryani,Non-veg".
        # Search accepts one catalogue cuisine. Diet is enforced separately.
        categories = {part.strip().casefold() for part in model.cuisine.split(",")}
        matches = categories.intersection((*CUISINES, "biryani", "desserts"))
        model.cuisine = matches.pop() if len(matches) == 1 else ""
    if model.action in ("ask", "cart") and (
        local.query
        or local.cuisine
        or local.veg
        or local.jain
        or local.max_total
        or local.max_eta
        or local.min_spice
    ):
        model.action = "find"
    if local.action == "find" and (local.query or local.restaurant):
        model.action = "find"
    if local.action != "find":
        model.action = local.action
    if local.action in ("edit", "remove"):
        model.query = local.query
    if local.action == "swap" and local.cuisine and not local.query:
        model.query = ""
    return (
        model,
        MODEL,
        usage.get("promptTokenCount", 0),
        usage.get("totalTokenCount", 0) - usage.get("promptTokenCount", 0),
    )
