#!/bin/sh
set -eu
: "${DATABASE_URL:?Set DATABASE_URL to the PostgreSQL connection string}"
.venv/bin/alembic upgrade head
.venv/bin/python -m twiggy.db
exec .venv/bin/uvicorn twiggy.main:app --host 0.0.0.0 --port "${PORT:-8000}"
