from conftest import token


def test_shared_order(client, profile):
    host = token(client, {**profile, "budget": 1000})
    guest = token(client, {**profile, "diet": "jain"})
    client.put("/api/cart", headers=host, json={"dish_id": "D0001", "quantity": 1})
    previous = client.post("/api/orders/preview", headers=host).json()
    code = client.post("/api/groups", headers=host).json()["code"]
    url = "/api/groups/" + code
    assert client.get(url).status_code == 401
    menu = client.get(url, headers=guest).json()
    assert all(d["jain_friendly"] and "peanut" not in d["allergens"] for d in menu["dishes"])
    assert (
        client.post(
            url + "/items", headers=guest, json={"dish_id": "D0001", "quantity": 1}
        ).status_code
        == 409
    )
    assert (
        client.post(url + "/items", headers=guest, json={"dish_id": "D0005", "quantity": 1}).json()[
            "total"
        ]
        == 629
    )
    assert client.get("/api/cart", headers=guest).json()["total"] == 0
    assert (
        client.post(
            "/api/orders", headers=host, json={"confirmation_id": previous["confirmation_id"]}
        ).status_code
        == 409
    )
    preview = client.post("/api/orders/preview", headers=host).json()
    body = {"confirmation_id": preview["confirmation_id"]}
    assert client.post("/api/orders", headers=guest, json=body).status_code == 409
    assert client.post("/api/orders", headers=host, json=body).status_code == 200
    assert client.get(url, headers=guest).status_code == 404
