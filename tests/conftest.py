import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from twiggy.db import Base, Session, seed
from twiggy.main import app


@pytest.fixture(scope="session")
def client(tmp_path_factory):
    engine = create_engine(f"sqlite:///{tmp_path_factory.mktemp('db') / 'tests.db'}")
    original = Session.kw["bind"]
    Session.configure(bind=engine)
    Base.metadata.create_all(engine)
    seed()
    with TestClient(app) as client:
        yield client
    Session.configure(bind=original)
    engine.dispose()


@pytest.fixture
def profile():
    return {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500}


def token(client, profile):
    response = client.post("/api/eval/token", json=profile)
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}
