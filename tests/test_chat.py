import json

from conftest import token


def message(client, headers, text):
    response = client.post("/api/chat", headers=headers, json={"text": text})
    assert response.is_success
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert events[-1]["type"] == "done", events
    assert any(event["type"] == "tool" for event in events)
    assert any(event["type"] == "text" for event in events)
    return events[-1]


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
