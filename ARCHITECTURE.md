# Twiggy Genie backend

The FastAPI application serves the commerce API and the official MCP SDK's stateless
Streamable HTTP endpoint at `/mcp`. Both resolve the bearer token to a user ID before
calling the same functions in `twiggy/commerce.py`. No tool takes a user ID from the client.

## Data and choices

- Alembic manages tables. The seed imports the supplied JSON files in one transaction.
- Passwords use Argon2. Only a digest of each random bearer token is stored. Tokens
  expire after 24 hours. Each evaluator request creates an independent account.
- Restaurant descriptions stay in the catalogue and are excluded from tool results.
  The backend checks the stored diet, allergy labels, availability, city and whole-cart
  budget on every mutation and again at checkout.
- A cart can include several restaurants. A swap or bulk add is one transaction.
  Failed edits roll back every affected line.
- Genie passes order limits through the optional MCP `rules` argument. The cart
  stores the strictest budget, diet, allergen and ETA limits with the user.
  Manual edits, MCP clients and group additions share this check. Emptying the
  cart or placing the order clears the limits. The profile keeps its defaults.
- ETA uses great-circle distance at an assumed 20 km/h, rounded up to whole travel
  minutes, plus prep time. A city-only profile uses the mean restaurant coordinates
  for that city. Each restaurant uses the slowest dish from its own kitchen.
  Deliveries run in parallel, so the completion estimate is the longest restaurant
  ETA. The total is the sum of line prices across restaurants.
- A preview binds a random ID to the user, cart version, total and a five-minute expiry.
  Any edit invalidates the preview. Checkout consumes it and clears the cart atomically.
  PostgreSQL row locks serialize writes per user. SQLite reserves the writer before
  reading state. A unique order constraint prevents two orders using the same preview.
- The simulated status derives from elapsed time since placement. Each stage lasts
  15 seconds. Cancellation is allowed through PREPARING. The receipt preserves the
  cart snapshot even when the user starts a new order.

## Genie and the browser

React sends a text turn to `POST /api/chat`. The backend opens an authenticated MCP
client with an in-process HTTP transport. This runs the same token verification and
tool schemas as the external endpoint without a public network round trip. Genie
streams tool names, reply text and the resulting cart to the browser. The order
status stream at `/api/orders/{id}/events` sends changes until delivery or cancellation.

Gemini can extract an intent through a function declaration. A local parser handles
common English and Hinglish requests when no model is configured. The controller
intersects dietary constraints, selects real menu items and uses the ordering tools.
The latest non-cancelled order supports repeat ordering. The browser handles
speech input, and the server generates replies in Azure’s Neerja Indic voice.
The phone panel formats spoken replies by language. Hindi and Hinglish requests
use the same cart and confirmation checks as English. Speech failures trigger
an optional standby and a per-process cooldown for the failed resource.

Group invitations expire after one hour and are scoped to a single restaurant.
Each line stores participant quantities. The host sees updates via a cart event
stream and guests refresh every two seconds. Display names identify shares.
Reducing quantities removes host servings first, then the newest guest servings.
The cart version invalidates earlier approvals when a guest contributes.
The invited user signs in and can add compatible dishes to the host cart. The
server checks both profiles, and a contribution invalidates the host preview.
The host remains the only user who can check out. Links close on checkout or
when the cart is emptied.

Order memory uses the last 50 non-cancelled orders per account. The most
frequent order is the usual, with recency breaking ties. Users can disable
personalisation in preferences. Comparison requests rank matching dishes
without changing the cart. The streamed tool trace includes safe arguments,
result summaries and elapsed milliseconds. Confirmation IDs and free-text
queries are omitted.

## Consent boundary

A tool client must show the preview and ask for explicit approval. For a total above
₹2,000 the server also requires `confirm_large_order: true`. That flag is a client
attestation. The server cannot independently verify what a third-party assistant
showed the user. Genie must enforce the conversational approval steps before calling
the tools. Genie stores the pending preview per authenticated session and handles
standalone yes and no replies in code. The model has no checkout permission.
