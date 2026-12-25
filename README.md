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
