# Twiggy Genie

India AI Open · AI Engineer · Build

## Local setup

Use Python 3.12 and uv. The default local database is SQLite. For PostgreSQL, set
`DATABASE_URL` to a PostgreSQL connection string before running the migration.

```sh
uv sync --locked
uv run alembic upgrade head
uv run python -m twiggy.db
uv run uvicorn twiggy.main:app --port 8000
```

The seed uses the original dataset IDs. Run `uv run pytest` for local checks.
The API documentation is at `/docs`.

## Test identity

Each request creates a fresh account with a 24-hour token. Use the returned
`token` as `Authorization: Bearer <token>` on authenticated requests.

```sh
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Supported diets are `veg`, `jain`, `eggetarian`, and `nonveg`.
The profile accepts an address and optional latitude and longitude together.

## Run the MCP check

With the local server running, run `uv run python scripts/check_mcp.py`.
To check a deployment, pass its base URL as the first argument. The script creates
a fresh evaluator account, checks an allergen rejection and places and cancels
one simulated order. It uses the official MCP client over Streamable HTTP.

For MCP Inspector, select Streamable HTTP, use `http://127.0.0.1:8000/mcp`
and send the bearer token from the test identity request above. On a deployment,
set `PUBLIC_URL` to its HTTPS origin without a trailing slash. Render's
`RENDER_EXTERNAL_URL` is also supported.

| Tool | Example arguments |
| --- | --- |
| `search_restaurants` | `{"query":"Mysore Masala Dosa","max_price":350,"max_eta_minutes":30}` |
| `get_menu` | `{"restaurant_id":"R001"}` |
| `add_to_cart` | `{"dish_id":"D0001","quantity":1}` |
| `view_cart` | `{}` |
| `preview_order` | `{}` |
| `place_order` | `{"confirmation_id":"<id from preview>"}` |
| `track_order` | `{"order_id":"<id from placement>"}` |
| `cancel_order` | `{"order_id":"<id from placement>"}` |

The additional `update_cart` tool sets an exact quantity. Use zero to remove a
dish or supply `replace_id` for a swap. Display the preview and wait for approval
before placing an order. For totals above ₹2,000, get a second approval and
include `"confirm_large_order":true`. The confirmation expires in five minutes.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the safety rules, ETA assumptions and
order simulator. The automated backend checks cover the API and MCP protocol.
The Genie agent and the sample-intent evaluation are pending.
