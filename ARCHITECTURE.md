# Twiggy Genie — Architecture

This document describes the **implemented** system. Nothing here is planned
functionality presented as built.

---

## 1. High-level components

```mermaid
flowchart LR
    subgraph Browser
        SPA["React SPA<br/>(Vite + TypeScript)"]
    end

    subgraph Backend["FastAPI application"]
        REST["REST API<br/>/api/*"]
        Agent["Genie agent<br/>(orchestration)"]
        Providers["Provider client<br/>Gemini -> Groq -> Cloudflare"]
        MCPClient["MCP client<br/>(fastmcp Streamable HTTP)"]
        MCP["MCP server<br/>/mcp (8 tools)"]
    end

    DB[("PostgreSQL")]

    SPA -->|"HTTPS /api/*"| REST
    REST --> DB
    REST --> Agent
    Agent --> Providers
    Agent --> MCPClient
    MCPClient -->|"Streamable HTTP + Bearer"| MCP
    MCP --> DB
```

- The **browser never talks to MCP directly**; AI-driven commerce always flows
  through the authenticated MCP server.
- The **REST API** serves the SPA (auth, profile, discovery, cart, orders,
  conversations).
- The **Genie agent** runs in-process and calls the LLM provider and the MCP
  tools.
- The **MCP server** is mounted on the same FastAPI app at `/mcp` and owns the
  ordering surface.

---

## 2. Frontend, backend, database

### Frontend (`frontend/`)

Single-page React 18 + TypeScript app (no UI framework).

- `src/state/` — `AuthContext` (token + session), `CartContext`,
  `ConversationContext` (shared conversation history state).
- `src/components/` — `AuthScreen`, `Sidebar`, `TopBar`, `ChatView`,
  `ConversationHistory`, `DiscoverView`, `CartPanel`, `OrdersView`,
  `ProfileView`.
- `src/lib/` — `api.ts` (typed fetch client + SSE reader), `types.ts`,
  `format.ts`, `recentOrders.ts`.
- API origin via `VITE_API_BASE_URL`; empty means same-origin or the Vite dev
  proxy.

### Backend (`backend/app/`)

- `api/routes/` — HTTP endpoints.
- `agent/` — `providers.py`, `mcp_client.py`, `service.py` (orchestration).
- `services/` — domain logic: auth, catalog, menu, cart, orders, conversations,
  titles, evaluation.
- `models/` — SQLAlchemy ORM.
- `mcp/server.py` — the eight MCP tools.
- `migrations/` — Alembic revisions.

### Database

PostgreSQL via SQLAlchemy 2.x and psycopg. Connection is assembled from
`POSTGRES_*` settings; no credentials are hardcoded.

---

## 3. Agent orchestration

`backend/app/agent/service.py::run_chat_turn` drives one user turn:

```mermaid
sequenceDiagram
    participant C as Chat route
    participant A as run_chat_turn
    participant P as complete_chat (providers)
    participant M as MCP client
    participant S as MCP server

    C->>A: message (+ conversation_id)
    A->>A: append user message, emit turn_started
    A->>M: open MCP session, list model tools
    loop until no tool calls
        A->>P: chat completion (messages + tools)
        P-->>A: assistant message (maybe tool_calls)
        alt tool call requested
            A->>A: emit tool_started
            A->>M: call tool (read-only may retry once)
            M->>S: Streamable HTTP
            S-->>M: result or ToolError
            A->>A: emit tool_completed (status + safe result)
        end
    end
    A->>A: append assistant message, emit assistant_message + done
```

Design points:

- The agent imports only `backend.app.services.conversations` for persistence and
  never imports commerce services directly — all commerce happens **through
  MCP**.
- Tool schemas are discovered from MCP at runtime; order-placement tools are
  gated by the model-facing tool set.

---

## 4. LLM provider failover

`complete_chat` tries providers in order and advances on **transient** errors.

```mermaid
flowchart TD
    Start["complete_chat(messages)"] --> Next{"Next provider<br/>(not cooling down)?"}
    Next -- none left --> AllFail["AllProvidersUnavailable<br/>(one sanitized error)"]
    Next -- provider p --> Call["POST provider"]
    Call -- success --> Ok["Return ProviderResponse"]
    Call -- "429 / 5xx / timeout / transport" --> Cool["Record cooldown<br/>(respect Retry-After)"]
    Cool --> Next
    Call -- "401 / 403 (invalid credentials)" --> Skip["Advance once, no blind retry"]
    Skip --> Next
    Call -- "400 (malformed request)" --> Reject["ProviderRequestRejected<br/>(no failover)"]
```

- **Transient** (429, 5xx, connection/timeout/transport): record a cooldown and
  move on; `Retry-After` is honoured within bounded limits.
- **Invalid credentials** (401/403): advance to the next provider exactly once.
- **Malformed request** (400): stop immediately — retrying another provider would
  not help.
- Cooldowns are held in a lock-protected map (concurrency-safe) and cleared on
  recovery.
- When every provider is unavailable, the caller receives **one** sanitized
  error; keys, raw payloads and stack traces are never surfaced.

---

## 5. MCP communication

- Transport: **Streamable HTTP**, mounted at `/mcp`.
- Auth: `Authorization: Bearer <token>` on every request; the token is validated
  with the same logic as the REST API.
- The agent connects with the user's bearer token, so MCP tools act **as the
  authenticated user**.
- Tool errors are returned as `ToolError` with masked details
  (`mask_error_details=True`).

```mermaid
flowchart LR
    Agent -->|"Bearer token"| MCP["/mcp"]
    MCP --> Auth{"Validate token"}
    Auth -- invalid --> Te["401 -> ToolError"]
    Auth -- valid --> Tool["Execute tool as user"]
    Tool --> DB[("PostgreSQL")]
```

---

## 6. Authentication and identity

```mermaid
flowchart TD
    Signup["POST /api/auth/signup"] --> User["User + UserProfile + token(hash)"]
    Login["POST /api/auth/login"] --> User
    Eval["POST /api/eval/token"] --> EvalUser["Evaluation user + profile<br/>+ synthetic centroid address<br/>+ 24h token(hash)"]
    Req["Authenticated request"] --> Check{"Token hash found,<br/>not expired, not revoked,<br/>account type allowed?"}
    Check -- yes --> Allow["Principal / User"]
    Check -- no --> Deny["401"]
```

- Registered and evaluation identities share the same tables, distinguished by
  `account_type`.
- REST account endpoints use `get_current_user` (registered only); MCP uses
  `get_current_principal` (registered **or** evaluation). This split is
  intentional.
- Only token **hashes** are stored.

---

## 7. Cart and order lifecycle

### Cart

Every mutation is **versioned** (optimistic concurrency). `add`/`set`/`replace`
re-validate the dish's restaurant, diet compatibility and allergens, and compute
prices server-side.

### Order state machine

```mermaid
stateDiagram-v2
    [*] --> ACCEPTED: place_order
    note right of ACCEPTED
        PLACED recorded first,
        then simulator advances
    end note
    ACCEPTED --> PREPARING
    PREPARING --> OUT_FOR_DELIVERY
    OUT_FOR_DELIVERY --> DELIVERED
    ACCEPTED --> CANCELLED
    PREPARING --> CANCELLED
```

- Status is advanced by `track_order` according to `next_transition_at`
  (simulated clock scaled by `SIM_SPEED`).
- Cancellation is allowed before preparation; blocked afterwards.

---

## 8. Confirmation token enforcement

```mermaid
sequenceDiagram
    participant U as User (MCP)
    participant M as MCP server
    participant DB as Database

    U->>M: preview_order(restaurant_id)
    M->>DB: create confirmation (token hash, expires_at, cart_version)
    M-->>U: confirmation_id (+ totals), token NOT returned
    U->>M: place_order(confirmation_id)
    M->>DB: validate: owner, not expired, not used, cart_version matches
    alt valid and not high value
        M->>DB: consume, create order
        M-->>U: state=PLACED
    else valid and > 2000
        M->>DB: record primary confirmation
        M-->>U: state=AWAITING_HIGH_VALUE_ACK
        U->>M: place_order(confirmation_id, high_value_acknowledged=true)
        M->>DB: consume, create order
        M-->>U: state=PLACED
    else invalid/replayed/expired/changed
        M-->>U: ToolError
    end
```

A confirmation is bound to the **user**, the **cart version** and an **expiry**;
the secret token itself is never exposed to clients.

---

## 9. Dietary and allergen enforcement

```mermaid
flowchart TD
    Request["Cart / preview / place request"] --> Diet{"Dish diet compatible<br/>with profile diet?"}
    Diet -- no --> Block["Reject"]
    Diet -- yes --> Allergy{"Allergen assessment"}
    Allergy -- "DECLARED_CONFLICT" --> Block
    Allergy -- "UNSPECIFIED (allergy user)" --> Block
    Allergy -- "NO_DECLARED_CONFLICT / no allergies" --> Allow["Proceed"]
```

- Rules are enforced **server-side** at cart mutation, preview and placement —
  not only in the prompt.
- An unspecified allergen is treated as **not safe** for a user who declared that
  allergen.

---

## 10. Conversation persistence

- `conversations` + `conversation_messages` store multi-turn history per user.
- Titles are derived **deterministically** from the first meaningful user
  message (no extra LLM call), stored in `conversations.title`, and never
  overwritten once set. `backfill_conversation_titles` lazily titles older
  conversations when the list endpoint is called.
- Untrusted restaurant/menu text is never used to derive titles.

---

## 11. Error handling and retry safety

- **Provider failures** → `PROVIDERS_UNAVAILABLE` (never mislabelled as a tool
  failure).
- **MCP unavailability** → `MCP_UNAVAILABLE` (no provider switch).
- **Read-only tools** (`search_restaurants`, `get_menu`, `view_cart`,
  `track_order`) may be retried **once** on a fresh authenticated session when
  the failure is transient.
- **Side-effecting tools** (`add_to_cart`, `preview_order`, `place_order`,
  `cancel_order`) are **never** retried automatically, preserving idempotency
  and the confirmation guarantee. Uncertain outcomes are reported as `UNKNOWN`.
- A provider failure **before** any tool call emits **no** fabricated tool events.

---

## 12. Data model overview

```mermaid
erDiagram
    users ||--o| user_profiles : has
    users ||--o{ user_allergens : declares
    allergen_catalog ||--o{ user_allergens : catalogues
    users ||--o{ addresses : owns
    users ||--o{ api_tokens : holds
    users ||--o{ carts : owns
    users ||--o{ orders : owns
    users ||--o{ conversations : owns
    users ||--o{ tool_executions : records

    restaurants ||--o{ dishes : offers
    dishes ||--o{ dish_allergens : declares
    allergen_catalog ||--o{ dish_allergens : catalogues

    carts ||--o{ cart_items : contains
    dishes ||--o{ cart_items : references
    restaurants ||--o{ carts : for

    orders ||--o{ order_items : snapshots
    orders ||--o{ order_status_events : logs
    orders ||--o| order_confirmations : confirmed_by
    conversations ||--o{ conversation_messages : contains

    seed_meta
```

Tables: `users`, `user_profiles`, `addresses`, `api_tokens`, `user_allergens`,
`allergen_catalog`, `restaurants`, `dishes`, `dish_allergens`, `seed_meta`,
`carts`, `cart_items`, `orders`, `order_items`, `order_status_events`,
`order_confirmations`, `conversations`, `conversation_messages`,
`tool_executions`.

---

## 13. Deployment architecture

> Prepared, **not deployed**.

```mermaid
flowchart LR
    User(["Diner"]) --> FE["Static SPA host<br/>frontend/dist"]
    FE -->|"VITE_API_BASE_URL"| API["FastAPI app<br/>uvicorn backend.app.main:app"]
    API --> PG[("Managed PostgreSQL")]
    API --> MCPx["/mcp (same app)"]
    API --> LLM["LLM providers"]
    Migrate["alembic upgrade head"] --> PG
```

- **Frontend**: static `dist/` output; set `VITE_API_BASE_URL` to the API origin.
- **Backend**: `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`.
- **Database**: managed PostgreSQL; run `alembic upgrade head` before first boot.
- **CORS**: set `CORS_ORIGINS` when the SPA is on a different origin.
- **Health**: `GET /health` and `GET /health/database`.

See [`docs/DEPLOYMENT_CHECKLIST.md`](DEPLOYMENT_CHECKLIST.md).
