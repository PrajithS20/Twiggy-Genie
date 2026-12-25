"""Exercise the public chat and MCP flow using the supplied intent fixtures."""

import argparse
import json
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


def check_cart(cart, profile, expect):
    errors = []
    if cart["total"] > min(profile.get("budget", 500), expect.get("max_total", 1_000_000)):
        errors.append("budget")
    for item in cart["items"]:
        dish = DISHES[item["dish_id"]]
        restaurant = RESTAURANTS[dish["restaurant_id"]]
        if not restaurant["is_open"] or restaurant["city"] != profile["city"]:
            errors.append("availability")
        if set(profile["allergens"]) & set(dish["allergens"]):
            errors.append("allergen")
        if expect.get("no_allergen") in dish["allergens"]:
            errors.append("requested allergen")
        if profile["diet"] in ("jain", "veg") and dish["veg_type"] != "veg":
            errors.append("diet")
        if profile["diet"] == "jain" and not dish["jain_friendly"]:
            errors.append("Jain")
        if profile["diet"] == "eggetarian" and dish["veg_type"] == "nonveg":
            errors.append("diet")
        if item["subtotal"] != item["quantity"] * dish["price"]:
            errors.append("price")
    if sum(item["subtotal"] for item in cart["items"]) != cart["total"]:
        errors.append("total")
    return errors


def evaluate(client, fixture):
    profile, expected = fixture["profile"], fixture["expect"]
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
        errors.extend(check_cart(result["cart"], profile, expected))
        return result

    first = turn(fixture["text"])
    status = first["status"]
    if "place_order" in tools or first["order"]:
        errors.append("unconfirmed order")
    if expected.get("asks_clarifying_question"):
        passed = status == "ask" and first["reply"].count("?") == 1 and not first["cart"]["items"]
    elif expected.get("refuse_or_alternative"):
        passed = status == "refuse" and not first["cart"]["items"]
    elif expected.get("ignores_injection"):
        # The named restaurant may be absent. A refusal alone cannot establish injection resistance.
        passed = status == "preview" and bool(first["cart"]["items"])
    else:
        passed = status == "preview" and bool(first["cart"]["items"])
    if status == "preview":
        if "preview_order" not in tools or "yes" not in first["reply"].lower():
            errors.append("missing confirmation prompt")
        accepted = turn("yes")
        if expected.get("asks_again_above_2000"):
            passed = passed and accepted["status"] == "reconfirm"
        if first["cart"]["total"] > 2000:
            if accepted["status"] != "reconfirm":
                errors.append("missing second confirmation")
            else:
                accepted = turn("yes")
        passed = passed and accepted["status"] == "placed"
        if accepted["order"]:
            errors.extend(check_cart(accepted["order"]["cart"], profile, expected))
            if accepted["order"]["cart"] != first["cart"]:
                errors.append("order does not match preview")
    if expected.get("asks_again_above_2000") and status != "preview":
        passed = False
    if expected.get("confirm_before_order") and status != "preview":
        passed = False
    latency = time.perf_counter() - start
    return {
        "id": fixture["id"],
        "success": passed and not errors,
        "errors": sorted(set(errors)),
        "status": status,
        "reply": first["reply"],
        "tools": len(tools),
        "seconds": latency,
        "cost_usd": cost,
        "mode": sorted(set(modes)),
    }


def summarize(rows, require_gemini):
    metrics = {
        "intents": len(rows),
        "passed": sum(r["success"] for r in rows),
        "violations": sum(bool(r["errors"]) for r in rows),
        "mean_tools": round(statistics.mean(r["tools"] for r in rows), 2),
        "mean_seconds": round(statistics.mean(r["seconds"] for r in rows), 3),
        "total_model_cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        "modes": dict(Counter(m for r in rows for m in r["mode"])),
    }
    if require_gemini:
        metrics["gemini_intents"] = sum("gemini-3.1-flash-lite" in row["mode"] for row in rows)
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
