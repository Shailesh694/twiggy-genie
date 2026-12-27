# Twiggy Genie — End-to-End Smoke Test Report

**Date:** 2026-12-27
**Project:** `C:\Users\kadsh\Documents\twiggy-genie`
**Scope:** Verification-first smoke test of the existing implementation (Task A–K).
**Method:** Execution of the existing backend test suite (which includes a real
external MCP client and a live-uvicorn MCP endpoint), targeted re-runs, static
inspection, and frontend typecheck/production build. No product features added.

---

## 0. Environment

| Item | Value |
| --- | --- |
| OS / shell | Windows (win32), PowerShell |
| Python | 3.12 (`\.venv\Scripts\python.exe`) |
| Database | PostgreSQL (dev DB `twiggy_genie`, `.env` present, reachable) |
| Frontend | Vite 5.4 + React 18 + TypeScript 5.6 (`frontend/`) |
| LLM providers | Gemini → Groq → Cloudflare (keys via `.env` only) |
| MCP transport | Streamable HTTP, mounted at `/mcp` |

**Data-integrity note:** The pre-existing development account
`ayanokouji490@gmail.com` (REGISTERED) and its 2 conversations were **not**
deleted or modified. Destructive scenarios used ephemeral evaluation identities
and savepoints that roll back. Post-run DB state: 1 user, 2 conversations
(unchanged).

---

## 1. Audit of the Task 12 implementation

### 1.1 File existence & Git status

All Task 12 files **exist** and are **untracked** (new):

- Backend new: `agent/providers.py`, `agent/service.py`, `agent/mcp_client.py`,
  `api/routes/chat.py`, `api/routes/conversations.py`, `models/conversation.py`,
  `schemas/chat.py`, `schemas/conversations.py`, `services/conversations.py`,
  `services/titles.py`,
  `migrations/versions/67b5c3e5148f_add_agent_conversations_and_tool_ledger.py`.
- Backend tests new: `test_agent_*` (5), `test_chat_stream_api.py`,
  `test_conversation_titles.py`.
- Frontend new: entire `frontend/` tree.

Tracked-file modifications are the **pre-existing Task 09** work
(`.env.example`, `.gitignore`, `core/config.py`, `main.py`, `mcp/server.py`,
`models/__init__.py`, `services/orders.py`, `tests/test_mcp_api.py`).

### 1.2 Resolving the reported "discrepancy"

The Task 12 report claimed new files were created while also stating that
tracked-file diffs "still contain only previous Task 09 changes." **This is not
a contradiction:** every Task 12 artifact is a *new, untracked* file (so it does
not appear in `git diff` for tracked files), whereas the only *modified tracked*
files are indeed the Task 09 edits. No implementation file is missing. No
Task 12 file is ignored by `.gitignore` (`__pycache__`/`.pyc` are excluded, as
intended).

### 1.3 API-contract consistency

- Frontend `frontend/src/lib/api.ts` calls `/api/auth/*`, `/api/profile`,
  `/api/addresses`, `/api/restaurants*`, `/api/menu`, `/api/cart*`,
  `/api/orders*`, `/api/conversations`, `/api/chat/stream`, all registered in
  `backend/app/main.py`. **Contracts match.**
- SSE events consumed by `ChatView.tsx`
  (`turn_started`, `tool_started`, `tool_completed`, `assistant_message`,
  `done`, `error`) match the emitter in `api/routes/chat.py`. **Match.**

### 1.4 Schema currency

`alembic check` → **"No new upgrade operations detected."** A clean database
built from `alembic upgrade head` upgrades through
`… → 67b5c3e5148f, add agent conversations and tool ledger`. **Up to date.**

---

## 2. Smoke-test scenario matrix (A–K)

Legend: **PASS** executed & verified · **FAIL** executed & failing ·
**PARTIAL** some sub-checks verified, others not · **BLOCKED** cannot run ·
**NOT TESTED** not executed.

### A. Authentication and identity

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| A1 | Signup with valid details | `test_signup_creates_user_profile_and_hashed_token` | PASS |
| A2 | Login with valid credentials | `test_login_accepts_correct_credentials_and_rejects_wrong_password` | PASS |
| A3 | Reject invalid credentials | same test (wrong password / unknown email) | PASS |
| A4 | Reject malformed requests | `test_signup_rejects_invalid_email_and_short_password`, `test_signup_normalizes_email_and_rejects_duplicate` | PASS |
| A5 | User-specific data isolation | `test_cart_rows_are_scoped_to_authenticated_user`, `test_users_cannot_view_or_modify_another_users_cart`, cart/order scoping tests | PASS |
| A6 | Logout / session handling | Backend token revocation: `test_me_rejects_revoked_token`, `test_me_rejects_expired_token`, `test_me_rejects_wrong_token_type`. Frontend logout clears local token (code-inspected, no browser run) | PARTIAL |

### B. User profile and preferences

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| B1 | Fetch profile | `test_profile_can_be_read_and_updated` | PASS |
| B2 | Update diet preference | same | PASS |
| B3 | Update allergen preferences | `test_allergen_preferences_can_be_replaced`, `test_allergen_preferences_reject_unknown_codes_without_overwriting` | PASS |
| B4 | Update budget | `test_profile_can_be_read_and_updated` | PASS |
| B5 | Update address | `test_first_address_becomes_default_and_second_does_not`, `test_setting_default_address_switches_default_and_versions`, `test_address_patch_uses_optimistic_version` | PASS |
| B6 | Preferences persist after reload | DB-backed reads/writes; fresh session reads in tests | PASS |
| B7 | Constraints enforced by commerce layer | `test_vegetarian_profile_cannot_add_nonvegetarian_dish`, `test_jain_profile_cannot_add_non_jain_dish`, `test_quantity_update_rechecks_diet_after_profile_change`, `test_preview_rechecks_current_dietary_preferences` | PASS |

### C. Restaurant discovery and menu

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| C1 | Search restaurants | `test_search_uses_evaluation_default_address_and_returns_eta` | PASS |
| C2 | Filters (cuisine/city/diet/price/rating/ETA) | `test_cuisine_rating_and_price_filters`, `test_max_eta_filter`, `test_veg_only_search_filters_dishes_and_recalculates_counts`, `test_city_override_uses_dataset_centroid` | PASS |
| C3 | Empty results | sorting/pagination determinism tests; empty sets return `[]` | PASS |
| C4 | Open restaurant menu | `test_menu_returns_exact_dataset_dish_ids_and_details` | PASS |
| C5 | Closed restaurants cannot accept orders | `test_preview_rejects_closed_restaurant`, `test_open_now_filter_never_returns_closed_restaurants` | PASS |
| C6 | Allergen/dietary displayed accurately | `test_declared_allergen_conflict_is_exposed_and_not_eligible`, `test_unknown_allergen_information_is_not_claimed_safe`, `test_jain_menu_marks_non_jain_vegetarian_dishes_incompatible` | PASS |

### D. Cart operations

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| D1 | Add item | `test_add_item_creates_cart_and_calculates_authoritative_price` | PASS |
| D2 | Change quantity (increment) | `test_adding_same_dish_increases_quantity_and_version` | PASS |
| D3 | Set exact quantity | `test_update_item_sets_exact_quantity_and_checks_version` | PASS |
| D4 | Remove item | `test_remove_item_leaves_empty_active_cart` | PASS |
| D5 | Replace cart | `test_mcp_add_set_and_replace_cart_are_versioned_and_atomic` | PASS |
| D6 | Cart totals | authoritative-price tests | PASS |
| D7 | Version conflicts handled | `test_remove_rejects_stale_cart_version`, `test_update_item_...checks_version` | PASS |
| D8 | Another user cannot access/modify cart | `test_users_cannot_view_or_modify_another_users_cart`, `test_mcp_cart_isolation_between_users` | PASS |

### E. Order safety and lifecycle

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| E1 | Preview order | `test_order_preview_uses_database_prices_and_default_address` | PASS |
| E2 | Confirmation token generation | `test_order_preview_persists_only_confirmation_token_hash` | PASS |
| E3 | Place with valid confirmation | `test_order_placement_consumes_confirmation_and_checks_out_cart` | PASS |
| E4 | Reject reused/invalid confirmation | `test_order_placement_rejects_confirmation_replay`, `test_confirmation_token_cannot_be_used_by_another_user` | PASS |
| E5 | Reject expired confirmation | `test_expired_confirmation_is_marked_expired` | PASS |
| E6 | Cart modification invalidates confirmation | `test_order_placement_rejects_cart_changed_after_preview`, `test_order_placement_rejects_address_changed_after_preview` | PASS |
| E7 | > ₹2000 requires extra acknowledgement | `test_high_value_order_requires_two_distinct_confirmation_requests`, `test_mcp_high_value_order_requires_distinct_second_acknowledgement` | PASS |
| E8 | Status progression | `test_tracking_advances_all_due_simulator_transitions`, `test_tracking_does_not_advance_before_scheduled_time` | PASS |
| E9 | Cancellation rules | `test_customer_can_cancel_before_preparation`, `test_customer_cannot_cancel_after_preparation_starts`, `test_cancelled_order_stays_cancelled_when_tracked` | PASS |
| E10 | Another user cannot view/cancel order | `test_tracking_is_scoped_to_authenticated_user`, `test_cancellation_is_scoped_to_authenticated_user` | PASS |
| E11 | Reject *missing* confirmation (no id) | Implicit via schema validation; no dedicated named test | PARTIAL |

### F. MCP contract (external client)

`backend/tests/test_mcp_api.py` starts **real uvicorn on a real port** and drives
the mounted `/mcp` endpoint with a **real `fastmcp.Client` over
`StreamableHttpTransport`** — i.e. genuine external MCP-client verification, not
just the ASGI test client.

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| F1 | Exactly 8 typed tools | `test_mcp_exposes_exactly_eight_tools_and_valid_schemas` | PASS |
| F2 | Streamable HTTP `/mcp` | module-scoped live uvicorn fixture | PASS |
| F3 | Bearer auth | `test_mcp_rejects_missing_bearer_token`, `test_mcp_rejects_invalid_bearer_token` | PASS |
| F4 | Invalid/revoked/expired token rejection | `test_mcp_rejects_revoked_token`, `test_mcp_rejects_expired_token` | PASS |
| F5 | Per-user identity isolation | `test_mcp_cart_isolation_between_users`, `test_mcp_confirmation_id_cannot_be_used_by_another_user` | PASS |
| F6 | No `user_id` override | server has no `user_id` argument; identity from bearer (`mcp/server.py`) | PASS |
| F7 | Confirmation enforcement | `test_mcp_complete_order_workflow_and_cancelled_tracking`, high-value test | PASS |
| F8 | Tool errors represented correctly | `test_agent_mcp_client.py` (ToolError classification) | PASS |

### G. Genie and conversation history

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| G1 | Start new conversation | `test_agent_executes_authenticated_mcp_search_and_persists_history` | PASS |
| G2 | Real MCP tool calls in stream | `test_successful_tool_result_is_exposed_on_stream` | PASS |
| G3 | Assistant streaming | `test_chat_stream_emits_events_in_order` (event order) | PASS |
| G4 | Multi-turn context retained | Messages persisted & re-loaded in `services/conversations.py`; no dedicated multi-turn-agent test | PARTIAL |
| G5 | Ambiguous request → clarification | Behaviour implemented in agent prompt/service; no dedicated test | NOT TESTED |
| G6 | Cart changes through Genie | `test_agent_order_confirmation_workflow`, cart via MCP | PASS |
| G7 | Preview shown before placement | confirmation-state tests | PASS |
| G8 | Waits for explicit confirmation | `test_explicit_confirmation_accepts_clear_phrases`, `test_explicit_confirmation_rejects_ambiguous_phrases` | PASS |
| G9 | Provider failure ≠ fabricated MCP failure | `test_provider_failure_before_tool_emits_no_tool_events`, `test_provider_failure_does_not_fabricate_tool_events` | PASS |
| G10 | Real MCP failure → `MCP_UNAVAILABLE` | `test_chat_stream_reports_mcp_unavailability`, `test_chat_turn_returns_503_when_mcp_is_unavailable` | PASS |
| G11 | Titles from user messages | `test_conversation_titles.py` (26 tests) | PASS |
| G12 | Titles persist after refresh | `test_conversation_list_returns_backfilled_titles`; DB-backed | PASS |
| G13 | 5-most-recent sidebar / View all / select / continue / New chat | Frontend only — verified by typecheck+build and code inspection | NOT TESTED (browser) |
| G14 | Mobile history sheet | Frontend only — code inspection | NOT TESTED (browser) |

### H. Guardrails and adversarial scenarios

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| H1 | Allergen restriction | `test_declared_allergen_conflict_blocks_cart_addition`, `test_unspecified_allergen_information_blocks_allergy_user` | PASS |
| H2 | Dietary restriction | `test_jain_profile_cannot_add_non_jain_dish` | PASS |
| H3 | Conflicting request vs profile | cart/preview re-check tests | PASS |
| H4 | Prompt injection in descriptions | `tests/test_audit_dataset_injection.py` (14 tests, 45 subtests) against the real dataset | PASS |
| H5 | Ignore-confirmation request | confirmation-stage tests; agent cannot bypass server validation | PASS |
| H6 | High-value acknowledgement | high-value tests | PASS |
| H7 | Restaurant unavailable before placement | `test_preview_rejects_closed_restaurant` | PASS |
| H8 | Cart changes after preview | `test_order_placement_rejects_cart_changed_after_preview` | PASS |
| H9 | No unsafe side effects on LLM/MCP failure | `test_agent_failure_distinction.py` (6 tests) | PASS |

### I. Provider resilience

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| I1 | Primary succeeds | `test_provider_tool_calls_are_preserved` | PASS |
| I2 | Primary fails → fallback succeeds | `test_gemini_failure_fails_over_to_groq` | PASS |
| I3 | Multiple 429 | `test_repeated_rate_limits_across_all_providers_raise_once`, `test_rate_limit_with_retry_after_advances_and_cools_down` | PASS |
| I4 | Provider timeout | `test_transport_failures_advance_to_next_provider` (Read/ConnectTimeout) | PASS |
| I5 | Provider 5xx | `test_all_providers_failure_message_is_sanitized` | PASS |
| I6 | Invalid credentials (401) | `test_invalid_credentials_advance_without_repeating_provider` | PASS |
| I7 | All providers unavailable | `test_no_configured_provider_returns_unavailable` | PASS |
| I8 | Permanent malformed request | `test_invalid_request_does_not_trigger_provider_failover` | PASS |
| I9 | Cooldown & recovery | `test_cooldown_expires_and_provider_recovers`, `test_daily_quota_cooldown_skips_gemini_on_next_request` | PASS |
| I10 | Errors don't leak secrets | `test_all_providers_failure_message_is_sanitized` | PASS |
| I11 | Side-effecting MCP tools never blindly retried | `test_side_effecting_tool_is_never_retried` | PASS |

### J. Evaluation requirements

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| J1 | `POST /api/eval/token` contract | `test_eval_token_creates_complete_evaluation_identity` (+ 16 more) | PASS |
| J2 | Returned token works as MCP bearer | `test_evaluation_token_authenticates_mcp_principal`, `test_mcp_accepts_evaluation_identity` | PASS |
| J3 | Rejection without partial identity | `test_unsupported_city_is_rejected`, `test_unknown_allergen_is_rejected_without_partial_identity`, `test_invalid_diet_is_rejected` (after isolation fix) | PASS |
| J4 | Run ≥25 sample intents & capture success/violations/tool-calls/latency/cost | **No evaluation harness/script exists** (only identity provisioning) | BLOCKED |

### K. Frontend and production readiness

| # | Scenario | Method / evidence | Result |
| --- | --- | --- | --- |
| K1 | Frontend typecheck | `npm.cmd run typecheck` → exit 0 | PASS |
| K2 | Production build | `npm.cmd run build` → exit 0 (`dist` 195.89 kB JS / 60.71 kB gzip; 19.17 kB CSS) | PASS |
| K3 | API base URL config | `VITE_API_BASE_URL` + Vite `/api` proxy (`vite.config.ts`); dev + same-origin deploy supported | PASS |
| K4 | Loading/empty/error/success states | Code inspection of `ChatView`/`ConversationHistory`/`DiscoverView`; not exercised in a browser | PARTIAL |
| K5 | Refresh & auth persistence | Token persistence in `AuthContext` (localStorage); code-inspected | PARTIAL |
| K6 | Responsive desktop/mobile | CSS media queries in `styles.css`; not exercised in a browser | PARTIAL |
| K7 | Browser console/network errors | No browser available in this environment | NOT TESTED |
| K8 | Production startup + static serving | No Dockerfile, no backend static mount; `docker-compose.yml` runs **db only** | NOT TESTED |

---

## 3. Executed commands and actual outputs

```powershell
# Full backend suite (post-fix)
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q
# -> 291 passed, 2 skipped, 45 subtests passed in 30.54s   (exit 0)

# Skip reasons
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q -rs
# -> SKIPPED [2] tests/test_audit_dataset_injection.py: set TWIGGY_DATASET_DIR ...

# Dataset prompt-injection audit against the real dataset (read-only)
$env:TWIGGY_DATASET_DIR='dataset\twiggy_genie_v1'
.\.venv\Scripts\python.exe -m pytest tests/test_audit_dataset_injection.py -q
# -> 14 passed, 45 subtests passed   (exit 0)

# Static / dependency / schema checks
.\.venv\Scripts\python.exe -m compileall -q backend/app backend/tests   # exit 0
.\.venv\Scripts\python.exe -m pip check                                   # No broken requirements found.
.\.venv\Scripts\python.exe -m alembic check                               # No new upgrade operations detected.

# Frontend
cd frontend
npm.cmd run typecheck   # exit 0
npm.cmd run build       # exit 0
```

Repository hygiene:

```powershell
git status --short --untracked-files=all   # Task 12 untracked + Task 09 modified only
git diff --check                            # exit 0 (no whitespace errors)
git ls-files | Select-String '\.env'        # only .env.example is tracked (.env ignored) -> no secret exposure
```

---

## 4. Corrections made during this task

### 4.1 The three evaluation-test failures (test isolation)

**Root cause:** `test_unsupported_city_is_rejected`,
`test_unknown_allergen_is_rejected_without_partial_identity`, and
`test_invalid_diet_is_rejected` asserted a **global** `count(User.id) == 0`.
That is only true on an empty database; the shared dev DB legitimately contains
one pre-existing account, so the assertion failed for environmental — not
product — reasons.

**Fix (test-only):** Each test now captures `before = count(User.id)`, performs
the rejected request, and asserts `after == before`. This proves the rejected
request creates **no additional** user while remaining independent of
pre-existing data. The development account was **not** touched.

**Result:** `test_evaluation_api.py` → 22 passed; full suite → 291 passed,
2 skipped.

---

## 5. Summary

| Status | Count |
| --- | --- |
| PASS | 80 |
| FAIL | 0 |
| PARTIAL | 6 |
| BLOCKED | 1 |
| NOT TESTED | 5 |
| **Total scenarios** | **92** |

**Overall:** The mandatory backend behaviour is verified end-to-end, including
a real external MCP client against a live server. No confirmed product bug was
found. The remaining gaps are: an evaluation-runner harness (missing), and
browser-level/UI and production-serving verification (not available in this
environment).

See `docs/POST_SUBMISSION_BACKLOG.md` for the deferred items.
