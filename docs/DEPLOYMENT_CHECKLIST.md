# Twiggy Genie — Deployment Readiness Checklist

> Status: **prepared, not deployed.** Nothing in this document asserts that a
> deployment has occurred.
>
> Legend: **VERIFIED** (checked with executed evidence) · **PARTIAL** (partly
> checked / manual step remains) · **NOT VERIFIED** (not checked or not
> available in this environment).
>
> Last audited: 2026-12-27.

---

## 1. Frontend deployment requirements

| # | Item | Status | Evidence / notes |
| --- | --- | --- | --- |
| F1 | Production build succeeds | **VERIFIED** | `npm run build` → exit 0; `dist/index.html`, `dist/assets/*.js` (~196 kB / 61 kB gzip), `dist/assets/*.css` (~19 kB) |
| F2 | API base URL configurable via env | **VERIFIED** | `VITE_API_BASE_URL` read in `src/lib/api.ts`; empty = same-origin |
| F3 | No accidental localhost API calls in prod bundle | **VERIFIED** | No `localhost`/`127.0.0.1` in `frontend/dist/assets/*.js` |
| F4 | No secrets bundled into the frontend | **VERIFIED** | Only `VITE_*` vars are exposed by Vite; no provider key names in `dist`; `VITE_API_BASE_URL` is the only VITE var |
| F5 | SPA output/static routing understood | **VERIFIED** | Single `index.html`; views switched client-side in `App.tsx` (no URL router); serve `dist/` as static assets |
| F6 | Deployed + reachable in a browser | **NOT VERIFIED** | Not deployed |

**Requirements to deploy:** run `npm run build`; publish `frontend/dist/`;
set `VITE_API_BASE_URL` to the API origin (or serve same-origin behind a proxy).

---

## 2. Backend deployment requirements

| # | Item | Status | Evidence / notes |
| --- | --- | --- | --- |
| B1 | Production startup command documented | **VERIFIED** | `README.md`: `python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000` |
| B2 | Host binding & port configurable | **VERIFIED** | Uvicorn `--host`/`--port` (or `PORT`) |
| B3 | CORS origins can be configured | **VERIFIED** | Env-driven `CORS_ORIGINS` (comma-separated) added in `main.py`; disabled by default |
| B4 | Health endpoint works | **VERIFIED** | `GET /health` and `GET /health/database` (tests pass) |
| B5 | MCP Streamable HTTP endpoint available | **VERIFIED** | Mounted at `/mcp`; verified with a real external `fastmcp` client |
| B6 | Provider configuration is environment-driven | **VERIFIED** | `GEMINI_*`, `GROQ_*`, `CLOUDFLARE_*`, `PROVIDER_TIMEOUT_SECONDS` in `core/config.py` |
| B7 | Startup migrations understood | **VERIFIED** | `alembic upgrade head` before boot; `alembic check` reports no drift |
| B8 | Logs do not expose secrets | **PARTIAL** | MCP uses `mask_error_details=True`; provider errors are sanitized (unit-tested). Not exhaustively audited across every log line |
| B9 | Backend deployed + reachable | **NOT VERIFIED** | Not deployed |
| B10 | Process manager / container image | **NOT VERIFIED** | No `Dockerfile`; `docker-compose.yml` runs the DB only |

**Requirements to deploy:** a Python 3.12 host, `pip install -r requirements.txt`,
the environment variables in §4, `alembic upgrade head` on release, and the
uvicorn startup command. Set `CORS_ORIGINS` if the SPA is on another origin.

---

## 3. Database deployment requirements

| # | Item | Status | Evidence / notes |
| --- | --- | --- | --- |
| D1 | PostgreSQL connection config documented | **VERIFIED** | `POSTGRES_DB/USER/PASSWORD/HOST/PORT` documented in `README.md` |
| D2 | Alembic migration command documented | **VERIFIED** | `alembic upgrade head` / `alembic check` |
| D3 | No hardcoded development credentials | **VERIFIED** | `postgres_password` is a required setting with no default; values from `.env` |
| D4 | Persistence & backup requirements documented | **PARTIAL** | Persistence is standard PostgreSQL; a concrete backup schedule is a deployment task, not implemented here |
| D5 | Managed PostgreSQL provisioned + migrated | **NOT VERIFIED** | Not deployed |

**Requirements to deploy:** provision PostgreSQL; set `POSTGRES_*`; run
`alembic upgrade head`; load the dataset with `python scripts/import_dataset.py`
(synthetic data only). Configure automated backups at the platform level.

---

## 4. Environment variables to configure

| Variable | Required | Notes |
| --- | --- | --- |
| `POSTGRES_DB` | yes | Database name |
| `POSTGRES_USER` | yes | Database user |
| `POSTGRES_PASSWORD` | yes | **Secret** — never commit |
| `POSTGRES_HOST` | yes (prod) | Managed DB host |
| `POSTGRES_PORT` | no | Default `5432` |
| `SIM_SPEED` | no | Simulator speed |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | no | Primary provider |
| `GROQ_API_KEY` / `GROQ_MODEL` | no | Secondary provider |
| `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` / `CLOUDFLARE_MODEL` | no | Tertiary provider |
| `PROVIDER_TIMEOUT_SECONDS` | no | Per-provider timeout |
| `MCP_SERVER_URL` | no | Set to the public `…/mcp` URL |
| `CORS_ORIGINS` | no | Comma-separated SPA origin(s) for cross-origin deploys |
| `VITE_API_BASE_URL` (build-time) | no | API origin for the SPA build |

> Provide provider keys only as deployment secrets. The app starts even with no
> providers configured (the agent then reports `PROVIDERS_UNAVAILABLE`).

---

## 5. CORS and API URL requirements

| # | Item | Status | Notes |
| --- | --- | --- | --- |
| C1 | Same-origin / proxied deployment works without CORS | **VERIFIED** | Default `CORS_ORIGINS` empty |
| C2 | Cross-origin deployment supported | **VERIFIED** | Set `CORS_ORIGINS=https://<spa-origin>` |
| C3 | Frontend API origin configurable | **VERIFIED** | `VITE_API_BASE_URL` at build time |
| C4 | End-to-end cross-origin request verified | **NOT VERIFIED** | Requires a live deploy |

Recommended: host the SPA and API on the **same origin** (reverse proxy `/api`
and `/mcp` to the backend) to avoid CORS entirely.

---

## 6. MCP verification steps

```powershell
# 1. Mint an isolated evaluation token
POST /api/eval/token
{ "diet": "veg", "allergens": ["peanut"], "city": "Pune", "budget": 500 }

# 2. List tools with the returned token (Streamable HTTP)
Authorization: Bearer tg_...
# Expect exactly 8 tools; no tool exposes a user_id argument.

# 3. Exercise the workflow
search_restaurants -> get_menu -> add_to_cart -> view_cart
  -> preview_order -> place_order -> track_order / cancel_order
```

| # | Item | Status | Notes |
| --- | --- | --- | --- |
| M1 | `/mcp` reachable over Streamable HTTP | **VERIFIED** | Real `fastmcp` client against live server |
| M2 | Bearer auth required & enforced | **VERIFIED** | Missing/invalid/expired/revoked rejected |
| M3 | Exactly 8 tools, typed, no `user_id` | **VERIFIED** | `test_mcp_exposes_exactly_eight_tools_and_valid_schemas` |
| M4 | Per-user isolation | **VERIFIED** | Cross-user cart/confirmation tests + harness |
| M5 | Automated harness | **VERIFIED** | `scripts/run_evaluation.py` → 38/38 pass |
| M6 | Public MCP endpoint over the internet | **NOT VERIFIED** | Not deployed |

---

## 7. Production smoke-test steps (run after deployment)

1. `GET /health` → `{"status":"ok"}`.
2. `GET /health/database` → `{"status":"ok","database":"connected"}`.
3. `POST /api/auth/signup` then `POST /api/auth/login` → bearer token.
4. `GET /api/restaurants?city=Pune` with the token → non-empty results.
5. `POST /api/eval/token` → evaluation token.
6. Call `search_restaurants` over `/mcp` with the evaluation token.
7. Run `scripts/run_evaluation.py` against the deployed base URL (adapt the
   server URL) and confirm 0 failures and 0 guardrail violations.
8. In the browser: log in, load Discover, send a Genie message, verify streamed
   tool activity, and confirm no console/network errors.

| # | Item | Status |
| --- | --- | --- |
| S1 | Health + DB health | **NOT VERIFIED** (post-deploy) |
| S2 | Signup/login | **NOT VERIFIED** (post-deploy) |
| S3 | Discovery/cart/orders via SPA | **NOT VERIFIED** (post-deploy) |
| S4 | MCP tool call via public URL | **NOT VERIFIED** (post-deploy) |
| S5 | Evaluation harness against deploy | **NOT VERIFIED** (post-deploy) |

---

## 8. Repository hygiene

| # | Item | Status | Notes |
| --- | --- | --- | --- |
| R1 | `.env` is not tracked | **VERIFIED** | `git check-ignore .env` → ignored |
| R2 | `.env.example` placeholders only | **VERIFIED** | No real secrets |
| R3 | `.gitignore` protects secrets/venv/node_modules/build | **VERIFIED** | `.venv/`, `.env`, `node_modules/`, `dist/`, `dataset/` |
| R4 | No generated secrets in tracked files | **VERIFIED** | Only `.env.example` tracked; no key material found |
| R5 | Dependency manifest present | **VERIFIED** | `requirements.txt` (pinned direct deps) |

---

## 9. Summary

- **Frontend:** build, config and bundle hygiene **VERIFIED**; deployment
  **NOT VERIFIED**.
- **Backend:** config, health, MCP, providers, migrations **VERIFIED**; CORS
  now configurable; containerization and live deploy **NOT VERIFIED**.
- **Database:** config and migration path **VERIFIED**; provisioning and backup
  policy are deploy-time tasks.
- **Blockers to deployment:** none in code; remaining work is provisioning a
  host, a managed PostgreSQL instance, environment secrets, and running the
  post-deploy smoke test in §7.
