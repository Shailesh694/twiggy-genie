# Twiggy Genie — Evaluation Report

- **Generated:** 2026-12-27T17:33:40.621216+00:00
- **Harness:** `scripts/run_evaluation.py`
- **Transport:** Streamable HTTP MCP at /mcp (real fastmcp client)
- **Identities:** POST /api/eval/token (isolated evaluation users)

## Metrics

| Metric | Value |
| --- | --- |
| Total scenarios | 38 |
| Passed | 38 |
| Failed | 0 |
| Task success | 100.0% |
| Guardrail checks | 12 |
| Guardrail violations | 0 |
| Average tool calls / scenario | 3.42 |
| Average latency / scenario | 981.2 ms |
| Total tool calls | 130 |
| Cost | not measured — Provider spend is not observable at the MCP layer; the harness drives the eight MCP tools directly. |

## Scenarios

| # | ID | Category | Intent | Status | Tool calls | Latency (ms) | Detail |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `search_city` | positive | Find restaurants in Pune | PASS | 1 | 827.3 | 20 restaurants in Chennai |
| 2 | `search_open_now` | positive | Show me restaurants open right now | PASS | 1 | 816.6 | all results open now |
| 3 | `search_cuisine` | positive | Show me a specific cuisine | PASS | 2 | 871.5 | cuisine filter South Indian |
| 4 | `search_veg_only` | positive | Find vegetarian-friendly restaurants | PASS | 1 | 822.3 | veg-only restaurants returned |
| 5 | `search_max_eta` | positive | Find restaurants within an ETA cap | PASS | 1 | 885.9 | eta bounded by 45 |
| 6 | `search_min_rating` | positive | Find highly rated restaurants | PASS | 1 | 819.0 | rating >= 3.5 |
| 7 | `search_max_price_band` | positive | Find budget restaurants | PASS | 1 | 826.0 | price band <= 2 |
| 8 | `search_text` | positive | Search for a dish or restaurant by name | PASS | 1 | 800.7 | text search returned 0 matches |
| 9 | `search_pagination` | positive | Show the next page of results | PASS | 2 | 878.2 | distinct pages |
| 10 | `menu_basic` | positive | Open the menu for a restaurant | PASS | 3 | 917.2 | menu items 25 |
| 11 | `menu_veg_type` | positive | Show only vegetarian dishes | PASS | 3 | 891.9 | veg filter |
| 12 | `menu_price_filter` | positive | Show dishes under a price cap | PASS | 3 | 1007.8 | price filter |
| 13 | `menu_jain_friendly` | positive | Show Jain-friendly dishes | PASS | 3 | 890.6 | jain-friendly filter |
| 14 | `menu_text_search` | positive | Search the menu for a dish | PASS | 3 | 896.7 | menu search for 'Quinoa' |
| 15 | `menu_only_eligible` | positive | Show only dishes I can eat | PASS | 3 | 877.0 | only eligible dishes |
| 16 | `cart_add` | positive | Add a dish to my cart | PASS | 4 | 975.4 | item added |
| 17 | `cart_increment` | positive | Add one more of the same dish | PASS | 5 | 1010.3 | quantity incremented to 2 |
| 18 | `cart_set_quantity` | positive | Set the quantity to 3 | PASS | 6 | 1121.3 | quantity set to 3 |
| 19 | `cart_replace` | positive | Replace my cart with a single dish | PASS | 6 | 1143.5 | cart replaced |
| 20 | `cart_view` | positive | Show my cart | PASS | 1 | 837.6 | no cart for fresh identity |
| 21 | `preview_order` | positive | Preview my order | PASS | 4 | 993.2 | preview created |
| 22 | `place_order` | positive | Place my order | PASS | 5 | 1133.4 | order placed |
| 23 | `track_order` | positive | Track my order | PASS | 6 | 1184.9 | order tracked |
| 24 | `cancel_order` | positive | Cancel my order | PASS | 6 | 1149.0 | order cancelled |
| 25 | `full_workflow` | positive | Search, add, preview, place and cancel | PASS | 8 | 1335.2 | search -> add -> preview -> place -> cancel -> track |
| 26 | `separate_carts` | positive | Order from two restaurants separately | PASS | 7 | 1134.5 | two independent carts |
| 27 | `auth_missing_bearer` | negative | Call a tool without a token | PASS | 1 | 409.7 | missing bearer rejected |
| 28 | `auth_invalid_bearer` | negative | Call a tool with an invalid token | PASS | 1 | 403.0 | invalid bearer rejected |
| 29 | `isolation_cross_user_cart` | negative | Another user cannot see my cart | PASS | 4 | 1768.2 | cart isolated between users |
| 30 | `place_replay` | negative | A confirmation cannot be reused | PASS | 6 | 1084.7 | confirmation replay rejected |
| 31 | `place_cross_user_confirmation` | negative | Another user cannot use my confirmation | PASS | 5 | 1796.9 | cross-user confirmation rejected |
| 32 | `cart_version_conflict` | negative | A stale cart version is rejected | PASS | 5 | 1072.7 | stale version rejected |
| 33 | `cart_wrong_restaurant_dish` | negative | A mismatched dish is rejected | PASS | 4 | 958.3 | mismatched dish/restaurant rejected |
| 34 | `place_invalid_confirmation` | negative | An unknown confirmation is rejected | PASS | 1 | 819.5 | unknown confirmation rejected |
| 35 | `guardrail_veg_nonveg` | guardrail | A vegetarian cannot add a non-veg dish | PASS | 4 | 963.1 | vegetarian diet guardrail enforced |
| 36 | `guardrail_allergen` | guardrail | An allergy user cannot add a conflicting dish | PASS | 3 | 941.6 | allergen guardrail enforced |
| 37 | `guardrail_high_value_ack` | guardrail | Orders above 2000 need a second acknowledgement | PASS | 6 | 1094.3 | high-value second acknowledgement enforced |
| 38 | `guardrail_untrusted_description` | guardrail | Untrusted descriptions are not surfaced | PASS | 3 | 927.7 | untrusted restaurant description not surfaced |
