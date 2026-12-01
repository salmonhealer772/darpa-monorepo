# 02 — Data layer (BigQuery)

Project `darpa-pipeline`. Everything queryable with `bq query --project_id=darpa-pipeline --use_legacy_sql=false`.

## Datasets

| Dataset | Purpose |
|---|---|
| `darpa` | The aggregate "3 pipes" + staging + the warehouse (dims + view + ledger). |
| `darpa_ops` | Data-quality check results (monitoring). |
| `analytics_REDACTED` | Raw GA4 event export — Adventure Co |
| `analytics_REDACTED` | Raw GA4 event export — clientco |
| `analytics_REDACTED` | Raw GA4 event export — Wine Tours |
| `analytics_REDACTED` | Raw GA4 event export — clientco |

The `analytics_*` datasets are written by GA4's **native** BigQuery export (forward-only, daily + streaming). Each holds `events_YYYYMMDD` tables plus an `events_intraday_*` streaming buffer.

## The aggregate tables (`darpa`)

These are the "3 pipes" — one aggregate table per source, refreshed hourly by a Cloud Run loader.

| Table | Grain | Loader | Notes |
|---|---|---|---|
| `daily_ga4` | `(date, property_id, brand, channel)` | `darpa-ga4-loader` | sessions, active_users, revenue, key_events |
| `daily_google_ads` | `(date, campaign_id)` | `darpa-google-ads-loader` | spend, impressions, clicks (+ `campaign` name, `status`) |
| `daily_meta` | `(date, account_id)` | `darpa-meta-loader` | spend, impressions, clicks (account-level) |

Current depth (2026-11-20): `daily_ga4` spans ~2023-11-18 → 2026-11-19 for all four brands (26,978 rows); `daily_google_ads` ~2023-11-18 → present (8,415 rows, deduped); `daily_meta` 2023-10-19 → 2026-09-30 (462 rows — winter is genuinely $0).

## Staging / capture

| Table | Purpose |
|---|---|
| `meta_history_raw` | **B1.** Full recoverable Meta history, frozen before the 37-month wall erases it (462 rows / $24,266.63, 2023-10-19 → 2026-09-30). Idempotent MERGE on `(date, account_id)`. |

## Warehouse objects (`darpa`)

| Object | Kind | Grain | Purpose |
|---|---|---|---|
| `dim_brand` | table | `brand_id` | 4 brands + `brand_id = 0 UNALLOCATED` |
| `dim_ga4_property` | table | `property_id` | property → brand |
| `dim_campaign` | table | `campaign_id` | Google Ads campaign → brand (+ confidence, allocation) |
| `dim_google_ads_campaign` | table | `campaign_id` | campaign_id → name/status (built by B3) |
| `vw_daily_performance` | view | `(date, brand_id)` | GA4 outcomes + Ads spend + Meta spend side by side |
| `_raw_export_ledger` | table | `property_id` | raw-vs-aggregate coverage per brand |

See `04-warehouse.md` for the model and the judgement calls.

## Snapshot/backup tables (kept for reversibility)

`daily_google_ads_snapshot_20261120T0059Z`, `daily_meta_snapshot_20261120T0100Z`, `daily_meta_dedup_20261120T0100Z` — pre-fix snapshots from B3/B4's snapshot-first dedupe. Safe to retain as rollback points; not read by anything live.

## Monitoring (`darpa_ops`)

| Object | Kind | Purpose |
|---|---|---|
| `dq_results` | table | one row per check per hourly run (freshness, uniqueness, volume, write-heartbeat) |
| `v_current_status` | view | latest rollup → feeds the `/status` endpoint |

See `06-monitoring.md`.

## Why BigQuery (design note)

The native GA4→BigQuery export is the only way to hold **event-level** data (with `user_pseudo_id`) past GA4's 14-month retention ceiling, and it's effectively free at this scale (~350k events/yr). The Data API only returns aggregates; BigQuery holds event-level forever. Full decision: `../architecture.md` §2.
