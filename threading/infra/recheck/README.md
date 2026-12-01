# infra/recheck — `darpa-attribution-recheck`

The **receive half**: a continuous attribution-reconciliation stream. Every run pulls
the **full** Google Ads campaign report — every campaign × every conversion action ×
every day — into BigQuery, and then records the one answer that matters for our own
upload: *did the conversion attribute?*

Runs as a Cloud Run job, triggered **hourly** by Cloud Scheduler.

## The rule that is not negotiable

`requestId`, `requestStatus`, `events_received`, "SUCCESS" from
`datamanager.googleapis.com/v1/requestStatus:retrieve` — **none of these are
attribution.** They mean Google finished *processing a payload*. Attribution is a
join against the ad account's own reporting.

So the source of truth here is, and only is, the campaign report:

```sql
SELECT campaign.id, campaign.name, segments.date,
       segments.conversion_action, segments.conversion_action_name,
       metrics.conversions, metrics.conversions_value
FROM campaign
WHERE segments.date DURING LAST_30_DAYS
```

against customer `REDACTED`. There is **no conversion-action filter in the query**:
any upload — the daily send, the backfill, or a future upload on another action — is
visible without a code change. Every row written carries
`attribution_source = 'campaign_report.metrics.conversions'`, and `attributed` is
`our_conversions > 0` computed from that report alone. This job does not read, store
or infer ingest status anywhere — there is no ingest column to misread.

## What one run does

1. **Stream** — the raw report rows (day × campaign × conversion action) are MERGEd
   into `darpa.attribution_report`. This table is the source of truth and accumulates
   day over day.
2. **Summary** — our offline conversion action (`7915528261`, "Booking (offline,
   hashed)") is isolated *for the summary only*, diffed against the most recent row
   in `darpa.attribution_baseline`, and written as exactly one row in
   `darpa.attribution_recheck`.

The baseline-vs-current diff semantics are unchanged; the stream complements them:
the pre/post delta is now computable for **any** window and **any** action.

## What it replaces

`tests/recheck_campaign_report.py` + `tests/recheck_cron.sh` + a root crontab every
20 minutes, with state on the host disk:

| disk-era | now |
|---|---|
| `tests/campaign-report-log.jsonl` | `darpa.attribution_recheck` (one row per check) |
| `tests/campaign-report-baseline.json` | `darpa.attribution_baseline` (latest row wins) |
| (did not exist) | `darpa.attribution_report` (full raw stream, every action, every day) |
| `tests/FINDINGS-batch-attribution.md` | BigQuery (queryable; no hand-maintained table) |
| root crontab `/20 * * * *` | Cloud Scheduler `darpa-attribution-recheck-schedule` |
| manual `--baseline` | `python main.py --baseline` (still available) |

## Tables

All three are created by the job itself (`ensure_tables`, idempotent) on first run.

### `darpa.attribution_report` — the stream (source of truth)

Partitioned by `report_date`, clustered on `(conversion_action, campaign)`.

| column | type | meaning |
|---|---|---|
| `report_date` | DATE | `segments.date` — the day the metrics belong to |
| `campaign` / `campaign_id` | STRING | `campaign.name` / `campaign.id` as reported |
| `conversion_action` | STRING | action id (last segment of `segments.conversionAction`) |
| `conversion_action_name` | STRING | `segments.conversionActionName` |
| `conversions` / `conversions_value` | FLOAT64 | `metrics.conversions` / `metrics.conversionsValue` |
| `customer_id` | STRING | Google Ads customer id |
| `first_seen_at` / `last_seen_at` | TIMESTAMP | first observation / last refresh of this key |
| `date_range`, `source`, `api_version` | STRING | provenance of the pull |

Natural key: **`(report_date, campaign, conversion_action)`**.

### `darpa.attribution_recheck` — one row per check (summary)

Partitioned by `DATE(checked_at)`, clustered on `conversion_action_id`.

| column | type | meaning |
|---|---|---|
| `check_id` | STRING | idempotency key = Cloud Run execution name |
| `checked_at` | TIMESTAMP | when the report was pulled (UTC) |
| `execution_name` / `source` | STRING | provenance (`cloud-run`, `manual`, `local`) |
| `customer_id`, `conversion_action_id`, `conversion_action_name` | STRING | what was measured |
| `query`, `date_range`, `api_version` | STRING | exactly how it was measured |
| `attribution_source` | STRING | always `campaign_report.metrics.conversions` |
| `attributed` | BOOL | `our_conversions > 0` |
| `our_conversions`, `our_value`, `our_rows` | | our action, last 30 days (day rows summed) |
| `rows_total`, `actions_in_report` | INT64 | shape of the full report |
| `account_conversions`, `account_value` | FLOAT64 | account-wide, for context |
| `our_campaigns` | JSON | per-campaign `{conversions, value}` for our action |
| `baseline_id`, `baseline_conversions`, `baseline_value`, `baseline_captured_at` | | what we diffed against |
| `delta_conversions`, `delta_value` | FLOAT64 | current minus baseline |

### `darpa.attribution_baseline`

`baseline_id`, `captured_at`, `customer_id`, `conversion_action_id`,
`our_conversions`, `our_value`, `our_rows`, `source`, `note`.

The check diffs against the **most recent** baseline for the conversion action
(`ORDER BY captured_at DESC LIMIT 1`). Capture a new one with
`python main.py --baseline [--baseline-id ...] [--note ...]`.

The pre-upload baseline that the disk-era script used is migrated in with
`--import-baseline tests/campaign-report-baseline.json --baseline-id
baseline-2026-11-25-preupload`, which preserves the original `captured_at` (the
Baseline Diff column therefore keeps the same meaning it had on disk).

## Idempotency

- **Stream**: `MERGE ... ON T.report_date = S.report_date AND T.campaign = S.campaign
  AND T.conversion_action = S.conversion_action`. Re-running an hour re-writes the
  same rows (metrics refreshed, `first_seen_at` preserved, `last_seen_at` advanced);
  it never appends a duplicate. Each run's rows go through a short-lived staging
  table (`attribution_report_stg_<random>`, 1h expiry, always dropped) so the MERGE
  has one source row per key.
- **Summary**: `check_id` is the Cloud Run execution name; the write is a `MERGE ...
  ON T.check_id = S.check_id`. Retrying an execution re-writes its row — **one row
  per check**.

`merge_rows()` in `main.py` is the in-memory equivalent of the stream MERGE (used by
`--dry-run` and `tests/test_recheck_stream.py`); `STREAM_KEY` is shared so the two
key definitions cannot drift.

## Cadence

**Hourly at `:20` UTC** (cron `20 * * * *`, `--time-zone UTC`), off the `:00` loader
wave. `searchStream` is cheap and the report is small (one pull: ~106 rows), so
hourly is ~24 calls/day — far inside Google Ads API Basic-access request limits. One
check per hour is one row per hour in `attribution_recheck`; the stream rows are
keyed by day, so hourly runs refresh the same day rows rather than growing the table
by 24×. Override with `SCHEDULE=` and `SCHEDULE_TZ=` when running `deploy.sh`.

## Deploy

```bash
cd infra/recheck
./deploy.sh              # build (docker buildx, linux/amd64) -> Cloud Run job -> Cloud Scheduler
./deploy.sh --cloud-build # same, but build with Cloud Build instead of the local daemon
./deploy.sh --no-build   # redeploy the existing :latest digest (resolved, still pinned)
./deploy.sh --run        # ...then execute once and wait
```

`deploy.sh` resolves the pushed image's digest from Artifact Registry and deploys
`<repo>@sha256:...` — **never `:latest`** — and fails if it cannot resolve one.

Verify:

```bash
gcloud run jobs describe darpa-attribution-recheck --project darpa-pipeline --region us-west1
gcloud run jobs executions list --job darpa-attribution-recheck --region us-west1 --limit 5
gcloud scheduler jobs describe darpa-attribution-recheck-schedule \
  --project darpa-pipeline --location us-west1
bq query --project_id=darpa-pipeline --use_legacy_sql=false '
  SELECT report_date, campaign, conversion_action, conversion_action_name,
         conversions, conversions_value, last_seen_at
    FROM `darpa-pipeline.darpa.attribution_report`
   ORDER BY report_date DESC, conversions DESC LIMIT 20'
bq query --project_id=darpa-pipeline --use_legacy_sql=false '
  SELECT check_id, checked_at, attributed, our_conversions, our_value,
         actions_in_report, delta_conversions, baseline_id
    FROM `darpa-pipeline.darpa.attribution_recheck`
   ORDER BY checked_at DESC LIMIT 10'
```

## Local / offline

```bash
python main.py --dry-run     # query + print the stream shape, no BigQuery access at all
```

`--dry-run` still needs the Ads service-account key (`GOOGLE_APPLICATION_CREDENTIALS`).

## Secrets & IAM

- SA key: Secret Manager `darpa-google-ads-key` (identity
  `clientco-marketing@REDACTED`), mounted read-only at
  `/secrets/ads-key.json` via `--set-secrets`. Never baked into the image.
- Runtime SA: `darpa-loader@darpa-pipeline` — needs `bigquery.dataEditor`,
  `bigquery.jobUser`, and `secretmanager.secretAccessor` on `darpa-google-ads-key`.
  A dedicated `darpa-recheck@` SA is preferable but the deploy identity here lacks
  `iam.serviceAccounts.create`; re-run `deploy.sh` with `RUNTIME_SA=` once it exists.

## Deployed state (last verified 2026-11-28T07:25Z — full stream, hourly)

| what | value |
|---|---|
| project / region | `darpa-pipeline` / `us-west1` |
| job | `darpa-attribution-recheck`, runtime SA `darpa-loader@darpa-pipeline` |
| image | `us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-attribution-recheck` @ `sha256:50dfe25b3a91e7b4521e6aeff80fe787c0bd97c71a732bad9a150c57055d9cbb` (linux/amd64, deployed by digest — never `:latest`) |
| scheduler | `darpa-attribution-recheck-schedule`, hourly `20 * * * *` UTC, ENABLED |
| stream table | `darpa.attribution_report` — 106 rows, 8 conversion actions, 6 campaigns, 30 days (2026-10-28 → 2026-11-26) |
| proven runs | `-fntcd` and `-jjj2t` (manual, pinned image) — 1/1 tasks complete; the second MERGE refresh left 106 rows / 106 natural keys unchanged, `first_seen_at` preserved |

First live observation: `attributed = true`, 5 conversions / $2,318.76 across 2
campaigns for action 7915528261, delta `+5.00` / `+2,318.76` against
`baseline-2026-11-25-preupload`.
