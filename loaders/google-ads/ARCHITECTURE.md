# darpa-google-ads-loader — Architecture

Hourly Cloud Run job that pulls **Google Ads spend** (per campaign, per day) via the Google Ads API and upserts it into BigQuery, so DARPA holds a live Google Ads spend series next to GA4 and Meta.

## Data flow

```
Google Ads API (v26) ──→ Cloud Run job (hourly) ──→ BigQuery `darpa.daily_google_ads`
```

## Source

- **API:** `https://googleads.googleapis.com/v26` (GAQL `googleAds:search`)
- **Customer ID:** `REDACTED` (single shared account across all four brands)
- **Auth:** service account `redacted@example.com`, RS256 JWT-bearer, scope `https://www.googleapis.com/auth/adwords`. Explorer access (already granted). The SA key itself is the `darpa-google-ads-key` secret, which belongs to `clientco-marketing@REDACTED`.
- **Pull:** `SELECT segments.date, campaign.id, campaign.name, campaign.resource_name, campaign.status, metrics.cost_micros, metrics.impressions, metrics.clicks FROM campaign WHERE segments.date BETWEEN 'YYYY-MM-DD' AND 'YYYY-MM-DD'`
- **Gotchas:** v26 only (`v17`–`v22` are dead). The `developer-token` header is inert (send a dummy or omit). `pageSize` is **not** supported on `search`. Use explicit date ranges — the `DURING` literal only accepts fixed values like `LAST_30_DAYS`.

## Destination

- **Project:** `darpa-pipeline`
- **Dataset:** `darpa`
- **Table:** `daily_google_ads`
- **Schema:** `date DATE, campaign STRING, status STRING, spend FLOAT, impressions INTEGER, clicks INTEGER, campaign_id STRING`

`campaign_id` was **appended** (2026-11-20) rather than inserted next to `campaign`, so positional readers of the first six columns keep working. `SELECT *` consumers gain one trailing column — anything that builds a positional tuple from `SELECT *` must be updated.

`dim_google_ads_campaign` (`campaign_id STRING, campaign STRING, resource_name STRING, status STRING`) holds the full 53-campaign dimension from GAQL: 35 paused, 9 enabled, 9 removed. It is a convenience table for joins/backfills; the loader does not read it (it carries the id in the payload).

## Credentials (Secret Manager)

- Secret **`darpa-google-ads-key`** — the full service-account JSON key file content. The job reads it from Secret Manager at runtime and builds the JWT in-process (never baked into the image).
- Secret **`darpa-meta-token`** — not used by this loader (Meta loader only).

## Deployment

- **Cloud Run job:** `darpa-google-ads-loader`, region `us-west1`.
- **Schedule:** Cloud Scheduler, every hour (`0 * * * *`).
- **Trigger:** Scheduler → HTTP POST → Cloud Run jobs API `run` endpoint (OAuth).

## Idempotency

Google Ads is daily-granularity. Each run pulls the **last 3 days** and MERGEs into BigQuery keyed on **`(date, campaign_id)`**, so re-runs are idempotent and intraday runs refresh today's numbers without duplicating history.

Three guards keep duplicates out, in order:

1. **Stable key.** `campaign.id` is immutable for the life of a campaign; `campaign.name` is not (renames are routine).
2. **In-code dedupe.** `dedupe_rows()` collapses the fetched payload to one row per `(date, campaign_id)` before anything is staged. Byte-identical copies are collapsed silently; the *same key with different numbers* raises `ConflictingDuplicateError` — a conflict is never resolved by silently picking one.
3. **Post-merge assertion.** `assert_unique()` re-queries the merged window and fails the run if any `(date, campaign_id)` appears more than once. The check retries briefly (a concurrent writer can race it) and then raises `DuplicateKeyError`.

If the target table recently received rows through the legacy streaming API, BigQuery refuses the MERGE (`would affect rows in the streaming buffer`). The job now retries that specific error with exponential backoff (`MERGE_RETRIES`, default 4; `MERGE_RETRY_DELAY_SECONDS`, default 60) and fails loudly if the buffer never clears.

> **Removed 2026-11-20:** the old fallback did a `CREATE OR REPLACE TABLE ... AS SELECT` over the whole table. That was the mechanism that re-published bad history, and it would silently drop partitioning if the table ever gains any. It is gone; there is no full-table rewrite path in the loader.

### Window timezone

The window end is **today in the ad account's timezone** (`REPORT_TIMEZONE`, default `America/Los_Angeles`), not `datetime.date.today()` in UTC. The account reports in Pacific; a UTC-derived window asks for a day that has not happened locally yet and shifts the last day.

## History cleanup (one-off, 2026-11-20)

`daily_google_ads` carried 269 duplicate `(date, campaign)` rows — 8,415 rows for 8,146 distinct keys, all byte-identical, on 36 dates 30 days apart (2023-12-18 → 2026-11-02). They came from an overlapping chunked backfill (off-by-one on 30-day windows, append-only write), not from a name collision: a full-range GAQL pull returns exactly one row per date+campaign.

Fixed by a snapshot-protected swap:

- Snapshot: `darpa.daily_google_ads_snapshot_20261120T0059Z` (8,415 rows, schema identical, byte-identical content — restore with `bq cp -f`).
- Guards before the swap: 0 conflicting duplicate payloads, 0 campaign names unresolvable to an id, 0 names mapping to >1 id.
- Staging build: one row per `(date, campaign)` + `campaign_id` from `dim_google_ads_campaign`; verified 8,146 rows / 8,146 distinct keys / 0 null ids.
- Swap: `CREATE OR REPLACE TABLE` (atomic), then re-verified.
- Result: 8,415 → 8,146 rows, raw spend $92,167.77 → $89,180.99 (the removed copies carried $2,999.19 of double-counted spend).

## Runtime service account

- `redacted@example.com` (same project as the job)
  - `roles/bigquery.dataEditor`, `roles/bigquery.jobUser`
  - `roles/secretmanager.secretAccessor` on the `darpa-google-ads-key` secret
  - `roles/run.invoker` (so the Scheduler identity can call `jobs:run`)

> **Why not `clientco-marketing@REDACTED`?** That SA lives in a
> different project, and the organization enforces
> `constraints/iam.disableCrossProjectServiceAccountUsage` (`enforced: true`).
> Cloud Run and Cloud Scheduler therefore reject it with
> `Permission 'iam.serviceaccounts.actAs' denied` even when the caller holds
> `iam.serviceAccounts.actAs` (verified with `testIamPermissions`). The
> same-project `darpa-loader` SA holds the equivalent roles with narrower scope.
> If the org policy is ever relaxed, switching back is a single `gcloud run jobs
> deploy --service-account=...` — no code change.
