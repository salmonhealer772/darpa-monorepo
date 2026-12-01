# warehouse — shared brand dimension, mapping tables, unified daily view

Engineer: hermes2 (B2). Dataset: `darpa` in `darpa-pipeline`.

Before this, the three sources could not be joined: GA4 had a `brand` column,
Google Ads had only campaign names, Meta had only an account id. This directory
creates the shared key and the wide view that lines the sources up.

## Objects created

| object | kind | grain | purpose |
|---|---|---|---|
| `darpa.dim_brand` | table | `brand_id` | 4 real brands + `brand_id = 0 UNALLOCATED` |
| `darpa.dim_ga4_property` | table | `property_id` | GA4 property -> `brand_id` |
| `darpa.dim_campaign` | table | `campaign_id` | Google Ads campaign -> `brand_id`, with `confidence` + `allocation_pct` |
| `darpa.vw_daily_performance` | view | `(date, brand_id)` | GA4 outcomes + Ads spend + Meta spend side by side |

`darpa.dim_google_ads_campaign` (campaign_id -> name/status) already existed from
B3 and is **not** modified here; `dim_campaign` keys on it by `campaign_id`.

Additive only: no `ALTER`, no writes to `daily_ga4`, `daily_google_ads`,
`daily_meta`, no loader or GA4-export changes.

## Apply

```bash
bash apply.sh          # on the host, as root; activates the clientco-marketing SA key
```

Every file is `CREATE OR REPLACE` (or an `INSERT` that immediately follows its own
`CREATE OR REPLACE`), so the script is idempotent. Run the whole script — running a
bare `*_rows.sql` will append duplicate dim rows.

`apply.sh` takes the SA key from `SA_KEY` (default
`/srv/nov18/creds/clientco-marketing-key.json`).

## Brand ids

| id | brand | parent | business model |
|---|---|---|---|
| 0 | UNALLOCATED | — | not a brand |
| 1 | Adventure Co | — (it is the parent) | ECOMMERCE |
| 2 | clientco | 1 | ECOMMERCE |
| 3 | Wine Tours | 1 | ECOMMERCE |
| 4 | clientco | 1 | LEAD_GEN |

clientco is `LEAD_GEN`: it sells by call/quote, so GA4 revenue is 0 by
nature and must not be read as "this brand is worth nothing".

## The three judgement calls (read these before trusting the numbers)

1. **Meta is entirely `brand_id = 0`.** The Meta loader is account-level
   (`act_REDACTED`) — it has no campaign and no brand. Attributing it to brands
   would be fabrication, so it is exposed as unallocated. A per-brand Meta number
   requires a campaign-level Meta loader first.
2. **`clientco Tour Center` is left at `brand_id = 0`** despite ~$12k of 3-year
   spend. It is a storefront nobody on the team can identify; guessing a brand would
   put real money in the wrong column. Resolve with the owner, then update
   `06_dim_campaign_rows.sql`.
3. **`clientco Winery Tour` is `LOW` confidence -> Wine Tours.** The name says
   wine; the historical data leans Adventure Co. Mapped on the name, flagged `LOW`,
   worth ~$8.5k of 3-year spend, so it should be re-checked with the owner.

## View semantics that bite

- **Spine, not inner join.** The view is calendar × `dim_brand`, so a channel-day with
  no data shows an explicit `0` with `*_reported = FALSE`. It is never a missing row.
- **`ga4_active_users` is a daily unique and is NOT additive.** Aggregate data cannot
  recover a true cross-channel dedupe, so the column is the largest single-channel
  active-user count for the brand-day — a floor. Do not `SUM` it.
- **`*_reported`** flags are the only correct way to tell "zero" from "no data".
- **Meta stops 2026-09-30** — `meta_*` is 0 after that with `meta_reported = FALSE`.
  That is a real pipeline gap, not a view bug.
- **Dedupe on read.** `daily_google_ads` and `daily_meta` have carried duplicate
  `(date, campaign)` / `(date, account_id)` rows. Both sources are `SELECT DISTINCT`-ed
  on their full row before aggregation, so the view is correct whether or not those
  dupes exist. Fixing the source is B3/B4's job — this view does not depend on it.
- **Unknown campaign ids fall to `brand_id = 0`**, not to a dropped row, so new
  campaigns stay visible until they are mapped. Add the mapping in
  `06_dim_campaign_rows.sql` and re-run.

## Campaign map (10 campaigns that carry spend)

| campaign_id | campaign | brand | confidence |
|---|---|---|---|
| 806052465 | Wine Tours | 3 Wine Tours | HIGH |
| 9222446295 | clientco Winery Tour | 3 Wine Tours | **LOW** |
| 19760378769 | clientco.com | 4 clientco | HIGH |
| 14541808 | clientco | 2 clientco | HIGH |
| 21434214431 | Website traffic-Search-clientco | 2 clientco | HIGH |
| 21386379987 | Website traffic Display-clientco | 2 clientco | HIGH |
| 12143548 | Activities and Tours | 1 Adventure Co | MEDIUM |
| 51897508 | Outdoor Ed | 1 Adventure Co | MEDIUM |
| 21366937104 | clientco_Website traffic-Performance | 1 Adventure Co | MEDIUM |
| 1001110748 | clientco Tour Center | 0 UNALLOCATED | MEDIUM |

`allocation_pct` is 1.0 everywhere today. It exists so a campaign that genuinely
serves two brands can be split later without changing the view's grain.

Paused legacy campaigns that exist in `dim_google_ads_campaign` but have no rows in
`daily_google_ads` are deliberately **not** mapped — there is no data to attribute,
and guessing would be exactly the fabrication this pipeline is trying to avoid.

## Verify

```sql
SELECT * FROM `darpa.dim_brand` ORDER BY brand_id;

SELECT brand_name, ROUND(SUM(google_ads_spend),2) ads, ROUND(SUM(meta_spend),2) meta,
       ROUND(SUM(ga4_revenue),2) rev
FROM `darpa.vw_daily_performance` GROUP BY brand_name ORDER BY ads DESC;
```

The view's totals must equal the deduped source totals:

```sql
-- ads: view total == deduped daily_google_ads total
SELECT (SELECT ROUND(SUM(google_ads_spend),2) FROM `darpa.vw_daily_performance`) AS view_ads,
       (SELECT ROUND(SUM(spend),2) FROM (SELECT DISTINCT * FROM `darpa.daily_google_ads`)) AS src_ads;
```
