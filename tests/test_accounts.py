from conftest import token
from sqlalchemy import func, select

from twiggy.db import Dish, Restaurant, Session, seed


def test_seed_preserves_catalogue(client):
    seed()
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert db.scalar(select(func.count()).select_from(Dish)) == 3000
        assert db.get(Dish, "D0001").restaurant_id == "R001"


def test_evaluator_gets_fresh_identity(client, profile):
    first = token(client, profile)
    second = token(client, profile)
    assert first != second
    assert client.put("/api/profile", headers=first, json={**profile, "budget": 300}).is_success
    assert client.get("/api/profile", headers=second).json()["budget"] == 500
    assert client.get("/api/profile").status_code == 401
    assert (
        client.get("/api/profile", headers={"Authorization": "Bearer invalid"}).status_code == 401
    )


def test_signup_login(client, profile):
    credentials = {"email": "test@example.com", "password": "test-password"}
    body = {**credentials, "profile": {**profile, "address": "MG Road"}}
    assert client.post("/api/auth/signup", json=body).status_code == 201
    assert client.post("/api/auth/signup", json=body).status_code == 409
    assert (
        client.post("/api/auth/login", json={**credentials, "password": "wrong-pass"}).status_code
        == 401
    )
    login = client.post("/api/auth/login", json=credentials)
    headers = {"Authorization": "Bearer " + login.json()["token"]}
    assert client.get("/api/profile", headers=headers).json()["address"] == "MG Road"
