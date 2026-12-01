# GA4 raw vs aggregate coverage — the gap ledger

`darpa._raw_export_ledger` is the canonical answer to "where does raw event data start, and
where does aggregate data start, per brand?" — so the permanently-lost raw window is a
recorded fact instead of an assumption.

**Why it is needed.** GA4's native BigQuery export is forward-only: an `analytics_<property_id>`
dataset only holds `events_YYYYMMDD` tables from the moment that property's BigQuery link was
created. `darpa.daily_ga4` reaches back years. Between the two lies a window that exists in
aggregate and does not exist at event level — and it will never be event-level again.

## Table

`darpa-pipeline.darpa._raw_export_ledger`, one row per brand:

| column | meaning |
|---|---|
| `property_id` | GA4 numeric property id |
| `brand` | clientco brand |
| `dataset` | raw dataset, `analytics_<property_id>` |
| `first_expected_date` | Pacific date the BigQuery link was created — the earliest raw day possible under forward-only export |
| `first_present_date` | earliest `events_YYYYMMDD` daily table actually present in the raw dataset (NULL if none yet) |
| `aggregate_min_date` | `MIN(date)` for that brand in `darpa.daily_ga4` |
| `link_created_at` | `createTime` of the GA4 `bigQueryLink` (Admin API) |
| `notes` | permanent losses / recoveries / caveats, stated explicitly |
| `recorded_at` | when the row was seeded |

## Current coverage (recorded 2026-11-20)

All four BigQuery links were created within 8 seconds of each other on **2026-11-18T09:49Z**,
and every brand's raw floor is **2026-11-17** — GA4 backfilled the prior day into each dataset.
Aggregate history reaches **2023-11-18/19** for all four brands. So the aggregate-only window
is ~2023-11-18 → 2026-11-16: comparable revenue trending exists, per-event detail does not.

## One correction to the dispatch premise

B5c was drafted expecting clientco's `events_20261117` to be a permanent casualty (its
first daily load was denied `bigquery.jobs.create` between two permission grants). Live state
does not support that: the table exists with 1,678 rows, written after `events_20261118`. The
ledger records the live fact and flags the discrepancy in `notes` rather than copying the
expected gap in. Re-check before anyone quotes "Nov 17 was lost" downstream.

## Re-running

```bash
python3 ga4/raw_export_ledger.py --dry-run   # read live state, print rows, write nothing
python3 ga4/raw_export_ledger.py             # create table if absent + MERGE one row per brand
python3 ga4/raw_export_ledger.py --show      # read back the ledger
```

Every value is read live — `analytics_<id>.__TABLES__` for tables and their creation times,
`darpa.daily_ga4` for the aggregate floor, the Admin API `bigQueryLinks` for the link
creation time. No date is hard-coded, so a re-run after new export days land moves
`first_present_date` only if the raw floor actually moves.
