import time
from concurrent.futures import ThreadPoolExecutor

from conftest import token
from sqlalchemy import select

from twiggy.db import Order, Preview, Session


def test_simultaneous_checkout_consumes_preview_once(client, profile):
    headers = token(client, profile)
    client.put("/api/cart", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=headers).json()
    body = {"confirmation_id": preview["confirmation_id"]}

    def checkout():
        return client.post("/api/orders", headers=headers, json=body).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        requests = [pool.submit(checkout) for _ in range(8)]
        assert sorted(request.result() for request in requests) == [200] + [409] * 7
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_reject_malformed_cart_changes(client, profile):
    headers = token(client, profile)
    for change in ({"quantity": True}, {"quantity": 1, "price": 1}, {"quantity": "1"}):
        body = {"dish_id": "D0001", **change}
        assert client.put("/api/cart", headers=headers, json=body).status_code == 422
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_search_and_eta(client, profile):
    headers = token(client, {**profile, "lat": 13.04221, "lng": 77.61355})
    params = {
        "query": "Mysore Masala Dosa",
        "cuisine": "South Indian",
        "max_price": 343,
        "max_eta_minutes": 10,
        "min_rating": 4.7,
        "veg": "true",
    }
    rows = client.get("/api/restaurants", headers=headers, params=params).json()["restaurants"]
    assert any(
        d["dish_id"] == "D0001" and d["eta_minutes"] == 10 for r in rows for d in r["dishes"]
    )
    assert all(r["rating"] >= 4.7 and r["is_open"] for r in rows)
    assert all(
        d["price"] <= 343 and d["eta_minutes"] <= 10 and d["veg_type"] == "veg"
        for r in rows
        for d in r["dishes"]
    )
    assert "description" not in str(rows)


def test_zero_spice_dishes_are_visible_and_filterable(client, profile):
    headers = token(client, profile)
    menu = client.get("/api/restaurants/R001/menu", headers=headers).json()["dishes"]
    assert any(d["dish_id"] == "D0013" and d["spice_level"] == 0 for d in menu)
    result = client.get("/api/restaurants", headers=headers, params={"max_spice": 0})
    dishes = [d for row in result.json()["restaurants"] for d in row["dishes"]]
    assert dishes and all(d["spice_level"] == 0 for d in dishes)


def test_unsafe_cart_changes_roll_back(client, profile):
    headers = token(client, profile)
    for dish in ("D0002", "D0010", "D0301", "D0001"):
        quantity = 2 if dish == "D0001" else 1
        assert (
            client.put(
                "/api/cart", headers=headers, json={"dish_id": dish, "quantity": quantity}
            ).status_code
            == 409
        )
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    jain = token(client, {**profile, "diet": "jain"})
    assert (
        client.put("/api/cart", headers=jain, json={"dish_id": "D0001", "quantity": 1}).status_code
        == 409
    )


def test_preview_invalidated_after_swap_and_expiry(client, profile):
    headers = token(client, profile)
    client.put("/api/cart", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    data = client.post("/api/orders/preview", headers=headers).json()
    swap = {"replace_id": "D0001", "dish_id": "D0010", "quantity": 1}
    assert client.put("/api/cart", headers=headers, json=swap).status_code == 409
    assert client.get("/api/cart", headers=headers).json()["total"] == 343
    assert client.put("/api/cart", headers=headers, json={**swap, "dish_id": "D0005"}).is_success
    assert (
        client.post(
            "/api/orders", headers=headers, json={"confirmation_id": data["confirmation_id"]}
        ).status_code
        == 409
    )
    key = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    with Session.begin() as db:
        db.get(Preview, key).expires_at = int(time.time()) - 1
    assert (
        client.post("/api/orders", headers=headers, json={"confirmation_id": key}).status_code
        == 409
    )


def test_large_order_and_lifecycle(client, profile):
    headers = token(client, {**profile, "budget": 3000})
    client.put("/api/cart", headers=headers, json={"dish_id": "D0001", "quantity": 6})
    preview = client.post("/api/orders/preview", headers=headers).json()
    assert preview["requires_second_confirmation"]
    body = {"confirmation_id": preview["confirmation_id"]}
    assert client.post("/api/orders", headers=headers, json=body).status_code == 409
    placed = client.post("/api/orders", headers=headers, json={**body, "confirm_large_order": True})
    assert placed.json()["status"] == "PLACED"
    order_id = placed.json()["order_id"]
    for index, state in enumerate(["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"], 1):
        with Session.begin() as db:
            db.scalar(select(Order).where(Order.id == order_id)).placed_at = (
                int(time.time()) - index * 15
            )
        assert client.get(f"/api/orders/{order_id}", headers=headers).json()["status"] == state
    assert client.post(f"/api/orders/{order_id}/cancel", headers=headers).status_code == 409
