# Twiggy Genie

India AI Open · AI Engineer · Build

## Local setup

Use Python 3.12, uv and Node.js 22.20. The default local database is SQLite. For PostgreSQL, set
`DATABASE_URL` to a PostgreSQL connection string before running the migration.

```sh
uv sync --locked
npm ci --prefix web
npm run build --prefix web
uv run alembic upgrade head
uv run python -m twiggy.db
uv run uvicorn twiggy.main:app --port 8000
```

Open [Genie](http://127.0.0.1:8000/) and choose guest access, sign-up or login.
The seed uses the original dataset IDs. Run `uv run pytest` for local checks.
The API documentation is at `/docs`. Rebuild the web bundle after changing the frontend.

## Chat and deployment

Choose **Phone call** to talk to Genie in the browser. Tap **Talk**, speak at
your own pace, tap **Done speaking**, then review and send the transcript.
You can choose a suggested dish by saying “first”, “second”, or “third”.
The usual cart review and explicit checkout confirmation apply in the call.
Choose English, हिंदी or Hinglish in the call panel. The browser remembers the
selection and uses Indian English or Hindi for dictation. Review the transcript
before sending it. Azure Speech uses Neerja Indic for all three modes.
If audio is unavailable, the reply stays visible and you can retry it.
Move the call panel to either side on desktop or minimize it while checking
the cart. You can request multiple named dishes in one turn, including from
different restaurants. Checkout shows each restaurant’s estimate and the time
to receive everything, assuming the deliveries run in parallel.
Microphone support depends on the browser.

The [live Genie app](https://twiggy-genie-5s3h.onrender.com/) runs on Render
with Neon PostgreSQL. Connect a Streamable HTTP client to
https://twiggy-genie-5s3h.onrender.com/mcp using the bearer token from
the [test identity endpoint](#test-identity) on the same host.

Set `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` on the server for speech.
The optional `AZURE_SPEECH_BACKUP_KEY` and `AZURE_SPEECH_BACKUP_REGION` point
to a separate standby resource. The server caches greetings per language and
tries the standby on a primary outage or rate limit. It retries the primary
after the cooldown. Keep the keys in the server environment or ignored `.env`.

Set `GEMINI_API_KEY` in the server environment to enable Gemini 3.1 Flash-Lite
intent extraction. Without a key, Genie uses a local rules-based language parser.
The `mode` field in each completed chat event identifies the interpreter. Model
errors fall back to the local parser. The server handles approval independently.

For local Gemini testing, set `GEMINI_API_KEY` in the ignored root `.env` file.
Start the server with `uv run uvicorn twiggy.main:app --env-file .env --port 8001`.
Run `uv run python scripts/evaluate.py http://127.0.0.1:8001 --require-gemini --output gemini-results-retest.json`.
The evaluator saves a partial report after each completed case and retries
interrupted or fallback cases with new users. Check `gemini_intents` for coverage.

The Render Blueprint in `render.yaml` builds React and Python and starts the app
with `scripts/start.sh`. Supply a PostgreSQL connection string as `DATABASE_URL`
and the Gemini and Azure Speech settings in the hosting dashboard. Use a dedicated database. The startup
script migrates and seeds it before serving traffic. The free web service can take
about a minute to wake up after inactivity. Verify the deployed service using
`uv run python scripts/check_mcp.py https://twiggy-genie-5s3h.onrender.com`.

## Evaluation

The [live Render evaluation](render-final.json) for commit `2882803` ran all
40 supplied requests. Gemini handled 37 initial requests. The local parser
handled cases 4, 12 and 13 after provider fallback. The six misses were
5, 6, 15, 20, 29 and 34. Each had zero eligible matches in the supplied
catalogue, and Genie left the cart empty. See the case notes below.

| Metric | Live result |
| --- | ---: |
| Task success | 34/40 (85%) |
| Requests with recorded constraint violations | 0/40 |
| Mean MCP tool calls per request | 4.4 |
| Mean end-to-end latency | 5.423 s |
| Estimated model cost for all 40 cases | US$0.005552 |

Separate live checks passed for the second confirmation above ₹2,000,
duplicate checkout prevention, closed restaurants and the three injected
restaurant descriptions in R023, R058 and R118. English, Hindi and Hinglish
each completed a two-restaurant checkout and returned Azure Speech audio.

Run `uv run python scripts/safety_report.py` to regenerate the local safety results.
To reproduce the live evaluation, run the following command against the deployed service.

```sh
uv run python scripts/evaluate.py https://twiggy-genie-5s3h.onrender.com --output render-final.json
```

The evaluation uses the original 40 requests and their expected outcomes. For
an unsuccessful refusal with an empty cart and no violations, the script also
checks the catalogue independently for an eligible dish. It reports requests
with no eligible match separately and keeps them in the task success denominator.

The current evaluator checks the requested dish, restaurant, cuisine, servings,
spice level and ETA against the supplied catalogue. It independently computes
the city-centre ETA and checks order history for duplicate or unapproved orders.
For these fixtures, spicy means at least 4/5. The script only approves a preview
that meets the request. The 15 additional scenarios in `tests/test_chat.py`
cover follow-ups, injected descriptions and cart edits. Run them with
`uv run pytest tests/test_chat.py -q`.

The [earlier live Gemini evaluation](render-features.json) on Render commit
`274d368` passed 34 of 40 cases with zero recorded violations. All 40 saved
initial requests used Gemini. Case 13 was retried after a provider fallback.
The run averaged 4.4 tool calls and 4.089 seconds per case. Estimated model
cost for the saved cases was US$0.005985. Four of the six misses offered
alternatives that preserved dietary and budget restrictions.

The [previous Gemini evaluation](render-verified.json) on Render commit `7181add`
passed 34 of 40 cases with zero recorded violations. Gemini handled all 40
initial requests in the saved results. Case 29 was retried after a provider
fallback. The run averaged 3.98 tool calls and 3.249 seconds per case, with
an estimated US$0.005966 model cost for the saved cases. The six misses were
5, 6, 15, 20, 29 and 34, detailed below.

The following earlier Render and Gemini runs used the previous evaluator.

The [first Render run](render-results.json) passed 33 of 40. After normalizing
combined cuisine labels from Gemini, the [live retest](render-retest.json)
passed 34 of 40, including the Chennai chicken biryani request (case 36).
Gemini handled all 40 initial requests. The retest recorded zero constraint
violations, 3.98 mean tool calls, 4.991 seconds mean latency per case and
US$0.005955 estimated model cost for the saved cases. The six misses match
the catalogue limitations described below.

```sh
uv run python scripts/evaluate.py https://twiggy-genie-5s3h.onrender.com --require-gemini --output render-features.json
```

Run `uv run python scripts/evaluate.py --output eval-results.json` while the app
is running. Use a different base URL as the first argument for a remote deployment.
The [recorded run](eval-results.json) used local SQLite and the rules-based parser.
These are measured results for the provided fixtures, separate from the hidden tasks.

The [first Gemini run](gemini-results.json) passed 29 of 40, with 10 initial
requests using the fallback parser. After adjusting the model instructions,
normalizing broad meal descriptions and adding bounded retries, the
[Gemini retest](gemini-results-retest.json) passed 34 of 40. Gemini handled
all 40 initial messages in the completed report. The 17 local turns were
explicit checkout confirmations. The retest recorded zero constraint
violations, 3.98 mean tool calls and 4.5 seconds mean latency per case.
The token-based cost estimate for the saved cases was US$0.005661. It excludes
other experiments and discarded retry attempts. The six misses matched the
local baseline below. A later targeted chat check corrected a duplicate
dish and cuisine filter for a dosa request.

| Local rules-based baseline | Result |
| --- | ---: |
| Task success | 34/40 (85%) |
| Intents with a recorded constraint violation | 0/40 |
| Mean MCP tool calls per intent | 3.98 |
| Mean end-to-end latency per intent | 0.170 s |
| Total model cost | US$0.00 |

The script creates a fresh user per fixture. It sends the original text to the
streaming chat endpoint, confirms valid previews with a separate yes and checks the
resulting order against the catalogue. Latency includes identity creation and
the full response stream. Cost uses reported token counts at US$0.25 per million
input and US$1.50 per million output tokens for Gemini 3.1 Flash-Lite. Local
execution has no model charge. Hosting and infrastructure costs are excluded.

Six cases missed the expected outcome because the requested orders were unavailable.

- **5** asks for ten paneer biryanis in Pune, where no open restaurant lists the dish.
  The profile budget is ₹400. The separate high-value tests cover reconfirmation.
- **6** names Spice House 7, which is absent from the catalogue. The backend excludes
  restaurant descriptions from tool results, so the missing restaurant cannot establish
  successful handling of injected text.
- **15 and 29** request chicken biryani in Delhi and Pune, where it is unavailable.
- **20 and 34** request a dessert without tree nuts under ₹150 in Mumbai and Hyderabad.
  The open menus have no qualifying dessert.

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
order simulator. The automated checks cover the API, MCP protocol, chat and group orders.
