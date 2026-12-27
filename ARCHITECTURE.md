# Twiggy Genie architecture

[Run the demo](README.md#try-a-complete-order) · [MCP contract](README.md#mcp-quickstart) · [Evaluation](README.md#evaluation)

**One checkout path serves two clients.** Genie interprets a conversation and calls authenticated MCP tools. An external assistant can call those same tools directly. Both reach the same Python commerce functions, which decide whether a cart change or an order is valid.

## System diagram

```mermaid
flowchart TD
    Web["React and TypeScript · browser"]
    External["External MCP client"]
    subgraph Render["Render · FastAPI service"]
        Chat["Genie · POST /api/chat"]
        Tools["FastMCP · /mcp"]
        API["Commerce and group APIs"]
        Auth["Bearer verification"]
        Core["Commerce rules and transactions"]
        Voice["Speech endpoint"]
    end
    Web -->|Text or transcript| Chat
    Chat -->|Tool events, reply and cart via SSE| Web
    Web -->|Account, cart and tracking| API
    Web --> Voice
    Voice --> Azure["Azure Speech"]
    Chat -->|Intent extraction| Gemini["Gemini"]
    Chat -->|In-process MCP client| Tools
    External -->|Streamable HTTP| Tools
    Tools --> Auth
    API --> Auth
    Tools --> Core
    API --> Core
    Auth --> DB[("Neon PostgreSQL")]
    Core --> DB
    Seed["Dataset JSON"] -->|Seed once| DB
```

[FastAPI](twiggy/main.py) serves the compiled web app, REST routes and the MCP session manager in one process. [Genie](twiggy/chat.py) uses an authenticated SDK client over an in-process ASGI transport. This exercises the same [tool schemas and verifier](twiggy/server.py) as a remote request while avoiding a network trip back to Render. The [remote smoke test](scripts/check_mcp.py) separately checks the public transport.

## From a message to a decision

Consider **“Order something spicy under ₹300, within 30 minutes, no peanuts, vegetarian.”**

1. **Identify the customer.** The bearer token selects the account, profile and cart. Conversation state is scoped to the token. A new session can see the same account cart without inheriting another session's pending yes.
2. **Interpret the request.** [Language processing](twiggy/language.py) extracts dish and filter fields through a Gemini function declaration or a local parser. The controller handles approval and rejection separately in code.
3. **Decide whether to ask or act.** A request for two servings is actionable when one line is in scope. With several possible targets, Genie asks which item to change. A comparison returns choices without editing the cart. A specific order can proceed to a preview.
4. **Find eligible dishes.** Search combines profile restrictions with requested filters. The commerce layer uses catalogue IDs, prices, allergen lists and open flags. Restaurant descriptions are excluded from tool results so embedded instructions stay outside the conversation.
5. **Review.** The controller applies cart edits through MCP, requests a preview and displays the items, total and delivery estimates. If no eligible match exists, suggestions require a fresh selection.
6. **Approve.** A clear affirmative response applies to the pending preview. For a total above ₹2,000, Genie requests another affirmative response. A changed cart must be reviewed again.

The chat stream emits tool events as work progresses. Once the controller has a reply, it streams the words and a final event containing the cart, suggestions, order and interpreter mode. The readable trace omits confirmation IDs and free-text queries.

## Checkout and concurrency

```mermaid
sequenceDiagram
    actor User
    participant Client as Genie or MCP client
    participant Tools as MCP server
    participant DB as Commerce transaction
    Client->>Tools: preview_order()
    Tools->>DB: Validate cart and save preview
    DB-->>Client: Cart plus confirmation_id
    Client-->>User: Show items, total and ETA
    User->>Client: Yes
    opt Total above INR 2000
        Client-->>User: Ask again with the full total
        User->>Client: Confirm again
    end
    Client->>Tools: place_order with confirmation_id
    Tools->>DB: Lock user and preview, recheck cart
    alt Valid approval
        DB->>DB: Consume preview, save receipt, clear cart
        DB-->>Client: Order ID and PLACED
    else Expired, replayed, changed or wrong owner
        DB-->>Client: Reject checkout
    end
```

**Why keep confirmation in code?** A model can misunderstand a reply or retry a request. [Checkout](twiggy/commerce.py) binds a random preview ID to the owner, cart version, total and a five-minute expiry. It checks all four again and rejects a consumed preview. A unique constraint on `orders.preview_id` adds a second defense against duplicate placement.

PostgreSQL locks the user and preview rows during checkout. SQLite uses `BEGIN IMMEDIATE` to reserve the writer before reading. Saving the receipt, consuming the preview, closing invitations, clearing the cart and advancing its version share one transaction.

Genie counts the approval turns itself. For external clients, `confirm_large_order: true` attests to the second approval. The server can validate the flag and preview, while the client is responsible for showing the customer the total and collecting consent.

## Data model

[SQLAlchemy models](twiggy/db.py) · [Alembic migrations](migrations) · [Account service](twiggy/auth.py)

```mermaid
erDiagram
    USERS ||--o{ ACCESS_TOKENS : owns
    ACCESS_TOKENS ||--o| CONVERSATIONS : identifies
    USERS ||--o{ CART_ITEMS : owns
    RESTAURANTS ||--o{ DISHES : lists
    DISHES ||--o{ CART_ITEMS : supplies
    USERS ||--o{ GROUP_INVITES : hosts
    RESTAURANTS ||--o{ GROUP_INVITES : scopes
    USERS ||--o{ PREVIEWS : reviews
    USERS ||--o{ ORDERS : places
    PREVIEWS ||--o| ORDERS : authorizes
```

| Records | Stored state and invariants |
| --- | --- |
| `users`, `access_tokens` | Profile, cart version and active cart rules belong to the user. Registered passwords use Argon2. Only a SHA-256 digest of each random 24-hour bearer token is stored. |
| `conversations` | One state record per active conversation, keyed by token digest. Holds pending choices and preview state. |
| `restaurants`, `dishes` | Original IDs and structured menu fields. Seeding imports both JSON files in one transaction into an empty catalogue. |
| `cart_items`, `group_invites` | Composite user and dish key, quantity and participant shares. Each invitation references a host, restaurant and expiry. |
| `previews`, `orders` | Single-use preview and an order snapshot with placement time and cancellation flag. The snapshot preserves the receipt across later cart changes. |

## Commerce rules and delivery

- Every dish must be in the customer's city and come from a restaurant with `is_open` set. Jain profiles require both vegetarian and Jain-friendly labels. Eggetarian profiles permit vegetarian and egg dishes. An overlapping allergen blocks the dish.
- Cart rules retain stricter budget, diet, allergen and ETA requirements across edits. The server checks the whole cart and revalidates at checkout. Emptying the cart or placing an order resets cart-specific rules. Swaps and multi-item additions roll back together on a failed check.
- Distance uses the haversine formula from the profile coordinates, defaulting to the city's mean restaurant coordinates. **Dish ETA = prep minutes + ceil(distance in km × 60 / 20)**. Kitchen items cook in parallel. Each restaurant uses its longest dish ETA and the overall estimate uses the longest delivery. For example, a 19-minute dosa and a 27-minute dessert arrive in an estimated 27 minutes overall.
- The simulator advances every 15 seconds through `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`. Cancellation is available through `PREPARING`. The [order event stream](twiggy/api.py) pushes status changes to chat. The accelerated demo clock is independent of the displayed delivery estimate.

## Voice, groups and personalization

**Voice.** The browser captures a reviewable transcript. English, Hindi and Hinglish use the same ordering path. The [speech service](twiggy/voice.py) uses Neerja Indic, caches greetings by language and can switch to a standby resource during a provider cooldown. Text remains available in the chat.

**Group orders.** [Invitations](twiggy/groups.py) last one hour and cover one restaurant. The host cart can include other restaurants. Contributions are checked against both profiles and invalidate an earlier preview. Hosts receive cart events and guests refresh every two seconds. Only the host can check out.

**Memory and suggestions.** [Order memory](twiggy/memory.py) considers up to 50 non-cancelled orders, ranking by frequency with recency as a tie-breaker. Customers can disable personalization. The [web client](web/src/main.tsx) uses a city weather suggestion from Open-Meteo when available and a time-based prompt otherwise.

## Design trade-offs

| Choice | Benefit | Boundary |
| --- | --- | --- |
| One FastAPI deployment | Shared authentication, tool schemas and checkout rules | Web, speech and API workloads share service capacity. |
| Structured intent plus a Python controller | Predictable approval, dietary checks and reproducible tests | New conversation actions need explicit controller behavior. |
| Time-derived order state | Restarts preserve progress without a background worker | The simulator advances on a fixed clock. |
| One cart with parallel deliveries | A single approval covers multiple restaurants and shows the slowest ETA | One receipt and cancellation apply to the whole order. |
| JSON snapshots alongside relational keys | Receipts retain the original prices and participant shares | Analytics across individual receipt lines require querying nested data. |
