# GA4 event-data retention — state and change record

Standard GA4 properties (all four clientco properties are `GOOGLE_ANALYTICS_STANDARD`, no 360)
retain event data for at most **14 months**. A property left at `TWO_MONTHS` silently
discards event data after ~60 days, which caps how far back a Data-API re-pull (into
BigQuery `darpa.daily_ga4`) can reach.

**Recorded:** 2026-11-20 (change applied and read back).
**Change:** `properties/REDACTED` (clientco) `dataRetentionSettings.eventDataRetention`
`TWO_MONTHS` → `FOURTEEN_MONTHS`. `userDataRetention` was already `FOURTEEN_MONTHS` and was not touched.

## Retention state after the change (all four at the ceiling)

| Brand | Property ID | eventDataRetention | userDataRetention |
|---|---|---|---|
| Adventure Co | REDACTED | FOURTEEN_MONTHS | FOURTEEN_MONTHS |
| clientco | REDACTED | FOURTEEN_MONTHS | FOURTEEN_MONTHS |
| Wine Tours | REDACTED | FOURTEEN_MONTHS | FOURTEEN_MONTHS |
| clientco | REDACTED | FOURTEEN_MONTHS (was TWO_MONTHS) | FOURTEEN_MONTHS |

## Read-back proof

```
--- clientco (property REDACTED) HTTP 200
{"eventDataRetention": "FOURTEEN_MONTHS",
 "name": "properties/REDACTED/dataRetentionSettings",
 "resetUserDataOnNewActivity": true,
 "userDataRetention": "FOURTEEN_MONTHS"}
```

## Two things this change does NOT do

1. **It does not restore purged rows.** Extending retention preserves *future* event data
   and widens *future* Data-API re-pull reach. Anything CTB discarded under `TWO_MONTHS`
   before this change is gone; it cannot be recovered from GA4.
2. **It required no backfill.** `darpa.daily_ga4` was already populated ~3 years deep for
   every brand, so there was no aggregate hole to re-pull. Nothing was re-pulled, nothing
   was backfilled, and no raw `events_*` export was touched.

## `darpa.daily_ga4` depth (read-only verification, no writes)

```
SELECT brand, MIN(date) min_d, MAX(date) max_d, COUNT(*) n
FROM `darpa-pipeline.darpa.daily_ga4` GROUP BY brand ORDER BY brand
```

| brand | min_d | max_d | n |
|---|---|---|---|
| Adventure Co | 2023-11-18 | 2026-11-19 | 9,533 |
| clientco | 2023-11-19 | 2026-11-18 | 3,124 |
| clientco | 2023-11-18 | 2026-11-19 | 7,607 |
| Wine Tours | 2023-11-18 | 2026-11-19 | 6,714 |

Total 26,978 rows across 4 brands.

### Day-level coverage note

Counting distinct dates against the calendar span shows Adventure Co and clientco
are gapless (1098/1098 days), while Wine Tours is missing 2 days (2024-09-24, 2024-09-25)
and clientco is missing 10 days:

```
CTB:        2023-12-24, 2023-12-31, 2024-03-10, 2024-04-07, 2024-05-18,
            2024-07-06, 2024-12-20, 2025-01-11, 2025-03-23, 2025-05-03
Wine Tours: 2024-09-24, 2024-09-25
```

These are scattered single days (the only adjacent pair is the Wine Tours gap) on off-season
and holiday dates for low-volume brands. The two gapless brands carry rows on every one of
those dates, so the pipeline itself ran — the pattern is consistent with zero-traffic days
for that property rather than a pipeline hole. This is a judgement from the aggregate table
only; confirming against raw events is out of scope here and belongs to the GA4 gap ledger.

## Re-running

```bash
# read-only: current retention for all four properties
python3 ga4/extend_property_retention.py --list

# inspect before changing
python3 ga4/extend_property_retention.py --property REDACTED --dry-run

# apply (idempotent; no-ops when already at target)
python3 ga4/extend_property_retention.py --property REDACTED --to FOURTEEN_MONTHS
```

Service-account key with the `analytics.edit` scope, passed via `--key-file` or `$GA4_SA_KEY`.
