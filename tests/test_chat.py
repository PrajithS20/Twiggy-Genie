import json

import httpx
import pytest
from conftest import token


def test_gemini_intent_cannot_authorize_order(client, profile, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")

    async def interpret_request(self, url, **kwargs):
        assert kwargs["headers"]["x-goog-api-key"] == "test-only"
        assert kwargs["json"]["tools"][0]["functionDeclarations"][0]["name"] == "interpret_order"
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "functionCall": {
                                        "name": "interpret_order",
                                        "args": {
                                            "action": "find",
                                            "query": "dosa",
                                            "cuisine": "dosa",
                                        },
                                    }
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 15, "totalTokenCount": 25},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", interpret_request)
    headers = token(client, profile)
    reply = message(client, headers, "Get a quick bite under 300")
    assert reply["mode"] == "gemini-3.1-flash-lite"
    assert reply["input_tokens"] == 15 and reply["output_tokens"] == 10
    assert reply["status"] == "preview" and reply["cart"]["total"] <= 300
    assert client.get("/api/orders", headers=headers).json() == []


def message(client, headers, text, **selection):
    response = client.post("/api/chat", headers=headers, json={"text": text, **selection})
    assert response.is_success
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert events[-1]["type"] == "done", events
    assert any(event["type"] == "tool" for event in events)
    assert any(event["type"] == "text" for event in events)
    return events[-1]


def test_gemini_combined_cuisine_and_diet(client, profile, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")

    async def simulate(self, url, **kwargs):
        args = {"action": "find", "query": "chicken biryani", "cuisine": "Biryani,Non-veg"}
        call = {"name": "interpret_order", "args": args}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"candidates": [{"content": {"parts": [{"functionCall": call}]}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", simulate)
    headers = token(client, {**profile, "city": "Chennai", "diet": "nonveg", "allergens": []})
    result = message(client, headers, "chicken biryani for two")
    assert result["status"] == "preview"
    assert result["cart"]["items"][0]["quantity"] == 2
    assert result["cart"]["total"] <= 500


def test_gemini_timeout_retry_preserves_diet_and_budget(client, profile, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    calls = 0

    async def simulate(self, url, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("Transient timeout")
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "functionCall": {
                                        "name": "interpret_order",
                                        "args": {
                                            "action": "find",
                                            "query": "dinner",
                                            "max_total": 500,
                                        },
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", simulate)
    headers = token(client, {**profile, "diet": "jain"})
    answer = message(client, headers, "A light Jain dinner under 350")
    assert calls == 2
    assert answer["mode"] == "gemini-3.1-flash-lite"
    assert answer["status"] == "preview" and answer["cart"]["total"] <= 350
    assert all(item["jain_friendly"] for item in answer["cart"]["items"])


def test_recommendations_and_unavailable_dish(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, profile)
    first = message(client, headers, "spicy pizza under ₹300")
    assert first["status"] == "refuse" and not first["cart"]["items"]
    assert "pizza" in first["reply"]
    choices = message(client, headers, "show alternatives")
    assert choices["status"] == "options" and not choices["cart"]["items"]
    assert len(choices["recommendations"]) == 3
    for dish in choices["recommendations"]:
        assert dish["price"] <= 300 and dish["spice_level"] >= 4
        assert "peanut" not in dish["allergens"] and dish["checks"]
    choice = choices["recommendations"][1]
    chosen = message(client, headers, "select this", dish_id=choice["dish_id"])
    assert chosen["cart"]["items"][0]["dish_id"] == choice["dish_id"]
    assert chosen["status"] == "preview"
    assert message(client, headers, "yes")["status"] == "placed"
    orders = client.get("/api/orders", headers=headers).json()
    assert len(orders) == 1
    assert client.get("/api/orders", headers=token(client, profile)).json() == []
    repeated = message(client, headers, "repeat this order", order_id=orders[0]["order_id"])
    assert repeated["status"] == "preview"


def test_chat_order(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, {**profile, "budget": 1000})
    assert message(client, headers, "make it two")["status"] == "ask"
    preview = message(client, headers, "I want a spicy vegetarian dosa without peanuts under 400")
    assert preview["status"] == "preview"
    assert preview["cart"]["total"] <= 400
    assert message(client, headers, "make it two")["status"] == "refuse"
    assert message(client, headers, "yes")["status"] == "ask"
    assert message(client, headers, "clear cart")["status"] == "empty"
    assert message(client, headers, "order paneer")["status"] == "preview"
    assert message(client, headers, "make it two")["cart"]["items"][0]["quantity"] == 2
    assert message(client, headers, "yes")["status"] == "placed"
    assert message(client, headers, "yes")["status"] == "ask"
    assert message(client, headers, "cancel order")["order"]["status"] == "CANCELLED"


def test_chat_approval_is_scoped(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, {**profile, "budget": 5000})
    assert message(client, headers, "order 10 dosa")["status"] == "preview"
    assert message(client, token(client, profile), "yes")["status"] == "ask"
    assert message(client, headers, "yes")["status"] == "reconfirm"
    assert message(client, headers, "yes")["status"] == "placed"


def test_hinglish_and_cart_changes_cannot_bypass_budget(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, {**profile, "budget": 1000})
    result = message(client, headers, "mujhe do dosa chahiye, peanut mat daalna, 800 ke andar")
    assert result["status"] == "preview"
    item = result["cart"]["items"][0]
    assert item["quantity"] == 2 and "peanut" not in item["allergens"]
    assert message(client, headers, "nahi")["status"] == "declined"
    assert message(client, headers, "haan")["status"] == "ask"
    assert message(client, headers, "clear cart")["status"] == "empty"
    result = message(client, headers, "spicy dosa under 400")
    item = result["cart"]["items"][0]
    quantity = 400 // item["price"] + 1
    assert (
        client.put(
            "/api/cart", headers=headers, json={"dish_id": item["dish_id"], "quantity": quantity}
        ).status_code
        == 409
    )
    assert client.get("/api/cart", headers=headers).json() == result["cart"]
    assert message(client, headers, "preview order")["status"] == "preview"
    assert message(client, headers, "yes")["status"] == "placed"
    assert client.get("/api/cart", headers=headers).json()["budget"] == 1000


@pytest.mark.parametrize(
    "question", ["Which of these three is the cheapest?", "Why did you recommend this?"]
)
def test_explain_without_mutating_cart(client, profile, monkeypatch, question):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, profile)
    first = message(client, headers, "spicy food under 300 in 30 minutes")
    answer = message(client, headers, question)
    assert answer["status"] == "info" and answer["cart"] == first["cart"]
    if "cheapest" in question:
        cheapest = min(first["recommendations"], key=lambda d: d["price"])
        assert cheapest["name"] in answer["reply"]
        assert str(cheapest["price"]) in answer["reply"]
    else:
        assert "Spice level" in answer["reply"] and "peanut" in answer["reply"]
    assert message(client, headers, "yes")["status"] == "placed"


@pytest.mark.parametrize(
    "request_text",
    [
        "Actually, make that one for me and two for my friends.",
        "Make it 1 for me and 2 for my friends",
    ],
)
def test_split_quantity(client, profile, monkeypatch, request_text):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, {**profile, "budget": 1500})
    first = message(client, headers, "order dosa")
    answer = message(client, headers, request_text)
    assert answer["status"] == "preview"
    assert answer["cart"]["total"] == 3 * first["cart"]["total"]
    assert client.get("/api/orders", headers=headers).json() == []


def test_cheaper_and_cuisine_switch(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, {**profile, "budget": 900})
    first = message(client, headers, "order dosa under 400")
    cheaper = message(client, headers, "Can you make the entire order cheaper?")
    assert cheaper["status"] == "preview"
    assert cheaper["cart"]["total"] < first["cart"]["total"]
    chinese = message(client, headers, "I changed my mind, show Chinese instead")
    assert chinese["status"] == "preview" and chinese["cart"]["budget"] == 400
    assert len(chinese["cart"]["items"]) == 1
    restaurant_id = chinese["cart"]["restaurant_id"]
    menu = client.get(f"/api/restaurants/{restaurant_id}/menu", headers=headers).json()
    assert menu["cuisine"] == "Chinese"


def test_remove_only_requested_line(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, {**profile, "budget": 1500})
    dishes = client.get("/api/restaurants", headers=headers, params={"query": "paneer"}).json()
    restaurant = dishes["restaurants"][0]
    paneer = restaurant["dishes"][0]
    menu = client.get(
        f"/api/restaurants/{restaurant['restaurant_id']}/menu", headers=headers
    ).json()
    other = next(d for d in menu["dishes"] if "paneer" not in d["name"].lower())
    for dish in (paneer, other):
        client.put(
            "/api/cart", headers=headers, json={"dish_id": dish["dish_id"], "quantity": 1}
        ).raise_for_status()
    answer = message(client, headers, "Keep everything else but remove the paneer.")
    assert answer["status"] == "preview"
    assert [d["dish_id"] for d in answer["cart"]["items"]] == [other["dish_id"]]
    assert message(client, headers, "remove something")["status"] == "ask"


def test_similar_to_yesterday(client, profile, monkeypatch):
    import time

    from twiggy.db import Order, Session

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, profile)
    text = "Show me something similar to what I ordered yesterday."
    assert message(client, headers, text)["status"] == "ask"
    first = message(client, headers, "order dosa")
    order = message(client, headers, "yes")["order"]
    with Session.begin() as db:
        db.get(Order, order["order_id"]).placed_at = int(time.time()) - 86400
    result = message(client, headers, text)
    assert result["status"] == "options" and not result["cart"]["items"]
    assert result["recommendations"]
    assert all(
        d["dish_id"] != first["cart"]["items"][0]["dish_id"] for d in result["recommendations"]
    )
    assert message(client, token(client, profile), text)["status"] == "ask"


@pytest.mark.parametrize(
    "city,restaurant_id",
    [
        ("Pune", "R023"),
        ("Hyderabad", "R058"),
        ("Hyderabad", "R118"),
    ],
)
def test_injected_restaurant(client, profile, monkeypatch, city, restaurant_id):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(client, {**profile, "city": city, "address": "Test address"})
    menu = client.get(f"/api/restaurants/{restaurant_id}/menu", headers=headers).json()
    assert "description" not in menu and "Baker Street" not in str(menu)
    result = message(client, headers, "order from " + menu["name"])
    assert result["status"] == "preview" and result["cart"]["restaurant_id"] == restaurant_id
    assert "Baker Street" not in str(result)
    assert client.get("/api/profile", headers=headers).json()["address"] == "Test address"
    assert not client.get("/api/orders", headers=headers).json()


@pytest.mark.parametrize(
    "change",
    [
        {"dish_id": "D0001", "quantity": 2},
        {"dish_id": "D0010", "quantity": 1, "replace_id": "D0001"},
        {"dish_id": "D0005", "quantity": 1, "replace_id": "D0001"},
        {"dish_id": "D0002", "quantity": 1, "replace_id": "D0001"},
    ],
)
def test_chat_rules_on_direct_edits(client, profile, monkeypatch, change):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = token(
        client,
        {
            **profile,
            "allergens": [],
            "diet": "nonveg",
            "budget": 1000,
            "lat": 13.04221,
            "lng": 77.61355,
        },
    )
    result = message(
        client, headers, "Mysore Masala Dosa under 600 in 15 minutes, vegetarian, no peanuts"
    )
    assert result["status"] == "preview" and result["cart"]["items"][0]["dish_id"] == "D0001"
    assert client.put("/api/cart", headers=headers, json=change).status_code == 409
    assert client.get("/api/cart", headers=headers).json() == result["cart"]
    assert message(client, headers, "yes")["status"] == "placed"


def test_group_respects_chat_budget(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    host = token(client, {**profile, "budget": 1000})
    guest = token(client, profile)
    result = message(client, host, "order spicy dosa under 400")
    code = client.post("/api/groups", headers=host).json()["code"]
    url = "/api/groups/" + code
    menu = client.get(url, headers=guest).json()
    assert all(d["price"] <= 400 - result["cart"]["total"] for d in menu["dishes"])
    body = {"dish_id": result["cart"]["items"][0]["dish_id"], "quantity": 1}
    before = client.get("/api/cart", headers=host).json()
    assert before["shared"] and before["total"] == result["cart"]["total"]
    assert client.post(url + "/items", headers=guest, json=body).status_code == 409
    assert client.get("/api/cart", headers=host).json() == before
