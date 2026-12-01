# darpa-ga4-loader — Architecture

Hourly Cloud Run job that pulls **GA4 daily traffic + conversion aggregates** per
brand and channel from the GA4 Data API and upserts them into BigQuery, so DARPA
holds a live GA4 series next to the Meta and Google Ads spend data.

## Data flow

```
GA4 Data API (analyticsdata v1beta) ──→ Cloud Run job (hourly) ──→ BigQuery `darpa.daily_ga4`
        ▲ 4 properties                     │
        └── JWT (RS256, PyJWT) ────────────┘
             from Secret Manager `darpa-google-ads-key`
```

## Source

- **API:** `https://analyticsdata.googleapis.com/v1beta`
  `POST /properties/{propertyId}:runReport`.
- **Version note:** the GA4 Data API publishes **no `v1`** surface — the v1
  discovery document exposes zero methods, while v1beta exposes `runReport`.
  `v1beta` is the stable version in use.
- **Dimensions:** `date`, `sessionDefaultChannelGroup`.
- **Metrics:** `sessions`, `activeUsers`, `totalRevenue`, `keyEvents`.
- **Date handling:** the `date` dimension arrives as `YYYYMMDD` (e.g.
  `20261117`) and is converted to an ISO date before the MERGE.
- **Revenue units:** `totalRevenue` is returned in **major currency units**
  (e.g. `582.0` = $582.00), *not* micros — it maps straight to the `revenue`
  FLOAT column.
- **Not a revenue source:** `revenue` / `totalRevenue` is web-user data only — GA4's visit-level estimate, not money collected. DARPA derives revenue and margin from exactly two ledgers: clientco (tours) and Close (won deals). This loader's `revenue` column feeds traffic analysis only, never the MMM target (`daily_contribution_margin`).
- **Reference:** <https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema>

## Properties → brand

| property_id | brand                 |
|-------------|-----------------------|
| REDACTED   | Adventure Co          |
| REDACTED   | Wine Tours            |
| REDACTED   | clientco       |
| REDACTED   | clientco |

## Destination

- **Project:** `darpa-pipeline`
- **Dataset:** `darpa`
- **Table:** `daily_ga4`
- **Schema:** `date DATE, property_id STRING, brand STRING, channel STRING,
  sessions INT64, active_users INT64, revenue FLOAT64, key_events INT64`
- **Grain:** one row per (date, property, channel group).

## Credentials

- Secret **`darpa-google-ads-key`** (Secret Manager, `darpa-pipeline`) holds the
  `redacted@example.com` JSON key —
  the same key the Google Ads loader uses. The job reads it at runtime; it is
  never baked into the image.
- **Auth flow:** RS256 JWT built with **PyJWT**
  (`iss`=client_email, `scope`=`https://www.googleapis.com/auth/analytics.readonly`,
  `aud`=`https://oauth2.googleapis.com/token`) exchanged at the token endpoint for
  an access token (jwt-bearer grant). `google-auth` is deliberately not used.
- The GA4 property grants are held by that service account inside GA4 itself, so
  no GCP IAM role is needed for the API call.

## Deployment

- **Cloud Run job:** `darpa-ga4-loader`, region `us-west1`, image
  `us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-ga4-loader:latest`.
- **Schedule:** Cloud Scheduler `darpa-ga4-loader-schedule`, `0 * * * *`,
  `America/Los_Angeles`.
- **Trigger:** Scheduler → HTTP POST → Cloud Run jobs v2 API `:run` endpoint
  with an OAuth token (not unauthenticated).
- **Runtime service account:** `redacted@example.com`
  with `roles/bigquery.dataEditor`, `roles/bigquery.jobUser`, `roles/run.invoker`
  and `roles/secretmanager.secretAccessor` on `darpa-google-ads-key`.
  The runtime SA must live in `darpa-pipeline`: the org enforces
  `constraints/iam.disableCrossProjectServiceAccountUsage`, so a
  `REDACTED` SA cannot be attached to a job in this project.

## Idempotency

The API is daily-granularity. Each run pulls the **last 3 days** for all 4
properties and MERGEs into BigQuery keyed on
`(date, property_id, brand, channel)`, so re-runs are idempotent and intraday
runs refresh today's numbers without duplicating history.

Rows are staged through a single JSON parameter (`PARSE_JSON` + `UNNEST`) — no
value is ever string-interpolated into SQL.

**Known limitation:** MERGE does not delete. If GA4 drops a
(date, channel) row that it previously reported inside the 3-day window (rare —
GA4 data normally only accrues), the stale row keeps its last value.

## Failure handling

- **Streaming buffer:** BigQuery refuses DML over rows still held in the
  streaming buffer (~90 min after a streaming write). The job catches the
  `BadRequest`, retries with backoff (`MERGE_RETRIES`, `MERGE_RETRY_DELAY_SECONDS`),
  and fails loudly if the buffer never clears.
- **API:** 429/5xx and network errors retry with exponential backoff per request.
- **Exit code:** any unhandled exception logs `FAILED: <type>: <message>` and
  exits 1 so the Cloud Run execution is marked failed.
