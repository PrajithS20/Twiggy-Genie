"""A shared link grants permission to add dishes, never to place the host's order."""

import secrets
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from .auth import Profile, UserID
from .commerce import Line, MenuItem, cart, change_cart, item, restriction
from .db import Dish, GroupInvite, Restaurant, Session, User, write_session

router = APIRouter(prefix="/api/groups")


class Choice(BaseModel):
    dish_id: str
    quantity: int = Field(ge=1, le=100, strict=True)
    name: str | None = Field(None, max_length=40)


class GroupMenu(BaseModel):
    version: int
    budget: int
    items: list[Line]
    restaurant: str
    dishes: list[MenuItem]
    total: int
    expires_at: int
    contributors: list[str]


@router.post("")
def create_invite(user: UserID):
    with write_session() as db:
        host = db.get(User, user, with_for_update=True)
        current = cart(db, host)
        if not current.items:
            raise HTTPException(409, "Add a dish before inviting friends")
        if not current.restaurant_id:
            raise HTTPException(409, "Start a shared link with dishes from one restaurant")
        invite = GroupInvite(
            id=secrets.token_urlsafe(24),
            host_id=user,
            restaurant_id=current.restaurant_id,
            expires_at=int(time.time()) + 3600,
        )
        db.add(invite)
        return {"code": invite.id, "expires_at": invite.expires_at}


def available(db, code, guest):
    invite = db.get(GroupInvite, code)
    if not invite or invite.expires_at <= time.time():
        raise HTTPException(404, "This group order has ended")
    host = db.get(User, invite.host_id)
    profile = Profile.model_validate(db.get(User, guest).profile)
    host_profile = Profile.model_validate(host.profile)
    restaurant = db.get(Restaurant, invite.restaurant_id)
    if profile.city != restaurant.city:
        raise HTTPException(409, f"Switch your city to {restaurant.city} to join this order.")
    current = cart(db, host)
    remaining = min(profile.budget, current.budget - current.total)
    dishes = db.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant.id, Dish.price <= remaining)
        .order_by(Dish.rating.desc(), Dish.id)
    )
    eligible = [
        item(profile, restaurant, d)
        for d in dishes
        if not restriction(profile, restaurant, d)
        and not restriction(host_profile, restaurant, d)
        and current.rules.allows(item(host_profile, restaurant, d))
    ]
    return invite, GroupMenu(
        version=current.version,
        budget=current.budget,
        items=current.items,
        restaurant=restaurant.name,
        dishes=eligible,
        total=current.total,
        expires_at=invite.expires_at,
        contributors=current.contributors,
    )


@router.get("/{code}")
def menu(code: str, user: UserID) -> GroupMenu:
    with Session() as db:
        return available(db, code, user)[1]


@router.post("/{code}/items")
def contribute(code: str, user: UserID, choice: Choice):
    with Session() as db:
        invite, menu = available(db, code, user)
        selected = next((d for d in menu.dishes if d.dish_id == choice.dish_id), None)
        name = (choice.name or "").strip() or "Guest"
        if not selected:
            raise HTTPException(409, "This dish is unavailable for your group or your preferences")
    current = change_cart(
        invite.host_id,
        choice.dish_id,
        choice.quantity,
        add=True,
        invite_id=code,
        contributor=name,
        guest_id=user,
    )
    return {"total": current.total}
