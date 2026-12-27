# Twiggy Genie

**[Try Genie on Render](https://twiggy-genie-5s3h.onrender.com/) · [Architecture](ARCHITECTURE.md) · [MCP quickstart](#mcp-quickstart) · [Evaluation](#evaluation)**

Twiggy Genie takes a food order by text or voice, finds dishes that fit the customer's constraints and shows the full cart before checkout. An external AI assistant can use the same ordering tools over MCP. Every order is simulated.

The [India AI Open dataset](data/README.md) covers **120 restaurants and 3,000 dishes** across Bengaluru, Chennai, Delhi, Hyderabad, Mumbai and Pune.

## Try a complete order

**Test login** — Select **Try as guest** and **Continue to Genie**. Each guest gets a fresh account with a 24-hour token. No shared password is required. To try returning-user features, choose **Sign up** with an email, address and password, then use **Log in** with those credentials.

1. Keep the guest defaults of Bengaluru, vegetarian and ₹500.
2. Send **Order one Mysore Masala Dosa under 350 rupees**. Open the tool trace and compare the dish cards with the cart. The live demo returned a ₹272 regular dosa with a 19-minute estimate.
3. Send **yes** after reviewing the preview. Watch the cart clear and the order advance in chat. To try cancellation, use **Cancel order** before dispatch.
4. For a separate voice demo, choose **Phone call** and select English, Hindi or Hinglish. Tap **Talk**, say **Mujhe ek masala dosa chahiye**, then **Done speaking**. Review the transcript and send it. Use a browser with speech recognition and allow microphone access.

Render's free instance can take about a minute to wake after inactivity. The [health endpoint](https://twiggy-genie-5s3h.onrender.com/health) checks service availability.

## Feature status

| Area | Live behavior | Verification |
| --- | --- | --- |
| M1 · Accounts | Guest, sign-up, login, address, location, diet, allergens and default budget. Carts and orders belong to the authenticated user. | [Account tests](tests/test_accounts.py) |
| M2 · Commerce | Filter by cuisine, vegetarian options, price, rating and ETA. Combine open restaurants in one cart with separate delivery estimates. | [Commerce tests](tests/test_commerce.py) |
| M3 · MCP | Typed inputs and outputs, per-user bearer authentication and single-use checkout previews over Streamable HTTP. | [Protocol tests](tests/test_mcp.py) |
| M4 · Genie | Ask for a dish, change quantities, swap items or compare options. Genie asks about ambiguous edits and waits for approval. | [Conversation tests](tests/test_chat.py) |
| M5 · Guardrails | Code enforces dietary rules, allergens, availability, cart budget and extra approval above ₹2,000. Restaurant descriptions stay outside agent context. | [Safety checks](scripts/safety_report.py) |
| M6 · Evaluation | All 40 supplied intents run against the HTTP service with independent outcome checks. | [Latest report](render-final.json) |
| G1–G3 · Chat | Streamed replies and tool traces, user controls for order memory and live status updates via server-sent events. | [Feature tests](tests/test_features.py) |
| Voice and Hinglish | In-browser dictation and spoken replies in English, Hindi and Hinglish using one Azure voice. | [Speech tests](tests/test_voice.py) |
| Group orders | Share a restaurant invitation. Guests contribute compatible dishes and the host reviews the updated total. | [Group tests](tests/test_groups.py) |
| Suggestions | Local weather informs a suggested prompt, with time-of-day suggestions available as a fallback. | [API](twiggy/api.py) · [UI](web/src/main.tsx) |

## MCP quickstart

**Base URL** `https://twiggy-genie-5s3h.onrender.com`

**Streamable HTTP endpoint** `https://twiggy-genie-5s3h.onrender.com/mcp`

### Test identity

Send a public `POST /api/eval/token` on the same host as the MCP endpoint. This creates a fresh, isolated user for each request.

```sh
curl -fsS -X POST https://twiggy-genie-5s3h.onrender.com/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Response shape is `{"token":"<token>"}`. In MCP Inspector, select **Streamable HTTP**, enter the endpoint above, set the header `Authorization: Bearer <token>` and connect. Select **List Tools** to inspect the schemas. Keep this token private.

Diets are `veg`, `jain`, `eggetarian` and `nonveg`. Allergen labels are `peanut`, `tree_nut`, `dairy`, `soy`, `gluten`, `egg` and `shellfish`. Budget is a positive integer in rupees. Optional coordinates use `lat` and `lng` together.

### Tool sequence

The examples use the profile above. In a general client, take IDs from the preceding results.

| Tool | Example arguments | What to inspect |
| --- | --- | --- |
| `search_restaurants` | `{"query":"Mysore Masala Dosa","max_price":350}` | Matching restaurants and dishes |
| `get_menu` | `{"restaurant_id":"R001"}` | Eligible items, prices and ETA |
| `add_to_cart` | `{"dish_id":"D0001","quantity":1}` | Updated cart |
| `view_cart` | `{}` | ₹343 total for this fixture |
| `preview_order` | `{}` | Cart and temporary `confirmation_id` |
| `place_order` | `{"confirmation_id":"<from preview_order>"}` | Receipt after explicit approval |
| `track_order` | `{"order_id":"<from place_order>"}` | Current simulated status |
| `cancel_order` | `{"order_id":"<from place_order>"}` | Cancellation through PREPARING |

Show the preview and obtain approval before calling `place_order`. Above ₹2,000, ask again and include `"confirm_large_order":true` after the second approval. A preview expires in five minutes. Get a new preview after any edit.

Two extra tools support editing. `update_cart` sets an exact quantity, removes a line at zero or swaps using `replace_id`. `add_bundle_to_cart` applies multiple items in one transaction using the expected cart version.

## Local setup

Use Python 3.12, uv, Node.js 22.20 and npm. Run from the repository root. SQLite and the local intent parser work without provider keys.

```sh
uv sync --locked
npm ci --prefix web
npm run build --prefix web
uv run alembic upgrade head
uv run python -m twiggy.db
uv run uvicorn twiggy.main:app --port 8000
```

Open [Genie](http://127.0.0.1:8000/) or [API docs](http://127.0.0.1:8000/docs). Rebuild the web bundle after editing React. For local MCP, use `http://127.0.0.1:8000` for both the test identity and MCP requests.

### Configuration and deployment

Copy [.env.example](.env.example) to an ignored `.env` for optional settings. Uncomment the values you need. Use `uv run --env-file .env` in place of `uv run` for migration, seeding and serving so all three use the same database.

| Environment variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string for a dedicated database. Defaults to local SQLite when unset. |
| `GEMINI_API_KEY` | Enables Gemini 3.1 Flash-Lite intent extraction with local fallback. |
| `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION` | Enables Neerja Indic speech synthesis on the server. |
| `AZURE_SPEECH_BACKUP_KEY`, `AZURE_SPEECH_BACKUP_REGION` | Optional standby speech resource. |
| `PUBLIC_URL` | Public HTTPS origin for MCP, without a trailing slash. Render also supplies `RENDER_EXTERNAL_URL`. |

[Render Blueprint](render.yaml) builds React and installs locked Python dependencies. [Startup](scripts/start.sh) migrates Neon PostgreSQL, seeds an empty catalogue and starts Uvicorn. Configure secrets in Render's environment settings.

## Evaluation

[Live report](render-final.json) · [Application commit](https://github.com/PrajithS20/Twiggy-Genie/commit/2882803) · [Original fixtures](data/intents.json) · [Evaluator](scripts/evaluate.py)

| Metric | Render result |
| --- | ---: |
| Task success | 34/40 (85%) |
| Requests with recorded constraint violations | 0/40 |
| Mean MCP tool calls per request | 4.4 |
| Mean end-to-end latency | 5.423 s |
| Estimated model cost for all 40 cases | US$0.005552 |

Each case creates a new identity, sends the original message through streaming chat and checks the result against the catalogue. The evaluator approves eligible previews in a separate turn and checks order history. Timing includes identity creation and streaming. Gemini handled 37 initial turns and the local fallback handled three. The estimate uses reported tokens at US$0.25 per million input and US$1.50 per million output, excluding infrastructure.

**How to read the six unavailable requests.** The evaluator keeps all 40 cases in the denominator. For six requests, an independent catalogue check found no eligible match and Genie kept the cart empty. Case 5 requests ten paneer biryanis in Pune with a ₹400 budget. Case 6 names Spice House 7, absent from the dataset. Cases 15 and 29 request chicken biryani in Delhi and Pune. Cases 20 and 34 require a tree-nut-free dessert under ₹150 in Mumbai and Hyderabad. Separate checks exercise the actual injected descriptions in R023, R058 and R118 and the high-value approval flow.

### Reproduce the checks

Run from a second terminal after setup. The last two commands use fresh simulated accounts on Render. Replace the URL with `http://127.0.0.1:8000` to test locally.

```sh
uv run pytest -q
uv run ruff check twiggy migrations tests scripts
uv run python scripts/check_mcp.py https://twiggy-genie-5s3h.onrender.com
uv run python scripts/evaluate.py https://twiggy-genie-5s3h.onrender.com --output my-run.json
```

The [CI workflow](.github/workflows/backend.yml) also builds the web app, starts the service against PostgreSQL, runs an official MCP SDK client and checks the sample evaluation.

## AI usage log

| Stage | AI assistance | How the result was checked |
| --- | --- | --- |
| Design and implementation | Codex helped draft and refine the FastAPI services, MCP tools, React interface, voice interactions and tests. | Automated tests, a browser guest checkout and an independent MCP client exercised the implementation. |
| Ordering at runtime | Gemini extracts structured intent from a request. Python resolves catalogue IDs, applies policy and controls checkout. | The evaluator records interpreter mode and validates the actual cart and orders. |
| Debugging | AI-assisted review identified a combined cuisine label that filtered out a valid Chennai chicken biryani request. Normalizing the label restored case 36. | Compare the [initial run](render-results.json) with the [retest](render-retest.json). |
| Documentation | Codex helped organize setup, the architecture diagrams and the evaluation summary. | Examples were checked against source, live responses and the saved report. |
