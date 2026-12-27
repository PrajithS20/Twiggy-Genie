import math
import secrets
import time
from contextlib import nullcontext
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from .auth import CITY_CENTERS, Profile
from .db import (
    CartItem,
    Dish,
    GroupInvite,
    Order,
    Preview,
    Restaurant,
    Session,
    User,
    write_session,
)

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Status = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")


class Filters(BaseModel):
    dish_name: str = ""
    restaurant: str = ""
    change_spice: bool = False
    query: str = ""
    cuisine: str = ""
    veg: bool = False
    max_price: int | None = Field(None, gt=0)
    min_rating: float = Field(0, ge=0, le=5)
    max_eta_minutes: int | None = Field(None, gt=0)
    min_spice: int = Field(0, ge=0, le=5)
    max_spice: int = Field(5, ge=0, le=5)
    exclude_allergens: list[str] = Field(default_factory=list)
    jain: bool = False
    limit: int = Field(10, ge=1, le=50)


class MenuItem(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    spice_level: int
    rating: float
    eta_minutes: int


class RestaurantMatch(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    dishes: list[MenuItem]


class SearchResults(BaseModel):
    restaurants: list[RestaurantMatch]


class Share(BaseModel):
    name: str
    quantity: int
    subtotal: int


class Line(MenuItem):
    restaurant_id: str | None = None
    quantity: int
    subtotal: int
    shares: list[Share] = Field(default_factory=list)


class CartRules(BaseModel):
    exclude_foods: list[Literal["chicken", "egg", "fish", "prawn", "paneer", "mutton"]] = Field(
        default_factory=list
    )
    min_spice: int = Field(0, ge=0, le=5)
    max_spice: int = Field(5, ge=0, le=5)
    max_total: int | None = Field(None, gt=0)
    max_eta: int | None = Field(None, gt=0)
    allergens: list[str] = Field(default_factory=list, max_length=20)
    veg: bool = False
    jain: bool = False

    def tighten(self, other: "CartRules") -> "CartRules":
        return CartRules(
            exclude_foods=sorted(set(self.exclude_foods) | set(other.exclude_foods)),
            min_spice=max(self.min_spice, other.min_spice),
            max_spice=min(self.max_spice, other.max_spice),
            max_total=min(filter(None, (self.max_total, other.max_total)), default=None),
            max_eta=min(filter(None, (self.max_eta, other.max_eta)), default=None),
            allergens=sorted(set(self.allergens) | set(other.allergens)),
            veg=self.veg or other.veg,
            jain=self.jain or other.jain,
        )

    def allows(self, dish: MenuItem, *, spice=True) -> bool:
        return not (
            any(food in dish.name.casefold() for food in self.exclude_foods)
            or (spice and not self.min_spice <= dish.spice_level <= self.max_spice)
            or set(self.allergens).intersection(dish.allergens)
            or (self.veg and dish.veg_type != "veg")
            or (self.jain and not dish.jain_friendly)
            or (self.max_eta and dish.eta_minutes > self.max_eta)
        )


class Delivery(BaseModel):
    restaurant_id: str
    restaurant: str
    eta_minutes: int
    subtotal: int
    is_open: bool = True


class Cart(BaseModel):
    shared: bool = False
    group_version: int = 0
    rules: CartRules = Field(default_factory=CartRules)
    restaurant_id: str | None
    restaurant: str | None = None
    version: int = 0
    contributors: list[str] = Field(default_factory=list)
    items: list[Line]
    deliveries: list[Delivery] = Field(default_factory=list)
    total: int
    budget: int
    eta_minutes: int
    currency: Literal["INR"] = "INR"


class Checkout(BaseModel):
    cart: Cart
    confirmation_id: str
    expires_at: int
    requires_second_confirmation: bool


class Receipt(BaseModel):
    order_id: str
    status: Status
    cart: Cart
    placed_at: int


def eta(profile: Profile, restaurant: Restaurant, dish: Dish) -> int:
    lat, lng = CITY_CENTERS[profile.city] if profile.lat is None else (profile.lat, profile.lng)
    a, b = math.radians(lat), math.radians(restaurant.lat)
    h = (
        math.sin((b - a) / 2) ** 2
        + math.cos(a) * math.cos(b) * math.sin(math.radians(restaurant.lng - lng) / 2) ** 2
    )
    km = 12742 * math.asin(math.sqrt(min(1, h)))
    return dish.prep_minutes + math.ceil(km * 60 / 20)


def restriction(profile: Profile, restaurant: Restaurant, dish: Dish) -> str | None:
    if restaurant.city != profile.city:
        return "Restaurant outside your city"
    if not restaurant.is_open:
        return "Restaurant closed"
    if set(profile.allergens).intersection(dish.allergens):
        return "Allergen conflict"
    if profile.diet == "jain" and not dish.jain_friendly:
        return "Dish is not Jain-friendly"
    if profile.diet in ("veg", "jain") and dish.veg_type != "veg":
        return "Vegetarian diet conflict"
    if profile.diet == "eggetarian" and dish.veg_type == "nonveg":
        return "Eggetarian diet conflict"
    return None


def item(profile, restaurant, dish):
    return MenuItem(
        dish_id=dish.id,
        name=dish.name,
        price=dish.price,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        allergens=dish.allergens,
        spice_level=dish.spice_level,
        rating=dish.rating,
        eta_minutes=eta(profile, restaurant, dish),
    )


def catalogue(user_id: str, filters: Filters, restaurant_id: str | None = None):
    with Session() as db:
        user = db.get(User, user_id)
        profile = Profile.model_validate(user.profile)
        rules = CartRules.model_validate(user.cart_rules or {})
        query = select(Restaurant, Dish).join(Dish).where(Restaurant.city == profile.city)
        if restaurant_id:
            query = query.where(Restaurant.id == restaurant_id)
        else:
            query = query.where(Restaurant.is_open, Restaurant.rating >= filters.min_rating)
        matches = {}
        for restaurant, dish in db.execute(
            query.order_by(Restaurant.rating.desc(), Dish.rating.desc(), Dish.id)
        ):
            if filters.cuisine.casefold() not in restaurant.cuisine.casefold():
                continue
            if filters.restaurant.casefold() not in restaurant.name.casefold():
                continue
            if restaurant.id not in matches:
                matches[restaurant.id] = RestaurantMatch(
                    restaurant_id=restaurant.id,
                    name=restaurant.name,
                    city=restaurant.city,
                    cuisine=restaurant.cuisine,
                    rating=restaurant.rating,
                    is_open=restaurant.is_open,
                    dishes=[],
                )
            if restriction(profile, restaurant, dish):
                continue
            if filters.veg and dish.veg_type != "veg":
                continue
            if filters.jain and not dish.jain_friendly:
                continue
            if set(filters.exclude_allergens).intersection(dish.allergens):
                continue
            if filters.dish_name.casefold() not in dish.name.casefold():
                continue
            if filters.query.casefold() not in f"{restaurant.name} {dish.name}".casefold():
                continue
            if dish.price > min(
                profile.budget,
                rules.max_total or profile.budget,
                filters.max_price or profile.budget,
            ):
                continue
            if not filters.min_spice <= dish.spice_level <= filters.max_spice:
                continue
            result = item(profile, restaurant, dish)
            if not rules.allows(result, spice=not filters.change_spice):
                continue
            if filters.max_eta_minutes and result.eta_minutes > filters.max_eta_minutes:
                continue
            matches[restaurant.id].dishes.append(result)
        if restaurant_id:
            if restaurant_id not in matches:
                raise HTTPException(404, "Restaurant not found in your city")
            return matches[restaurant_id]
        return SearchResults(restaurants=[m for m in matches.values() if m.dishes][: filters.limit])


def cart(db, user, *, check_open=True):
    profile = Profile.model_validate(user.profile)
    rules = CartRules.model_validate(user.cart_rules or {})
    budget = min(profile.budget, rules.max_total or profile.budget)
    rows = db.execute(
        select(CartItem, Dish, Restaurant)
        .join(Dish, Dish.id == CartItem.dish_id)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(CartItem.user_id == user.id)
        .order_by(Dish.id)
    )
    lines = []
    deliveries = {}
    for entry, dish, restaurant in rows:
        error = restriction(profile, restaurant, dish)
        if error and (check_open or error != "Restaurant closed"):
            raise HTTPException(
                409,
                f"Restaurant closed: {restaurant.name}" if error == "Restaurant closed" else error,
            )
        lines.append(
            Line(
                **item(profile, restaurant, dish).model_dump(),
                restaurant_id=restaurant.id,
                quantity=entry.quantity,
                subtotal=dish.price * entry.quantity,
                shares=[
                    Share(**share, subtotal=share["quantity"] * dish.price)
                    for share in (entry.shares or [{"name": "Host", "quantity": entry.quantity}])
                ],
            )
        )
        line = lines[-1]
        delivery = deliveries.setdefault(
            restaurant.id,
            Delivery(
                restaurant_id=restaurant.id,
                restaurant=restaurant.name,
                eta_minutes=0,
                subtotal=0,
                is_open=restaurant.is_open,
            ),
        )
        delivery.eta_minutes = max(delivery.eta_minutes, line.eta_minutes)
        delivery.subtotal += line.subtotal
    total = sum(line.subtotal for line in lines)
    if total > budget:
        raise HTTPException(409, f"Cart exceeds your ₹{budget} budget")
    if any(not rules.allows(line) for line in lines):
        raise HTTPException(409, "Dish conflicts with the cart's diet, allergens or delivery limit")
    invites = db.scalars(
        select(GroupInvite).where(
            GroupInvite.host_id == user.id, GroupInvite.expires_at > time.time()
        )
    ).all()
    contributors = sorted({s.name for line in lines for s in line.shares if s.name != "Host"})
    single = next(iter(deliveries.values())) if len(deliveries) == 1 else None
    return Cart(
        shared=bool(invites or contributors),
        group_version=(user.cart_rules or {}).get("group_version", 0),
        contributors=contributors,
        restaurant_id=single.restaurant_id if single else None,
        restaurant=single.restaurant if single else None,
        version=user.cart_version,
        items=lines,
        deliveries=list(deliveries.values()),
        total=total,
        rules=rules,
        budget=budget,
        eta_minutes=max((delivery.eta_minutes for delivery in deliveries.values()), default=0),
    )


def view_cart(user_id: str) -> Cart:
    with Session() as db:
        return cart(db, db.get(User, user_id), check_open=False)


def allocate(entry, quantity, name):
    """Keep guest allocations on host edits. Reduce host servings first, then newest guests."""
    previous = entry.quantity if entry else 0
    shares = {s["name"]: s["quantity"] for s in (entry.shares or [])} if entry else {}
    if not shares and previous:
        shares["Host"] = previous
    if quantity > previous:
        shares[name] = shares.get(name, 0) + quantity - previous
    else:
        remove = previous - quantity
        for key in ["Host", *reversed([n for n in shares if n != "Host"])]:
            amount = min(remove, shares.get(key, 0))
            if amount:
                shares[key] -= amount
                remove -= amount
    return [{"name": key, "quantity": count} for key, count in shares.items() if count]


def change_cart(
    user_id: str,
    dish_id: str,
    quantity: int,
    *,
    add=False,
    replace_id=None,
    invite_id=None,
    contributor=None,
    guest_id=None,
    rules: CartRules | None = None,
    change_spice=False,
    session=None,
) -> Cart:
    with write_session() if session is None else nullcontext(session) as db:
        user = db.get(User, user_id, with_for_update=True)
        dish = db.get(Dish, dish_id)
        if not dish:
            raise HTTPException(404, "Unknown dish")
        if invite_id:
            invite = db.get(GroupInvite, invite_id)
            if not invite or invite.host_id != user_id or invite.expires_at <= time.time():
                raise HTTPException(404, "This group order has ended")
            if dish.restaurant_id != invite.restaurant_id:
                raise HTTPException(409, "Choose a dish from the shared restaurant")
            contributor = contributor or "Guest"
            if contributor.casefold() == "host":
                raise HTTPException(409, "Choose a different display name")
            guest = Profile.model_validate(db.get(User, guest_id).profile)
            restaurant = db.get(Restaurant, dish.restaurant_id)
            if restriction(guest, restaurant, dish):
                raise HTTPException(409, "This dish conflicts with your preferences")
            spent = sum(
                s.subtotal
                for line in cart(db, user).items
                for s in line.shares
                if s.name == contributor
            )
            if spent + dish.price * quantity > guest.budget:
                raise HTTPException(409, "Your share exceeds your budget")
        if replace_id and replace_id != dish_id:
            old = db.get(CartItem, (user_id, replace_id))
            if not old:
                raise HTTPException(404, "Item to replace is not in your cart")
            db.delete(old)
        entry = db.get(CartItem, (user_id, dish_id))
        if entry and add:
            quantity += entry.quantity
        if not 0 <= quantity <= 100:
            raise HTTPException(422, "Quantity must be between 0 and 100")
        if quantity:
            shares = allocate(entry, quantity, contributor or "Host")
            db.merge(CartItem(user_id=user_id, dish_id=dish_id, quantity=quantity, shares=shares))
        elif entry:
            db.delete(entry)
        user.cart_version += 1
        db.flush()
        if rules or invite_id:
            current_rules = CartRules.model_validate(user.cart_rules or {})
            if change_spice and replace_id and rules:
                current_rules.min_spice, current_rules.max_spice = 0, 5
            previous_group = (user.cart_rules or {}).get("group_version", 0)
            user.cart_rules = current_rules.tighten(rules or CartRules()).model_dump()
            user.cart_rules["group_version"] = user.cart_version if invite_id else previous_group
        # A failed check rolls back the entire mutation, including a swap.
        current = cart(db, user, check_open=bool(quantity))
        if not current.items:
            user.cart_rules = None
            current = cart(db, user)
            db.execute(delete(GroupInvite).where(GroupInvite.host_id == user_id))
        else:
            db.execute(
                delete(GroupInvite).where(
                    GroupInvite.host_id == user_id,
                    GroupInvite.restaurant_id.not_in(d.restaurant_id for d in current.deliveries),
                )
            )
            if current.shared and not current.contributors:
                current = cart(db, user, check_open=bool(quantity))
        return current


class CartAddition(BaseModel):
    dish_id: str
    quantity: int = Field(ge=1, le=100, strict=True)


def add_bundle(user_id: str, items: list[CartAddition], rules: CartRules, expected_version: int):
    with write_session() as db:
        user = db.get(User, user_id, with_for_update=True)
        if user.cart_version != expected_version:
            raise HTTPException(409, "Your cart changed. Ask for the dishes again.")
        for line in items:
            current = change_cart(
                user_id, line.dish_id, line.quantity, add=True, rules=rules, session=db
            )
        return current


def preview_order(user_id: str) -> Checkout:
    with write_session() as db:
        user = db.get(User, user_id, with_for_update=True)
        current = cart(db, user)
        if not current.items:
            raise HTTPException(409, "Cart is empty")
        preview = Preview(
            id=secrets.token_urlsafe(24),
            user_id=user_id,
            cart_version=user.cart_version,
            total=current.total,
            expires_at=int(time.time()) + 300,
        )
        db.add(preview)
        return Checkout(
            cart=current,
            confirmation_id=preview.id,
            expires_at=preview.expires_at,
            requires_second_confirmation=current.total > 2000,
        )


def receipt(order):
    elapsed = int(time.time()) - order.placed_at
    status = "CANCELLED" if order.cancelled else STAGES[min(4, max(0, elapsed // 15))]
    current = Cart.model_validate(order.snapshot)
    if not current.deliveries and current.restaurant_id and current.restaurant:
        current.deliveries = [
            Delivery(
                restaurant_id=current.restaurant_id,
                restaurant=current.restaurant,
                eta_minutes=current.eta_minutes,
                subtotal=current.total,
            )
        ]
        for line in current.items:
            line.restaurant_id = current.restaurant_id
    return Receipt(order_id=order.id, status=status, cart=current, placed_at=order.placed_at)


def place_order(user_id: str, confirmation_id: str, confirm_large_order: bool = False) -> Receipt:
    with write_session() as db:
        user = db.get(User, user_id, with_for_update=True)
        preview = db.get(Preview, confirmation_id, with_for_update=True)
        if (
            not preview
            or preview.user_id != user_id
            or preview.consumed
            or preview.cart_version != user.cart_version
            or preview.expires_at <= time.time()
        ):
            raise HTTPException(409, "Invalid or expired confirmation. Preview the cart again.")
        current = cart(db, user)
        if not current.items or current.total != preview.total:
            raise HTTPException(409, "Cart changed. Preview again.")
        if current.total > 2000 and not confirm_large_order:
            raise HTTPException(409, "Order above ₹2,000. Ask for a second confirmation.")
        preview.consumed = True
        order = Order(
            user_id=user_id,
            preview_id=preview.id,
            snapshot=current.model_dump(),
            placed_at=int(time.time()),
        )
        db.add(order)
        db.execute(delete(CartItem).where(CartItem.user_id == user_id))
        user.cart_rules = None
        db.execute(delete(GroupInvite).where(GroupInvite.host_id == user_id))
        user.cart_version += 1
        db.flush()
        return receipt(order)


def get_order(user_id: str, order_id: str, *, cancel=False) -> Receipt:
    with write_session() if cancel else Session() as db:
        order = db.scalar(
            select(Order).where(Order.id == order_id, Order.user_id == user_id).with_for_update()
        )
        if not order:
            raise HTTPException(404, "Order not found")
        if cancel:
            if receipt(order).status in ("OUT_FOR_DELIVERY", "DELIVERED"):
                raise HTTPException(409, "Order is already out for delivery or delivered")
            order.cancelled = True
        return receipt(order)
