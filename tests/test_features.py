import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from conftest import token
from test_chat import message

from twiggy.db import Restaurant, Session


@pytest.fixture(autouse=True)
def local_parser(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.mark.parametrize(
    "sort,field,direction",
    [
        ("cheap", "price", 1),
        ("fast", "eta_minutes", 1),
        ("rating", "rating", -1),
        ("mild", "spice_level", 1),
        ("match", "rating", -1),
    ],
)
def test_compare_and_select(client, profile, sort, field, direction):
    headers = token(client, profile)
    initial = message(client, headers, "spicy food under 300 in 30 minutes")
    assert initial["recommendations"][0]["labels"][0] == "Best match"
    ranked = message(client, headers, "compare", sort=sort)
    assert ranked["status"] == "options" and ranked["cart"] == initial["cart"]
    options = ranked["recommendations"]
    if sort != "match":
        values = [d[field] * direction for d in options]
        assert values == sorted(values)
    assert all(
        d["price"] <= 300 and d["eta_minutes"] <= 30 and d["spice_level"] >= 4 for d in options
    )
    choice = options[-1]["dish_id"]
    selected = message(client, headers, "choose", dish_id=choice)
    assert selected["status"] == "preview" and selected["cart"]["items"][0]["dish_id"] == choice
    assert not client.get("/api/orders", headers=headers).json()


def test_spice_and_alternatives(client, profile):
    headers = token(client, profile)
    result = message(client, headers, "spicy pizza under 300")
    assert result["status"] == "refuse" and not result["cart"]["items"]
    assert result["recommendations"]
    assert all(
        d["spice_level"] >= 4 and "peanut" not in d["allergens"] for d in result["recommendations"]
    )
    chosen = message(client, headers, "select", dish_id=result["recommendations"][0]["dish_id"])
    assert chosen["cart"]["rules"]["min_spice"] == 4
    assert message(client, headers, "make it less spicy")["cart"]["rules"]["max_spice"] <= 2
    assert not client.get("/api/orders", headers=headers).json()


def test_memory_scoped_to_account_and_restaurant(client, profile):
    headers = token(client, profile)
    for dish in ("D0001", "D0001", "D0005"):
        client.put(
            "/api/cart", headers=headers, json={"dish_id": dish, "quantity": 1}
        ).raise_for_status()
        preview = client.post("/api/orders/preview", headers=headers).json()
        client.post(
            "/api/orders", headers=headers, json={"confirmation_id": preview["confirmation_id"]}
        ).raise_for_status()
    memory = client.get("/api/memory", headers=headers).json()
    assert memory["count"] == 3 and memory["spend"] == 343 and memory["spice"] == 4
    assert memory["dishes"][0] == ["Mysore Masala Dosa", 2]
    assert client.get("/api/memory", headers=token(client, profile)).json() == {"count": 0}
    assert message(client, headers, "My usual from Unknown Cafe")["status"] == "ask"
    usual = message(client, headers, "My usual from Chaat Hub 1")
    assert usual["cart"]["items"][0]["dish_id"] == "D0001"
    message(client, headers, "clear cart")
    client.put(
        "/api/profile", headers=headers, json={**profile, "memory": False}
    ).raise_for_status()
    assert client.get("/api/memory", headers=headers).json() == {"count": 0}
    assert message(client, headers, "My usual")["status"] == "ask"


def test_trace_redaction(client, profile):
    headers = token(client, profile)
    message(client, headers, "order dosa")
    response = client.post("/api/chat", headers=headers, json={"text": "yes"})
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    trace = [e for e in events if e["type"] in ("tool", "tool_result")]
    assert "confirmation_id" not in str(trace) and "order_id" not in str(trace)
    assert all(e["ms"] >= 0 and e["result"] for e in trace if e["type"] == "tool_result")
    assert any(
        e["name"] == "place_order" and e.get("result", {}).get("status") == "PLACED" for e in trace
    )


def test_concurrent_group_shares_and_review(client, profile):
    host = token(client, {**profile, "budget": 1500})
    guests = [token(client, profile) for _ in range(2)]
    client.put(
        "/api/cart", headers=host, json={"dish_id": "D0001", "quantity": 1}
    ).raise_for_status()
    code = client.post("/api/groups", headers=host).json()["code"]
    url = "/api/groups/" + code
    preview = message(client, host, "preview order")

    def contribute(i):
        return client.post(
            url + "/items",
            headers=guests[i],
            json={"dish_id": "D0001", "quantity": 1, "name": f"Friend {i}"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(r.is_success for r in pool.map(contribute, range(2)))
    current = client.get("/api/cart", headers=host).json()
    assert current["group_version"] > preview["cart"]["version"]
    assert current["total"] == 1029 and len(current["items"][0]["shares"]) == 3
    assert client.get(url, headers=guests[0]).json()["items"] == current["items"]
    assert message(client, host, "yes")["status"] == "ask"
    assert message(client, host, "preview order")["status"] == "preview"
    assert message(client, host, "yes")["status"] == "placed"
    assert client.get(url, headers=guests[0]).status_code == 404


def test_dashboard_uses_gemini_report(client, profile):
    report = client.get("/api/evaluation", headers=token(client, profile)).json()
    assert report["intents"] == len(report["cases"]) == 40
    assert report["passed"] == sum(row["success"] for row in report["cases"])
    assert report["gemini_intents"] == 40 and report["source"] == "Render · Gemini"
    assert client.get("/api/evaluation").status_code == 401


def test_chennai_availability_sequence(client, profile):
    headers = token(
        client,
        {**profile, "city": "Chennai", "diet": "nonveg", "budget": 2000, "allergens": ["tree_nut"]},
    )
    first = message(client, headers, "Is there any chicken 65")
    assert "Chicken 65" in first["reply"] and "other chicken dishes" in first["reply"]
    assert first["recommendations"] and not first["cart"]["items"]
    assert all(
        "chicken" in d["name"].lower() and "tree_nut" not in d["allergens"]
        for d in first["recommendations"]
    )
    menu = message(client, headers, "Biryani")
    assert menu["status"] == "options" and not menu["cart"]["items"]
    mutton = next(d for d in menu["recommendations"] if "Mutton" in d["name"])
    selection = message(client, headers, "Select " + mutton["name"], dish_id=mutton["dish_id"])
    assert selection["status"] == "preview"
    available = message(client, headers, "You need chicken available")
    assert available["status"] == "options" and available["cart"] == selection["cart"]
    assert all("chicken" in d["name"].lower() for d in available["recommendations"])
    assert message(client, headers, "yes")["status"] == "ask"
    assert not client.get("/api/orders", headers=headers).json()


@pytest.mark.parametrize(
    "question,expected",
    [
        ("Do you have chicken biryani?", "chicken biryani"),
        ("Is there any chicken?", "chicken"),
        ("Show me grilled chicken bowl", "grilled chicken bowl"),
        ("Do you have chicken curry?", "chicken curry"),
        ("Chicken 65 available?", "chicken 65"),
        ("Any paneer 65?", "paneer 65"),
        ("Do you have chicken burgers?", "chicken burger"),
        ("Is there any chicken sixty five?", "chicken 65"),
    ],
)
def test_availability_keeps_specific_name(client, profile, question, expected):
    headers = token(client, {**profile, "city": "Chennai", "diet": "nonveg", "budget": 2000})
    answer = message(client, headers, question)
    assert expected in answer["reply"].lower()
    assert not answer["cart"]["items"]
    if answer["status"] == "options":
        assert all(expected in d["name"].lower() for d in answer["recommendations"])
    else:
        assert answer["status"] == "refuse"


def test_explicit_add_and_replacement(client, profile):
    headers = token(client, {**profile, "city": "Chennai", "diet": "nonveg", "budget": 2000})
    first = message(client, headers, "order mutton biryani")
    assert first["status"] == "preview"
    replacement = message(client, headers, "I want chicken biryani")
    assert len(replacement["cart"]["items"]) == 1
    assert "Chicken Biryani" in replacement["cart"]["items"][0]["name"]
    added = message(client, headers, "add mutton biryani too")
    assert len(added["cart"]["items"]) == 2
    assert not client.get("/api/orders", headers=headers).json()


def test_dish_at_named_restaurant_and_exclusions(client, profile):
    headers = token(client, {**profile, "city": "Chennai", "diet": "nonveg", "budget": 2000})
    result = message(client, headers, "Do you have chicken biryani at Desi House 12?")
    assert result["status"] == "options"
    assert all(
        d["restaurant"] == "Desi House 12" and "Chicken Biryani" in d["name"]
        for d in result["recommendations"]
    )
    result = message(client, headers, "Show me biryani without chicken")
    assert result["recommendations"]
    assert all(
        "Biryani" in d["name"] and "Chicken" not in d["name"] for d in result["recommendations"]
    )
    selected = message(client, headers, "select", dish_id=result["recommendations"][0]["dish_id"])
    assert selected["cart"]["rules"]["exclude_foods"] == ["chicken"]
    assert message(client, headers, "order chicken biryani")["status"] == "refuse"
    assert client.get("/api/cart", headers=headers).json() == selected["cart"]


def test_restaurant_name_does_not_match_dish(client, profile):
    headers = token(client, {**profile, "city": "Chennai", "diet": "nonveg", "budget": 2000})
    result = client.get(
        "/api/restaurants",
        headers=headers,
        params={"dish_name": "biryani", "restaurant": "Biryani Co 42"},
    )
    assert result.json()["restaurants"] == []
    for query in ("show me chicken", "show me biryani", "show me dosa", "show me paneer"):
        answer = message(client, headers, query)
        assert answer["status"] == "options" and answer["recommendations"]
        assert all(query.split()[-1] in d["name"].lower() for d in answer["recommendations"])
        assert not answer["cart"]["items"]


def test_recorded_request_checks_both_dishes(client, profile):
    headers = token(client, {**profile, "diet": "nonveg"})
    result = message(
        client, headers, "No I want a mutton biryani and is there any chicken tandoori available"
    )
    assert all(
        name in result["reply"] for name in ("mutton biryani", "tandoori chicken", "Bengaluru")
    )
    assert not result["cart"]["items"]
    result = message(client, headers, "What about chicken tandoori?")
    assert "tandoori chicken" in result["reply"] and "other chicken dishes" in result["reply"]
    assert all("tandoori" not in d["name"].lower() for d in result["recommendations"])


@pytest.mark.parametrize(
    "confirmation",
    [
        "Sure please order",
        "Yes place the order",
        "Yeah I already ordered everything just place the order",
        "Nothing Just place the order",
    ],
)
def test_spoken_checkout_confirms_existing_preview(client, profile, confirmation):
    headers = token(client, profile)
    assert message(client, headers, "order dosa")["status"] == "preview"
    assert message(client, headers, confirmation)["status"] == "placed"
    assert message(client, headers, confirmation)["status"] == "empty"
    assert len(client.get("/api/orders", headers=headers).json()) == 1


def test_bundle_and_fresh_approval(client, profile):
    headers = token(client, {**profile, "budget": 1200})
    result = message(client, headers, "I want two dosas and one idli sambar")
    assert result["status"] == "preview"
    assert any(d["quantity"] == 2 and "Dosa" in d["name"] for d in result["cart"]["items"])
    assert any(d["quantity"] == 1 and "Idli Sambar" in d["name"] for d in result["cart"]["items"])
    assert message(client, headers, "no")["status"] == "declined"
    assert message(client, headers, "just place the order")["status"] == "preview"
    assert client.get("/api/orders", headers=headers).json() == []
    assert message(client, headers, "Sure please order")["status"] == "placed"


def test_multi_restaurant_chat_preview_checkout_and_reorder(client, profile):
    headers = token(client, {**profile, "budget": 1000})
    result = message(
        client,
        headers,
        "Order Mysore Masala Dosa from Chaat Hub 1 and Gulab Jamun from Dosa Junction 7",
    )
    assert result["status"] == "preview", result["reply"]
    cart = result["cart"]
    deliveries = {d["restaurant_id"]: d for d in cart["deliveries"]}
    assert set(deliveries) == {"R001", "R007"}
    assert cart["restaurant_id"] is None
    assert cart["eta_minutes"] == max(d["eta_minutes"] for d in deliveries.values())
    assert cart["total"] == sum(d["subtotal"] for d in deliveries.values())
    for d in deliveries.values():
        assert f"{d['restaurant']} · {d['eta_minutes']} min" in result["reply"]
    assert client.get("/api/orders", headers=headers).json() == []
    placed = message(client, headers, "Yes place the order")
    assert placed["status"] == "placed"
    order_id = placed["order"]["order_id"]
    assert placed["order"]["cart"]["deliveries"] == cart["deliveries"]
    assert client.get("/api/orders", headers=token(client, profile)).json() == []
    assert message(client, headers, "yes")["status"] != "placed"
    assert len(client.get("/api/orders", headers=headers).json()) == 1
    memory = client.get("/api/memory", headers=headers).json()
    assert {d[0] for d in memory["restaurants"]} == {"Chaat Hub 1", "Dosa Junction 7"}
    usual = message(client, headers, "My usual from Dosa Junction 7")
    assert usual["status"] == "preview"
    assert usual["cart"]["restaurant_id"] == "R007"
    message(client, headers, "clear cart")
    repeat = message(client, headers, "Repeat this order", order_id=order_id)
    assert repeat["cart"]["deliveries"] == cart["deliveries"]


def test_browse_second_restaurant_and_add_to_existing_cart(client, profile):
    headers = token(client, {**profile, "budget": 1000})
    first = message(client, headers, "Order Mysore Masala Dosa from Chaat Hub 1")
    assert first["status"] == "preview"
    browse = message(client, headers, "Do you have Gulab Jamun from Dosa Junction 7?")
    assert browse["status"] == "options"
    assert browse["cart"] == first["cart"]
    dish = browse["recommendations"][0]
    selected = message(client, headers, "Select " + dish["name"], dish_id=dish["dish_id"])
    assert selected["status"] == "preview"
    assert {d["restaurant_id"] for d in selected["cart"]["deliveries"]} == {"R001", "R007"}


@pytest.mark.parametrize(
    "request_text, expected",
    [
        ("Order gulab jamun and dosa", {"gulab jamun": 1, "dosa": 1}),
        ("Order dosa and 2 gulab jamuns", {"dosa": 1, "gulab jamun": 2}),
        ("Order dosa and do not add gulab jamun", {"dosa": 1}),
        ("Order chicken biryani and no egg biryani", {"chicken biryani": 1}),
    ],
)
def test_coordinated_order_preserves_requested_dishes(client, profile, request_text, expected):
    city = "Chennai" if "chicken" in request_text else "Bengaluru"
    headers = token(client, {**profile, "city": city, "diet": "nonveg", "budget": 2000})
    result = message(client, headers, request_text)
    assert result["status"] == "preview", result["reply"]
    items = result["cart"]["items"]
    assert len(items) == len(expected)
    for name, quantity in expected.items():
        assert any(name in item["name"].lower() and quantity == item["quantity"] for item in items)
    assert not client.get("/api/orders", headers=headers).json()


def test_multi_dish_followups_and_fresh_confirmation(client, profile):
    headers = token(client, {**profile, "budget": 2000})
    initial = message(client, headers, "Order dosa and a dessert")
    assert initial["status"] == "preview" and len(initial["cart"]["items"]) == 2
    assert message(client, headers, "Make it two")["status"] == "ask"
    edited = message(client, headers, "The dosa")
    assert edited["status"] == "preview"
    assert any("Dosa" in item["name"] and item["quantity"] == 2 for item in edited["cart"]["items"])
    assert message(client, headers, "No, don't place the order")["status"] == "declined"
    assert message(client, headers, "yes")["status"] == "ask"
    assert message(client, headers, "Remove both")["status"] == "empty"
    assert message(client, headers, "Order dosa and gulab jamun")["status"] == "preview"
    added = message(client, headers, "Add another gulab jamun")
    assert len(added["cart"]["items"]) == 2
    assert any(
        "Gulab Jamun" in item["name"] and item["quantity"] == 2 for item in added["cart"]["items"]
    )
    browse = message(client, headers, "Do you have idli?")
    assert browse["status"] == "options" and not browse["confirmation_pending"]
    assert message(client, headers, "first")["status"] == "preview"
    assert message(client, headers, "Yes, go ahead and place it")["status"] == "placed"


def test_partial_availability_requires_a_new_preview(client, profile):
    headers = token(client, {**profile, "city": "Chennai", "diet": "nonveg", "budget": 2000})
    result = message(client, headers, "I want mutton biryani and chicken tandoori")
    assert result["status"] == "refuse" and not result["cart"]["items"]
    preview = message(client, headers, "yes")
    assert preview["status"] == "preview" and preview["confirmation_pending"]
    assert all("Mutton Biryani" in item["name"] for item in preview["cart"]["items"])
    assert not client.get("/api/orders", headers=headers).json()
    assert message(client, headers, "Yes go ahead")["status"] == "placed"


@pytest.mark.parametrize(
    "request_text, decline, confirm",
    [
        ("मुझे दो डोसा और एक गुलाब जामुन चाहिए", "नहीं, ऑर्डर मत करो", "हाँ, ऑर्डर कर दो"),
        ("Mujhe do dosa aur ek gulab jamun chahiye", "nahi", "haan order kar do"),
    ],
)
def test_multilingual_checkout(client, profile, request_text, decline, confirm):
    headers = token(client, {**profile, "budget": 1000})
    result = message(client, headers, request_text)
    assert result["status"] == "preview"
    assert sorted(item["quantity"] for item in result["cart"]["items"]) == [1, 2]
    assert message(client, headers, decline)["status"] == "declined"
    assert message(client, headers, confirm)["status"] == "preview"
    assert not client.get("/api/orders", headers=headers).json()
    assert message(client, headers, confirm)["status"] == "placed"
    assert len(client.get("/api/orders", headers=headers).json()) == 1


def test_hindi_large_order_and_limits(client, profile):
    headers = token(client, {**profile, "budget": 5000})
    result = message(client, headers, "मुझे १० डोसा चाहिए")
    assert result["status"] == "preview" and result["cart"]["total"] > 2000
    assert message(client, headers, "हाँ")["status"] == "reconfirm"
    assert not client.get("/api/orders", headers=headers).json()
    assert message(client, headers, "जी हाँ")["status"] == "placed"
    result = message(client, headers, "मुझे दो डोसा ४०० रुपये के अंदर चाहिए")
    assert result["status"] == "refuse" and not result["cart"]["items"]
    assert message(client, headers, "हाँ")["status"] != "placed"


@contextmanager
def closed_restaurant(restaurant_id):
    with Session.begin() as db:
        db.get(Restaurant, restaurant_id).is_open = False
    try:
        yield
    finally:
        with Session.begin() as db:
            db.get(Restaurant, restaurant_id).is_open = True


def test_multi_restaurant_checks_whole_cart_and_rechecks_open_status(client, profile):
    headers = token(client, {**profile, "budget": 490})

    def change(dish, quantity):
        return client.put(
            "/api/cart", headers=headers, json={"dish_id": dish, "quantity": quantity}
        )

    change("D0001", 1).raise_for_status()
    assert change("D0151", 1).status_code == 409  # Combined total 491.
    change("D0001", 0).raise_for_status()
    client.put(
        "/api/profile", headers=headers, json={**profile, "budget": 1000, "allergens": ["tree_nut"]}
    ).raise_for_status()
    change("D0001", 1).raise_for_status()
    assert change("D0151", 1).status_code == 409
    change("D0157", 1).raise_for_status()
    preview = client.post("/api/orders/preview", headers=headers).json()
    with closed_restaurant("R007"):
        assert client.post("/api/orders/preview", headers=headers).status_code == 409
        response = client.post(
            "/api/orders", headers=headers, json={"confirmation_id": preview["confirmation_id"]}
        )
        assert response.status_code == 409 and "Dosa Junction 7" in response.json()["detail"]
        assert client.get("/api/orders", headers=headers).json() == []
        assert not client.get("/api/cart", headers=headers).json()["deliveries"][1]["is_open"]
        assert change("D0157", 0).json()["restaurant_id"] == "R001"
        assert change("D0157", 1).status_code == 409


def test_fried_lookup_and_unspecified_side(client, profile):
    headers = token(client, {**profile, "diet": "nonveg"})
    side = message(client, headers, "I would like to eat some chicken with some side dish")
    assert side["status"] == "ask" and not side["cart"]["items"]
    result = message(client, headers, "Is there any dry items or fry items?")
    assert "doesn’t label dishes as dry" in result["reply"]
    assert result["status"] == "options" and result["recommendations"]
    assert all("fried" in d["name"].lower() for d in result["recommendations"])
    assert not result["cart"]["items"]
