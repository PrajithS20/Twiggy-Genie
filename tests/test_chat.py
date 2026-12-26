import json

import httpx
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
    client.put(
        "/api/cart", headers=headers, json={"dish_id": item["dish_id"], "quantity": quantity}
    ).raise_for_status()
    assert message(client, headers, "preview order")["status"] == "refuse"
    assert message(client, headers, "yes")["status"] == "ask"
