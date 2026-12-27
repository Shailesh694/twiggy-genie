# Twiggy Genie

> A food-discovery and AI-ordering assistant that respects a diner's diet and
> allergies, never places an order without explicit confirmation, and exposes
> its ordering surface as a secured MCP server.

Twiggy Genie was built for a competition brief: given a restaurant/dish dataset,
deliver a realistic ordering experience where an AI concierge ("Genie") can
search, build a cart and place orders **safely** — without ever bypassing
dietary rules, allergen rules, or order confirmation.

---

## Problem statement

Online food ordering assistants routinely fail in three ways:

1. **They ignore safety constraints** — suggesting or adding dishes that violate
   a user's declared diet or allergens.
2. **They place orders without consent** — treating a suggestion as a
   confirmation.
3. **They trust untrusted data** — letting restaurant/dish descriptions inject
   instructions into the agent.

Twiggy Genie addresses all three with server-side enforcement (not prompt-only),
an authenticated MCP ordering interface, and a two-step high-value
confirmation flow.

---

## Main implemented features

- **Authentication & identity** — email/password signup and login, hashed
  passwords, hashed bearer tokens with expiry and revocation, registered vs.
  evaluation account types.
- **Profile & preferences** — diet, budget, allergens and delivery addresses,
  enforced by the commerce layer on every cart/order mutation.
- **Restaurant discovery** — city/cuisine/rating/price/ETA/open-now/veg-only
  filters with deterministic ranking and pagination.
- **Menu browsing** — per-dish diet compatibility, allergen assessment
  (`DECLARED` / `UNSPECIFIED`), and a "only what I can eat" filter.
- **Cart** — add / set / increment / remove / replace, optimistic versioning,
  authoritative server-side pricing, per-restaurant carts.
- **Ordering** — preview → confirmation ID → place → track → cancel, with
  replay/expiry/cross-user protection and a distinct second acknowledgement for
  orders above ₹2,000.
- **MCP server** — the eight-tool ordering interface over authenticated
  Streamable HTTP at `/mcp`.
- **Genie agent** — an LLM concierge with real MCP tool calls, SSE progress
  streaming, and provider failover (Gemini → Groq → Cloudflare).
- **Conversation history** — persisted multi-turn conversations with
  deterministic, user-message-derived titles.
- **Web app** — Vite + React + TypeScript SPA (Discover, Genie chat, Orders,
  Profile) that talks only to the backend.

---

## Technology stack

| Layer | Technology |
| --- | --- |
| Language | Python 3.12 |
| API | FastAPI, Uvicorn |
| MCP | FastMCP (Streamable HTTP transport) |
| ORM / DB | SQLAlchemy 2.x, PostgreSQL, psycopg |
| Migrations | Alembic |
| HTTP clients | httpx (provider calls), fastmcp Client (MCP) |
| Frontend | Vite, React 18, TypeScript 5.6 |
| Tests | pytest (+ anyio), unittest for the dataset scanner |

---

## Architecture overview

```
Browser (React SPA)
   │  /api/*  (same-origin or VITE_API_BASE_URL)
   ▼
FastAPI app ──────────────► REST API
   │  (in-process agent)
   ├──► Genie agent ──► LLM providers (Gemini → Groq → Cloudflare)
   │        │
   │        └──► MCP client ──► /mcp (Streamable HTTP) ──► MCP tools
   ▼
PostgreSQL (users, catalog, carts, orders, conversations)
```

The browser never talks to MCP directly. AI-driven commerce always flows through
the authenticated MCP server, and MCP tools resolve identity from the bearer
token only. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for detail and diagrams.

---

## The eight MCP tools

| Tool | Purpose | Side-effecting |
| --- | --- | --- |
| `search_restaurants` | Find restaurants by city/cuisine/rating/price/ETA | No |
| `get_menu` | Menu with diet & allergen assessments | No |
| `add_to_cart` | Add / set / replace cart items (versioned) | Yes |
| `view_cart` | Inspect the active cart and its version | No |
| `preview_order` | Build an order preview + confirmation ID | Yes |
| `place_order` | Place an order using a confirmation ID | Yes |
| `track_order` | Track an order and advance simulator states | Yes |
| `cancel_order` | Cancel an order when its lifecycle permits | Yes |

No tool accepts a `user_id`; identity comes exclusively from the authenticated
bearer token.

---

## Authentication and security model

- **Registered users**: signup/login issue a bearer token; only a SHA-256 hash
  is stored.
- **Evaluation users**: `POST /api/eval/token` provisions an isolated identity
  (profile + synthetic city-centroid address + 24h token) and returns a raw
  token once.
- **MCP auth**: every MCP request must carry `Authorization: Bearer <token>`;
  evaluation and registered tokens are both accepted, account-type mismatches
  are rejected.
- **Isolation**: all carts, orders and conversations are scoped to the
  authenticated user; cross-user access is rejected.
- **Untrusted data**: restaurant/dish descriptions are never surfaced to the
  model or the client and are treated as data, not instructions.
- **Secrets**: provider keys live only in `.env` (git-ignored); errors surfaced
  to clients never include keys, stack traces or raw provider payloads.

---

## Order confirmation and guardrails

1. `preview_order` returns a **confirmation ID** and a confirmation message; the
   secret confirmation token is never exposed to the client.
2. `place_order` requires a valid, unexpired confirmation ID bound to the user
   **and** to the current cart version.
3. Replays, expired confirmations, cross-user confirmations and cart changes
   after preview are all rejected.
4. Orders above **₹2,000** return `AWAITING_HIGH_VALUE_ACK` on the first call and
   require a second, distinct acknowledgement before `PLACED`.
5. Diet and allergen rules are re-checked at preview and placement time.

---

## Installation and local setup

### Prerequisites

- Python 3.12
- Node.js 18+ (for the frontend)
- PostgreSQL running locally (or via Docker Compose)

### 1. Start PostgreSQL

```powershell
docker compose up -d db
```

### 2. Configure the environment

```powershell
Copy-Item .env.example .env
# Edit .env and set POSTGRES_PASSWORD (and any provider keys you want).
```

### 3. Install backend dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 4. Apply migrations and load the dataset

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts\import_dataset.py
```

### 5. Start the backend

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

### 6. Install and start the frontend

```powershell
Set-Location frontend
npm install
npm run dev          # http://localhost:5173 (proxies /api to :8000)
```

---

## Environment variables

| Variable | Required | Purpose |
| --- | --- | --- |
| `POSTGRES_DB` | yes | Database name |
| `POSTGRES_USER` | yes | Database user |
| `POSTGRES_PASSWORD` | yes | Database password (secret) |
| `POSTGRES_HOST` | no | Default `127.0.0.1` |
| `POSTGRES_PORT` | no | Default `5432` |
| `SIM_SPEED` | no | Order simulator speed (sim minutes per real minute) |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | no | Primary LLM provider |
| `GROQ_API_KEY` / `GROQ_MODEL` | no | Secondary LLM provider |
| `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` / `CLOUDFLARE_MODEL` | no | Tertiary LLM provider |
| `PROVIDER_TIMEOUT_SECONDS` | no | Per-provider request timeout |
| `MCP_SERVER_URL` | no | MCP endpoint the agent connects to |
| `CORS_ORIGINS` | no | Comma-separated browser origins; empty = no CORS (same-origin/proxy) |
| `VITE_API_BASE_URL` (frontend) | no | API origin; empty = same-origin / Vite proxy |

---

## Database migrations

```powershell
# Apply all migrations
.\.venv\Scripts\python.exe -m alembic upgrade head

# Verify the models and migrations agree (should report no new operations)
.\.venv\Scripts\python.exe -m alembic check
```

Migrations live in `backend/migrations/versions/`. The agent/conversation tables
are added by `67b5c3e5148f`.

---

## Backend and frontend startup commands

```powershell
# Backend (from the repository root)
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000

# Frontend (from frontend/)
npm run dev        # development
npm run build      # production build -> frontend/dist
```

---

## Test and evaluation commands

```powershell
# Full backend test suite
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q

# Static / dependency / schema checks
.\.venv\Scripts\python.exe -m compileall -q backend/app backend/tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m alembic check

# Dataset prompt-injection audit (optional; runs against the real dataset)
$env:TWIGGY_DATASET_DIR='dataset\twiggy_genie_v1'
.\.venv\Scripts\python.exe -m pytest tests/test_audit_dataset_injection.py -q

# Evaluation harness (>=25 real intents through the actual MCP workflow)
.\.venv\Scripts\python.exe scripts\run_evaluation.py
#   -> docs/evaluation_report.json  and  docs/EVALUATION_REPORT.md

# Frontend
Set-Location frontend
npm run typecheck
npm run build
```

---

## Verified results (2026-12-27)

| Check | Result |
| --- | --- |
| Backend test suite | **291 passed, 2 skipped, 45 subtests passed** when dataset restaurants are open; **286 passed, 7 skipped** after 23:00 IST (5 MCP order tests self-skip when no restaurant is open — see note) |
| Dataset injection audit | **14 passed, 45 subtests passed** |
| Evaluation harness | **38 scenarios, 38 passed, 100% task success, 0 guardrail violations** |
| External MCP client (`fastmcp`, real server at `/mcp`) | Verified (8 tools, auth, isolation) |
| Frontend typecheck | Passed |
| Frontend production build | Passed (`dist/` produced) |
| `alembic check` | No new upgrade operations |
| `pip check` | No broken requirements |

> **Note:** five `test_mcp_api.py` order tests call `search_restaurants` with
> `city="Pune", open_now=True`. The dataset's Pune restaurants are open
> `10:00-23:00` IST, so those tests self-skip after 23:00 local time. This is a
> pre-existing, time-of-day property of the dataset, not a product failure; they
> pass during the rest of the day.

See [`docs/SMOKE_TEST_REPORT.md`](docs/SMOKE_TEST_REPORT.md) and
[`docs/EVALUATION_REPORT.md`](docs/EVALUATION_REPORT.md) for full evidence.

---

## Known limitations

- **CORS** is opt-in via `CORS_ORIGINS`; a cross-origin deploy must set it.
- **No containerization** of the API/SPA yet (Compose runs only PostgreSQL).
- **No production static hosting** of `frontend/dist` is wired into the backend;
  serve it with a static host or a reverse proxy.
- **The evaluation harness** drives the eight MCP tools deterministically; it
  does not call the LLM agent per intent (keeps results reproducible and free).
- **Provider cost** is not measured at the MCP layer.
- **No browser-level UI tests**; the SPA is verified by typecheck, build and
  code inspection.
- **Conversation titles** are deterministic heuristics, not LLM summaries.

A fuller list with severities and next actions is in
[`docs/POST_SUBMISSION_BACKLOG.md`](docs/POST_SUBMISSION_BACKLOG.md).

---

## AI development tools disclosure

An AI coding assistant (**OpenCode**) was used during development for code
generation, refactoring and test scaffolding. All changes were reviewed by the
team, every claimed test/build result was executed and captured, and the
reproducible evidence is recorded in `docs/`. No AI-generated claim is reported
without a corresponding executed result.

---

## Deployment URLs

> Placeholders — **not yet deployed**.

| Component | URL |
| --- | --- |
| Frontend | `https://<FRONTEND_DEPLOYMENT_URL>` |
| Backend API | `https://<BACKEND_DEPLOYMENT_URL>` |
| MCP endpoint | `https://<BACKEND_DEPLOYMENT_URL>/mcp` |
| Health check | `https://<BACKEND_DEPLOYMENT_URL>/health` |

Deployment readiness details are in
[`docs/DEPLOYMENT_CHECKLIST.md`](docs/DEPLOYMENT_CHECKLIST.md).
