from scripts.evaluate import (
    DISHES,
    INTENTS,
    RESTAURANTS,
    check_cart,
    expected_eta,
    feasible_dishes,
    requested_items,
)


def test_catalogue_feasibility_distinguishes_unavailable_requests():
    for fixture in INTENTS:
        if fixture["id"] in (5, 6, 15, 20, 29, 34, 8, 13, 36):
            eligible = feasible_dishes(
                fixture["profile"], fixture["expect"], requested_items(fixture["text"])
            )
            assert bool(eligible) == (fixture["id"] in (8, 13, 36))


def test_wrong_dish_quantity_spice_and_eta_are_detected():
    fixture = INTENTS[0]
    profile = fixture["profile"]
    dish = DISHES["D0005"]
    restaurant = RESTAURANTS[dish["restaurant_id"]]
    eta = expected_eta(profile["city"], restaurant, dish)
    line = {
        "dish_id": dish["id"],
        "name": dish["name"],
        "price": dish["price"],
        "quantity": 2,
        "subtotal": 2 * dish["price"],
        "spice_level": dish["spice_level"],
        "eta_minutes": eta,
    }
    cart = {
        "restaurant_id": restaurant["id"],
        "items": [line],
        "total": line["subtotal"],
        "eta_minutes": eta,
    }
    errors = check_cart(cart, profile, fixture["expect"], requested_items(fixture["text"]))
    assert {"quantity", "spice", "delivery ETA", "budget"} <= set(errors)
    errors = check_cart(cart, profile, {}, requested_items("chicken biryani for two"))
    assert "wrong dish" in errors
    assert "quantity" not in errors
