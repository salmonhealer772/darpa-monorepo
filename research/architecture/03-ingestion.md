# 03 — Ingestion (loaders + export + scheduler)

Three Cloud Run jobs, one per source, each triggered hourly by a Cloud Scheduler job. All in `darpa-pipeline`, region `us-west1`, running as service account `clientco-marketing`.

## The three loaders

| Job | Source | Writes | Key | Cadence |
|---|---|---|---|---|
| `darpa-ga4-loader` | GA4 Data API v1beta | `daily_ga4` | `(date, property_id, brand, channel)` | hourly |
| `darpa-google-ads-loader` | Google Ads API (GAQL) | `daily_google_ads` | `(date, campaign_id)` | hourly |
| `darpa-meta-loader` | Meta Graph API v26.0 | `daily_meta` | `(date, account_id)` | hourly |

Each loader MERGEs idempotently on its key, so hourly re-runs are safe.

### GA4 loader (`darpa-ga4-loader`)

- Reads the **Data API v1beta** (v1 does not exist) via a JWT from the `clientco-marketing` SA, scope `analytics.readonly`.
- Pulls sessions / active_users / revenue / key_events for all four properties, maps each property to a brand + channel.
- MERGEs into `daily_ga4`. This is the **aggregate** pipe — it does not use the raw `events_*` export.

### Google Ads loader (`darpa-google-ads-loader`)

- Reads campaign/day spend via **GAQL** (`campaign.id`, `campaign.name`, `campaign.resource_name`, spend/impressions/clicks).
- **Re-keyed by B3** from the mutable `campaign.name` to the stable `campaign_id` — this fixed the 269-row duplicate (a name-keyed backfill off-by-one).
- Dedupes fetched rows in-code before MERGE and asserts post-merge uniqueness over the window (a hard check that fails the run on duplicates).
- Lookback window computed in the account timezone (America/Los_Angeles).

### Meta loader (`darpa-meta-loader`)

- Reads account-level `spend/impressions/clicks` from Graph API `v26.0`, `act_REDACTED`, `level=account`, `time_increment=1`.
- **Gap-healing (B4):** after the normal 3-day refresh it scans the trailing ~90 days for interior holes and re-pulls missing days (chunked ≤90 days, asserting non-empty per chunk — Meta silently returns empty `data: []` for wide ranges). This is what recovered the 61 missing days / $3,992.23.
- MERGEs on `(date, account_id)` and asserts post-merge uniqueness.
- Winter $0 (Oct–Apr) is genuine zero delivery, not a gap — the gap-heal compares against a reconciliation calendar so it doesn't invent rows.

## Cloud Scheduler

| Job | Schedule |
|---|---|
| `darpa-ga4-loader-schedule` | `0 * * * *` (America/Los_Angeles) |
| `darpa-google-ads-loader-schedule` | `0 * * * *` (UTC) |
| `darpa-meta-loader-schedule` | `0 * * * *` (America/Los_Angeles) |

## GA4 → BigQuery raw export (native, not a loader)

GA4's own BigQuery link writes raw per-event tables into `analytics_<property_id>` for all four brands. It is **forward-only** — each dataset starts on the day its link materialised (~2026-11-17). Aggregate (`daily_ga4`) reaches back ~3 years; raw events only from 2026-11-17. The gap is recorded in `_raw_export_ledger` (see `02-data-layer.md` and `../ga4/raw-export-ledger.md`).

## Timezone trap

GA4/Ads/Meta all report in America/Los_Angeles. A daily job that runs at 06:00 UTC is querying the *previous* Pacific day. Loaders query explicitly rather than assuming "today" — see `../ga4/README.md` §5.5.

## Secrets used

| Secret | Used by |
|---|---|
| `darpa-google-ads-key` | Google Ads loader (SA key) |
| `darpa-meta-token` | Meta loader (never-expiring system-user token) |
