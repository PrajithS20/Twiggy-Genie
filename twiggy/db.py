import json
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from sqlalchemy import JSON, ForeignKey, String, create_engine, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DATA = Path(__file__).resolve().parents[1] / "data"
url = os.getenv("DATABASE_URL", "sqlite:///twiggy.db")
if url.startswith("postgresql://"):
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
engine = create_engine(url, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)


@contextmanager
def write_session():
    with Session.begin() as db:
        # SQLite ignores FOR UPDATE. Reserve the writer before reading cart or preview state.
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("BEGIN IMMEDIATE"))
        yield db


class Base(DeclarativeBase):
    pass


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    description: Mapped[str]
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]] = mapped_column(JSON)
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: uuid4().hex)
    email: Mapped[str | None] = mapped_column(unique=True)
    password_hash: Mapped[str | None]
    profile: Mapped[dict] = mapped_column(JSON)
    cart_version: Mapped[int] = mapped_column(default=0)
    cart_rules: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AccessToken(Base):
    __tablename__ = "access_tokens"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[int]


class CartItem(Base):
    __tablename__ = "cart_items"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]
    shares: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)


class GroupInvite(Base):
    __tablename__ = "group_invites"
    id: Mapped[str] = mapped_column(primary_key=True)
    host_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    expires_at: Mapped[int]
    contributors: Mapped[list[str] | None] = mapped_column(JSON)


class Conversation(Base):
    __tablename__ = "conversations"
    token_digest: Mapped[str] = mapped_column(ForeignKey("access_tokens.digest"), primary_key=True)
    state: Mapped[dict] = mapped_column(JSON)


class Preview(Base):
    __tablename__ = "previews"
    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    cart_version: Mapped[int]
    total: Mapped[int]
    expires_at: Mapped[int]
    consumed: Mapped[bool] = mapped_column(default=False)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: uuid4().hex)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    preview_id: Mapped[str] = mapped_column(ForeignKey("previews.id"), unique=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    placed_at: Mapped[int]
    cancelled: Mapped[bool] = mapped_column(default=False)


def seed():
    with Session.begin() as db:
        if db.scalar(select(Restaurant.id).limit(1)):
            return
        for model in (Restaurant, Dish):
            path = DATA / f"{model.__tablename__}.json"
            rows = json.loads(path.read_text(encoding="utf-8"))
            db.add_all(model(**row) for row in rows)
            db.flush()


if __name__ == "__main__":
    seed()
