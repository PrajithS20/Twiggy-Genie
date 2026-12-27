"""Derive preferences from the user's own recent, non-cancelled orders."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import median

from sqlalchemy import select

from .db import Order, Session, User

IST = timezone(timedelta(hours=5, minutes=30))


def meal(timestamp=None):
    hour = (datetime.fromtimestamp(timestamp, IST) if timestamp else datetime.now(IST)).hour
    return (
        "Breakfast" if hour < 11 else "Lunch" if hour < 16 else "Evening" if hour < 19 else "Dinner"
    )


def history(user_id):
    with Session() as db:
        if not db.get(User, user_id).profile.get("memory", True):
            return []
        return list(
            db.scalars(
                select(Order)
                .where(Order.user_id == user_id, ~Order.cancelled)
                .order_by(Order.placed_at.desc(), Order.id.desc())
                .limit(50)
            )
        )


def preferences(user_id):
    orders = history(user_id)
    if not orders:
        return {"count": 0}
    dishes = Counter(d["name"] for order in orders for d in order.snapshot["items"])
    restaurants = Counter(o.snapshot["restaurant"] for o in orders)
    times = Counter(meal(o.placed_at) for o in orders)
    recent = next((o for o in orders if meal(o.placed_at) == meal()), orders[0])
    return {
        "count": len(orders),
        "dishes": dishes.most_common(3),
        "restaurants": restaurants.most_common(3),
        "spice": median(d["spice_level"] for o in orders for d in o.snapshot["items"]),
        "spend": median(o.snapshot["total"] for o in orders),
        "times": times.most_common(),
        "suggestion": recent.snapshot["items"][0]["name"],
        "occasion": meal(recent.placed_at),
    }


def usual(user_id, restaurant):
    orders = history(user_id)
    if restaurant:
        orders = [o for o in orders if restaurant in o.snapshot["restaurant"].casefold()]
        if len({o.snapshot["restaurant_id"] for o in orders}) > 1:
            return None
    if not orders:
        return None
    signatures = [
        tuple((d["dish_id"], d["quantity"]) for d in order.snapshot["items"]) for order in orders
    ]
    return orders[signatures.index(Counter(signatures).most_common(1)[0][0])]
