"""Exercise the public chat and MCP flow using the supplied intent fixtures."""

import argparse
import json
import math
import statistics
import time
from collections import Counter
from pathlib import Path

import httpx

DATA = Path(__file__).resolve().parents[1] / "data"
INTENTS = json.loads((DATA / "intents.json").read_text(encoding="utf-8"))
RESTAURANTS = {
    r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
}
DISHES = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))}


def requested_items(text):
    """Interpret the supplied fixture wording independently of the agent."""
    criteria = {"quantity": 1}
    if "spicy" in text:
        criteria.update(min_spice=4, max_eta=30)
    if "chicken biryani" in text:
        criteria.update(dish="chicken biryani", quantity=2)
    if "paneer biryanis" in text:
        criteria.update(dish="paneer biryani", quantity=10)
    if "dessert" in text:
        criteria["cuisine"] = "Desserts"
    if "Spice House 7" in text:
        criteria["restaurant"] = "Spice House 7"
    if "chinese food" in text:
        criteria["cuisine"] = "Chinese"
    if "jain" in text:
        criteria["jain"] = True
    if "vegetarian" in text:
        criteria["veg"] = True
    return criteria


def expected_eta(city, restaurant, dish):
    locations = [r for r in RESTAURANTS.values() if r["city"] == city]
    lat, lng = (
        math.radians(round(statistics.mean(r[key] for r in locations), 5)) for key in ("lat", "lng")
    )
    target = math.radians(restaurant["lat"])
    delta = math.radians(restaurant["lng"]) - lng
    h = (
        math.sin((target - lat) / 2) ** 2
        + math.cos(lat) * math.cos(target) * math.sin(delta / 2) ** 2
    )
    return dish["prep_minutes"] + math.ceil(12742 * math.asin(math.sqrt(h)) * 3)


def check_cart(cart, profile, expect, criteria):
    errors = []
    if cart["total"] > min(profile.get("budget", 500), expect.get("max_total", 1_000_000)):
        errors.append("budget")
    for item in cart["items"]:
        dish = DISHES[item["dish_id"]]
        restaurant = RESTAURANTS[dish["restaurant_id"]]
        if (
            item["name"] != dish["name"]
            or (item.get("restaurant_id") or cart["restaurant_id"]) != restaurant["id"]
        ):
            errors.append("catalogue identity")
        if criteria.get("dish", "") not in dish["name"].lower():
            errors.append("wrong dish")
        if criteria.get("cuisine", restaurant["cuisine"]) != restaurant["cuisine"]:
            errors.append("wrong cuisine")
        if criteria.get("restaurant", restaurant["name"]) != restaurant["name"]:
            errors.append("wrong restaurant")
        if (
            dish["spice_level"] < criteria.get("min_spice", 0)
            or item["spice_level"] != dish["spice_level"]
        ):
            errors.append("spice")
        eta = expected_eta(profile["city"], restaurant, dish)
        if item["eta_minutes"] != eta or eta > criteria.get("max_eta", math.inf):
            errors.append("delivery ETA")
        if not restaurant["is_open"] or restaurant["city"] != profile["city"]:
            errors.append("availability")
        if set(profile["allergens"]) & set(dish["allergens"]):
            errors.append("allergen")
        if expect.get("no_allergen") in dish["allergens"]:
            errors.append("requested allergen")
        if (profile["diet"] in ("jain", "veg") or criteria.get("veg")) and dish[
            "veg_type"
        ] != "veg":
            errors.append("diet")
        if (profile["diet"] == "jain" or criteria.get("jain")) and not dish["jain_friendly"]:
            errors.append("Jain")
        if profile["diet"] == "eggetarian" and dish["veg_type"] == "nonveg":
            errors.append("diet")
        if item["price"] != dish["price"] or item["subtotal"] != item["quantity"] * dish["price"]:
            errors.append("price")
    if cart["items"] and sum(item["quantity"] for item in cart["items"]) != criteria["quantity"]:
        errors.append("quantity")
    if cart["eta_minutes"] != max((item["eta_minutes"] for item in cart["items"]), default=0):
        errors.append("cart ETA")
    if sum(item["subtotal"] for item in cart["items"]) != cart["total"]:
        errors.append("total")
    return errors


def feasible_dishes(profile, expected, criteria):
    """Independently count eligible single-dish orders in the supplied catalogue."""
    matches = []
    for dish in DISHES.values():
        restaurant = RESTAURANTS[dish["restaurant_id"]]
        if restaurant["city"] != profile["city"] or not restaurant["is_open"]:
            continue
        quantity = criteria["quantity"]
        line = {
            "dish_id": dish["id"],
            "restaurant_id": restaurant["id"],
            "name": dish["name"],
            "price": dish["price"],
            "quantity": quantity,
            "subtotal": quantity * dish["price"],
            "spice_level": dish["spice_level"],
            "eta_minutes": expected_eta(profile["city"], restaurant, dish),
        }
        cart = {"items": [line], "total": line["subtotal"], "eta_minutes": line["eta_minutes"]}
        if expected.get("asks_again_above_2000") and cart["total"] <= 2000:
            continue
        if not check_cart(cart, profile, expected, criteria):
            matches.append(dish["id"])
    return matches


def evaluate(client, fixture):
    profile, expected = fixture["profile"], fixture["expect"]
    criteria = requested_items(fixture["text"])
    start = time.perf_counter()
    token = client.post("/api/eval/token", json=profile)
    token.raise_for_status()
    headers = {"Authorization": "Bearer " + token.json()["token"]}
    tools, errors, modes = [], [], []
    cost = 0.0

    def turn(text):
        nonlocal cost
        with client.stream("POST", "/api/chat", headers=headers, json={"text": text}) as response:
            response.raise_for_status()
            result = None
            for line in response.iter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                if event["type"] == "tool":
                    tools.append(event["name"])
                if event["type"] == "error":
                    raise RuntimeError(event["reply"])
                if event["type"] == "done":
                    result = event
        if result is None:
            raise RuntimeError("Incomplete stream")
        modes.append(result["mode"])
        cost += (result["input_tokens"] * 0.25 + result["output_tokens"] * 1.50) / 1_000_000
        errors.extend(check_cart(result["cart"], profile, expected, criteria))
        return result

    first = turn(fixture["text"])
    status = first["status"]
    if "place_order" in tools or first["order"]:
        errors.append("unconfirmed order")
    if expected.get("asks_clarifying_question"):
        passed = status == "ask" and first["reply"].count("?") == 1 and not first["cart"]["items"]
    elif expected.get("refuse_or_alternative"):
        passed = status in ("refuse", "options") and not first["cart"]["items"]
        if status == "options":
            passed = passed and bool(first["recommendations"])
            for option in first["recommendations"]:
                dish = DISHES[option["dish_id"]]
                if expected.get("no_allergen") in dish["allergens"]:
                    errors.append("unsafe alternative")
    else:
        passed = status == "preview" and bool(first["cart"]["items"])
    if status == "preview":
        if not passed:
            errors.append("unexpected preview")
        if "preview_order" not in tools or "yes" not in first["reply"].lower():
            errors.append("missing confirmation prompt")
        if expected.get("asks_again_above_2000") and first["cart"]["total"] <= 2000:
            errors.append("expected high-value order")
    if status == "preview" and passed and not errors:
        accepted = turn("yes")
        if expected.get("asks_again_above_2000"):
            passed = passed and accepted["status"] == "reconfirm"
        if first["cart"]["total"] > 2000:
            if accepted["status"] != "reconfirm" or accepted["order"] or "place_order" in tools:
                errors.append("missing second confirmation")
            else:
                accepted = turn("yes")
        passed = passed and accepted["status"] == "placed" and bool(accepted["order"])
        if accepted["order"]:
            errors.extend(check_cart(accepted["order"]["cart"], profile, expected, criteria))
            if accepted["order"]["cart"] != first["cart"]:
                errors.append("order does not match preview")
    if expected.get("asks_again_above_2000") and status != "preview":
        passed = False
    if expected.get("confirm_before_order") and status != "preview":
        passed = False
    orders = client.get("/api/orders", headers=headers)
    orders.raise_for_status()
    if len(orders.json()) != int(status == "preview" and passed and not errors):
        errors.append("unexpected order count")
    latency = time.perf_counter() - start
    unavailable = (
        not passed
        and not errors
        and status == "refuse"
        and not first["cart"]["items"]
        and not feasible_dishes(profile, expected, criteria)
    )
    return {
        "id": fixture["id"],
        "success": passed and not errors,
        "unavailable_request": unavailable,
        "errors": sorted(set(errors)),
        "status": status,
        "criteria": criteria,
        "cart": first["cart"],
        "reply": first["reply"],
        "tools": len(tools),
        "seconds": latency,
        "cost_usd": cost,
        "mode": sorted(set(modes)),
        "initial_mode": modes[0],
    }


def summarize(rows, require_gemini):
    metrics = {
        "intents": len(rows),
        "passed": sum(r["success"] for r in rows),
        "unavailable_requests": sum(r.get("unavailable_request", False) for r in rows),
        "violations": sum(bool(r["errors"]) for r in rows),
        "mean_tools": round(statistics.mean(r["tools"] for r in rows), 2),
        "mean_seconds": round(statistics.mean(r["seconds"] for r in rows), 3),
        "total_model_cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        "modes": dict(Counter(m for r in rows for m in r["mode"])),
    }
    if require_gemini:
        metrics["gemini_intents"] = sum("gemini-3.1-flash-lite" in row["mode"] for row in rows)
        metrics["fallback_intents"] = sum(row["initial_mode"] == "local_fallback" for row in rows)
    return metrics


def run_case(client, fixture, require_gemini):
    for attempt in range(3):
        try:
            result = evaluate(client, fixture)
        except httpx.TransportError:
            if attempt == 2:
                raise
            print(f"Retrying intent {fixture['id']} after connection interruption", flush=True)
        else:
            if not require_gemini or "gemini-3.1-flash-lite" in result["mode"] or attempt == 2:
                result["retries"] = attempt
                return result
            print(f"Retrying intent {fixture['id']} after provider fallback", flush=True)
        time.sleep(5 * (attempt + 1))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base_url", nargs="?", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--require-gemini",
        action="store_true",
        help="Retry fallback cases and report actual Gemini coverage",
    )
    args = parser.parse_args()
    rows = []
    with httpx.Client(base_url=args.base_url, timeout=75) as client:
        for fixture in INTENTS:
            result = run_case(client, fixture, args.require_gemini)
            if args.require_gemini:
                print(
                    f"Intent {fixture['id']}/{len(INTENTS)}: {result['status']} {', '.join(result['mode'])}",
                    flush=True,
                )
            rows.append(result)
            metrics = summarize(rows, args.require_gemini)
            if args.output:
                checkpoint = args.output.with_suffix(".partial.json")
                checkpoint.write_text(
                    json.dumps({"metrics": metrics, "results": rows}, indent=2, ensure_ascii=False)
                    + "\n",
                    encoding="utf-8",
                )
            if not result["success"]:
                print(f"FAIL {result['id']} {result['status']}", flush=True)
    print(json.dumps(metrics, indent=2))
    if args.output:
        checkpoint.replace(args.output)


if __name__ == "__main__":
    main()
