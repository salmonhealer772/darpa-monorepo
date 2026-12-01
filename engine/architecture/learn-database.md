# `darpa-mmm-learn` — database hookup

**Date: 2026-11-29** · **Companion:** `learn-SDD.md` (this doc is the data-plumbing half; the SDD is the logic half)
**All schemas below were read live from `darpa-pipeline.darpa` on 2026-11-29**, not from the tbls docs (which are stale — they predate `daily_contribution_margin` and the attribution table).

The learn job is **read-heavy**: it reads four tables, fits a model, and writes to GCS plus one (not-yet-built) table. It never writes to Google Ads and never mutates any source table.

---

## Reads (inputs)

### 1. `darpa.daily_google_ads` — the training spend (`X`)

| column | type | use |
|---|---|---|
| `date` | DATE | the day |
| `campaign_id` | STRING | the channel key (the 8 model channels are values of this column) |
| `spend` | FLOAT64 | spend for that campaign-day |
| `campaign` | STRING | campaign name (not used by the model) |
| `status`, `impressions`, `clicks`, `data_quality` | — | not used by the model |

**Grain:** one row per `(date, campaign_id)`. `features.py` pivots this to one column per campaign, one row per day.

### 2. `darpa.daily_meta` — the read-only Meta channel

| column | type | use |
|---|---|---|
| `date` | DATE | the day |
| `spend` | FLOAT64 | account-level Meta spend |
| `account_id` | STRING | (there is one account; not used) |

**Grain:** one row per `(date, account_id)`. `features.py` sums this to one `meta` column.

### 3. `darpa.daily_contribution_margin` — the training target (`y`)

| column | type | use |
|---|---|---|
| `date` | DATE | the day (booking-created date, office calendar) |
| `contribution_margin` | FLOAT64 | profit for that booking — the target `y` |
| `booking_created_at_source` | STRING | **filter** — exclude `'derived_min_ingested_at'` (keep `clientcoSearchBookings` + `close_won_date`) |
| `booking_number` | STRING | join key to the attribution table |
| `brand_id`, `booking_created_at`, `revenue`, `cost`, `contribution_margin_clientco`, `contribution_margin_close`, `passengers`, `legs`, `data_quality` | — | present, not used by the model |

**Grain:** one row per `(date, brand_id, booking_number)` — one row per group reservation. `contribution_margin` = `contribution_margin_clientco + contribution_margin_close`.

### 4. `darpa.clientco_booking_google_ads_attribution` — the direct-attribution anchor

| column | type | use |
|---|---|---|
| `campaign_id` | STRING | which campaign drove the booking (the anchor key) |
| `booking_number` | STRING | join key → `daily_contribution_margin.booking_number` |
| `attribution_status` | STRING | **filter** — keep only `'attributed'` |
| `ga4_purchase_revenue_usd` | NUMERIC | GA4's own revenue (NOT used for margin — we join to `daily_contribution_margin` for real margin) |
| `purchase_date`, `transaction_id`, `ga4_property_ids`, `ga4_sources`, `campaign_name`, `client_ids`, `guest_names`, `activities`, `tour_dates`, `revenue_conflict` | — | present, not used by the anchor |

**Grain:** one row per GA4 `transaction_id`. **Join:** `attribution.booking_number = daily_contribution_margin.booking_number` (inner), filtered to `attribution_status = 'attributed'`, to get **attributed profit per campaign**.

---

## Writes (outputs)

### `darpa.model_artifacts` — **TO BUILD** (does not exist yet)

One summary row per channel per run. Planned schema (the `learn-SDD.md` §8 contract):

| column | type | meaning |
|---|---|---|
| `run_id` | STRING | which fit produced this row |
| `channel` | STRING | campaign_id (or `meta`) |
| `coefficient` | FLOAT64 | posterior mean of the channel effect |
| `coefficient_ci_low` / `coefficient_ci_high` | FLOAT64 | credible interval |
| `saturation_param` | FLOAT64 | diminishing-returns curvature |
| `adstock_param` | FLOAT64 | carry-over decay |
| `attribution_n` | INT64 | attributed bookings used for the anchor (0 = default prior) |
| `bias_direction` | STRING | over-credit / under-count / unmeasured |
| `identifiable` | BOOL | from the blind-channel diagnostic |
| `trained_at` | TIMESTAMP | when the fit completed |

Also written (not a table): the fitted model + trace to **GCS** `gs://darpa-mmm-artifacts/mmm/artifacts/<run_id>/`, plus a `latest` pointer.

---

## Data-flow summary

```
daily_google_ads ─┐
daily_meta ───────┼─► features.py ─► X (9 channels × ~1100 days), y (profit/day)
daily_contribution_margin ─┘                          │
                                                      ▼
clientco_booking_google_ads_attribution ─► apply_attribution_priors ─► build_mmm ─► fit
                                                                               │
                                                      GCS (model+trace) + model_artifacts ◄─┘
```

**What does NOT exist yet, and where it comes from:**
- `model_artifacts` — created by this job's first run (CREATE TABLE IF NOT EXISTS).
- `daily_contribution_margin` — materialized by the `act` job's `builder` step (this job only reads it).
- `clientco_booking_google_ads_attribution` — populated by CK's `clientco-booking-google-ads-attribution` Cloud Run job (this job only reads it).
