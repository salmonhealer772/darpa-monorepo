# 04 — Warehouse model (shared brand dimension + unified view)

Built by **B2** (and `dim_google_ads_campaign` by B3). Lives in the `darpa` dataset. Additive `CREATE` only — nothing here writes to the three `daily_*` tables.

## Why it exists

Before this, the three sources couldn't be joined: GA4 had a `brand` column (1:1 with `property_id`), Google Ads had only campaign names, Meta had only an account id. The dims + view give every source one shared brand list and a single wide daily view.

## Brand ids

| id | brand | parent | business_model |
|---|---|---|---|
| 0 | UNALLOCATED | — | — |
| 1 | Adventure Co | — (parent) | ECOMMERCE |
| 2 | clientco | 1 | ECOMMERCE |
| 3 | Wine Tours | 1 | ECOMMERCE |
| 4 | clientco | 1 | LEAD_GEN |

clientco is `LEAD_GEN` (sells by call/quote, no online revenue) — its $0 GA4 revenue is structural, not a broken pipe.

## Objects

| Object | Key | Notes |
|---|---|---|
| `dim_brand` | `brand_id` | 4 brands + UNALLOCATED |
| `dim_ga4_property` | `property_id` | property → brand_id |
| `dim_campaign` | `campaign_id` | Google Ads campaign → brand_id, with `confidence` + `allocation_pct` |
| `dim_google_ads_campaign` | `campaign_id` | campaign_id → name/status (B3) |
| `vw_daily_performance` | `(date, brand_id)` | wide view: GA4 outcomes + Ads spend + Meta spend side by side |

## The three judgement calls (read before trusting any number)

1. **Meta is entirely `brand_id = 0`.** The Meta loader is account-level (`act_REDACTED`) — no campaign, no brand. Attributing it to brands would be fabrication. A per-brand Meta number needs a campaign-level Meta loader first.
2. **`clientco Tour Center` is UNALLOCATED** despite ~$12k of 3-year spend — a storefront nobody can identify. Guessing would put real money in the wrong column.
3. **`clientco Winery Tour` → Wine Tours is `LOW` confidence** (~$8.5k). Name says wine; history leans Adventure Co. Re-check with the owner.

## Campaign map (10 campaigns with spend)

| campaign_id | campaign | brand | confidence |
|---|---|---|---|
| 806052465 | Wine Tours | Wine Tours | HIGH |
| 9222446295 | clientco Winery Tour | Wine Tours | LOW |
| 19760378769 | clientco.com | clientco | HIGH |
| 14541808 | clientco | clientco | HIGH |
| 21434214431 | Website traffic-Search-clientco | clientco | HIGH |
| 21386379987 | Website traffic Display-clientco | clientco | HIGH |
| 12143548 | Activities and Tours | Adventure Co | MEDIUM |
| 51897508 | Outdoor Ed | Adventure Co | MEDIUM |
| 21366937104 | clientco_Website traffic-Performance | Adventure Co | MEDIUM |
| 1001110748 | clientco Tour Center | UNALLOCATED | MEDIUM |

`allocation_pct` is 1.0 everywhere today; it exists so a campaign serving two brands can be split later without changing the view's grain.

## View semantics that bite

- **Spine, not inner join** — `vw_daily_performance` is calendar × `dim_brand`, so a channel-day with no data shows an explicit `0` with `*_reported = FALSE` (never a missing row).
- **`ga4_active_users` is a daily unique and NOT additive** — it's the largest single-channel active-user count for the brand-day (a floor). Do not `SUM` it.
- **Dedupe on read** — both Ads and Meta are `SELECT DISTINCT`-ed on their full row before aggregation, so the view is correct regardless of source dupes.
- **Unknown campaign ids fall to `brand_id = 0`**, never a dropped row — new campaigns stay visible until mapped.

## Reproduce

`bash warehouse/apply.sh` (on the host, activates the SA key). Every file is `CREATE OR REPLACE`, so the script is idempotent — run the whole thing, not a bare `*_rows.sql` (that would append duplicate dim rows).
