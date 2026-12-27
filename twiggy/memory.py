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
    restaurants = Counter(name for order in orders for _, name in restaurants_in(order.snapshot))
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


def restaurants_in(snapshot):
    if snapshot.get("deliveries"):
        return [(d["restaurant_id"], d["restaurant"]) for d in snapshot["deliveries"]]
    if snapshot.get("restaurant"):
        return [(snapshot["restaurant_id"], snapshot["restaurant"])]
    return []


def usual(user_id, restaurant):
    snapshots = [order.snapshot for order in history(user_id)]
    if restaurant:
        matching = {
            key
            for snapshot in snapshots
            for key, name in restaurants_in(snapshot)
            if restaurant in name.casefold()
        }
        if len(matching) != 1:
            return None
        carts = [
            [
                d
                for d in snapshot["items"]
                if (d.get("restaurant_id") or snapshot["restaurant_id"]) in matching
            ]
            for snapshot in snapshots
        ]
    else:
        carts = [snapshot["items"] for snapshot in snapshots]
    carts = [lines for lines in carts if lines]
    if not carts:
        return None
    signatures = [tuple((d["dish_id"], d["quantity"]) for d in lines) for lines in carts]
    return carts[signatures.index(Counter(signatures).most_common(1)[0][0])]
