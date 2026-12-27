# Twiggy Genie — Post-Submission Backlog

Derived from the 2026-12-27 smoke test (`docs/SMOKE_TEST_REPORT.md`).
Severity: **Critical / High / Medium / Low**. Status: **Open / In Progress /
Resolved / Deferred**. No confirmed product bug was found; most entries are
missing verification tooling, partial features, and hardening.

---

## Confirmed bugs

_None._ No executed scenario produced a product failure. The only failing tests
before this task were the three evaluation tests, whose root cause was **test
isolation**, not a product defect — now **Resolved** (see BL-001).

---

## Failed / partially covered smoke scenarios

### BL-001 — Evaluation tests were environment-sensitive
- **Description:** Three tests asserted a global `count(User.id) == 0`, failing whenever the shared dev DB had any account.
- **Evidence:** `test_evaluation_api.py` previously `3 failed`; source `docs/SMOKE_TEST_REPORT.md §4.1`.
- **Severity:** Medium (test-only). **Points affected:** none directly (reliability).
- **Effort:** 30 min. **Next action:** none. **Status:** Resolved (before/after count).

### BL-002 — No evaluation-runner harness (≥25 intents)
- **Description:** Part J asks to run ≥25 sample intents and capture success/violations/tool-calls/latency/cost. Only identity provisioning (`services/evaluation.py`) exists; no harness/script.
- **Evidence:** `scripts/` contains only `audit_dataset.py`, `import_dataset.py`.
- **Severity:** High. **Points affected:** evaluation reproducibility, “testing” rubric.
- **Effort:** 1–2 days. **Next action:** add `scripts/run_evaluation.py` that mints an eval token, drives the 8 MCP tools over intents, records metrics (latency, tool-call count, violations), and writes a JSON/CSV report.
- **Status:** Open.

### BL-003 — Dedicated test: ambiguous request → clarification
- **Description:** Clarification behaviour is implemented but has no dedicated test.
- **Evidence:** G5 in the smoke report. **Severity:** Low. **Points affected:** low.
- **Effort:** 2 h. **Next action:** add an agent test asserting a clarifying assistant turn without tool calls.
- **Status:** Deferred.

### BL-004 — Dedicated test: multi-turn context retention
- **Description:** Context is persisted per conversation but no end-to-end multi-turn agent test exists.
- **Evidence:** G4. **Severity:** Low. **Effort:** 2 h.
- **Next action:** add a two-turn test asserting turn 2 sees turn 1’s tool result. **Status:** Deferred.

### BL-005 — “Missing confirmation id” placement test
- **Description:** Covered only implicitly by schema validation.
- **Evidence:** E11. **Severity:** Low. **Effort:** 30 min.
- **Next action:** add an explicit test for `place_order` with no confirmation id. **Status:** Deferred.

---

## Partially implemented requirements

### BL-006 — Frontend history UI has no automated tests
- **Description:** 5-recent list, View all, selection/continuation, New chat, active highlight, mobile sheet exist but are verified only by typecheck/build + code inspection.
- **Evidence:** G13/G14; there is no frontend test runner in the repo.
- **Severity:** Medium. **Points affected:** UX rubric, regression risk.
- **Effort:** 1 day. **Next action:** add Vitest + React Testing Library with a mocked `conversationApi`.
- **Status:** Open.

### BL-007 — Browser-based state verification
- **Description:** Loading/empty/error/success, refresh persistence and responsive layouts not exercised in a browser.
- **Evidence:** K4/K5/K6. **Severity:** Medium. **Effort:** 4 h manual or Playwright.
- **Next action:** manual pass or add Playwright smoke. **Status:** Open.

---

## Missing features

### BL-008 — No README.md / ARCHITECTURE.md
- **Description:** No root README or architecture doc; only `docs/DATASET_AUDIT.md` and `frontend/README.md`.
- **Severity:** High (submission polish / onboarding). **Points affected:** documentation rubric.
- **Effort:** 4 h. **Next action:** document setup, env vars, run/test commands, MCP contract, and security model.
- **Status:** Open.

### BL-009 — No backend/frontend containerization
- **Description:** `docker-compose.yml` runs the database only; no Dockerfile for API/SPA.
- **Evidence:** no `Dockerfile*` in repo. **Severity:** Medium. **Points affected:** deployment rubric.
- **Effort:** 1 day. **Next action:** add multi-stage Dockerfiles + compose services. **Status:** Deferred.

### BL-010 — No production static hosting of the SPA
- **Description:** Backend does not mount/serve the built `frontend/dist`; prod serving unverified.
- **Evidence:** K8. **Severity:** Medium. **Effort:** 4 h.
- **Next action:** serve `dist` via a static host or FastAPI `StaticFiles`. **Status:** Deferred.

---

## UX improvements

### BL-011 — No optimistic/next-token streaming of assistant text
- **Description:** Assistant text arrives as a single `assistant_message` event; no token streaming.
- **Severity:** Low. **Effort:** 1–2 days. **Next action:** stream provider deltas. **Status:** Deferred.

### BL-012 — Conversation titles are heuristic only
- **Description:** Titles use a deterministic first-message window; long messages may drop a leading diet/budget token.
- **Severity:** Low. **Effort:** 2 h. **Next action:** optionally weight constraint tokens. **Status:** Deferred.

---

## Performance improvements

### BL-013 — Conversation list loads all rows up to limit with per-row backfill
- **Description:** `GET /api/conversations` backfills titles lazily; fine at current scale.
- **Severity:** Low. **Effort:** 4 h. **Next action:** index `conversations(user_id, updated_at)` if needed. **Status:** Deferred.

---

## Security hardening

### BL-014 — Confirm `.env` never committed (verified) + rotate dev keys
- **Description:** `.env` correctly gitignored; only `.env.example` tracked. Verified no secret tracked.
- **Evidence:** `git ls-files` section 3. **Severity:** Low. **Effort:** —
- **Next action:** keep keys out of git; rotate before any deploy. **Status:** Resolved (verified).

### BL-015 — Rate limiting / abuse protection on auth & eval endpoints
- **Description:** No application-level rate limiting on `/api/auth/*` or `/api/eval/token`.
- **Severity:** Medium. **Effort:** 1 day. **Next action:** add a limiter or reverse-proxy rule. **Status:** Deferred.

---

## Deployment improvements

### BL-016 — Environment/migration runbook
- **Description:** No documented migration/deploy procedure.
- **Severity:** Medium. **Effort:** 4 h. **Next action:** document `alembic upgrade head`, seeding, and health checks. **Status:** Open.

---

## Nice-to-have bonus features

### BL-017 — MCP Inspector evidence capture
- **Description:** External verification currently uses `fastmcp.Client`; capturing MCP Inspector output/screenshots would strengthen the submission.
- **Severity:** Low. **Effort:** 2 h. **Next action:** record Inspector session. **Status:** Deferred.

### BL-018 — Cost/token accounting per turn
- **Description:** Provider `usage` is captured but not surfaced as cost metrics.
- **Severity:** Low. **Effort:** 1 day. **Next action:** persist usage and report totals. **Status:** Deferred.
