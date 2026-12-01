# darpa-meta-loader — Architecture

Hourly Cloud Run job that pulls **Meta (Facebook/Instagram) ad spend + conversions** via the Marketing API and upserts them into BigQuery, so DARPA holds a live Meta spend series next to GA4 and Google Ads.

## Data flow

```
Meta Marketing API (Graph v26.0) ──→ Cloud Run job (hourly) ──→ BigQuery `darpa.daily_meta`
```

## Source

- **API:** `https://graph.facebook.com/v26.0`
- **Ad account:** `act_REDACTED` ("clientco") — the only account with spend (two others are $0 / disabled).
- **Auth:** never-expiring **system-user** token (`type: SYSTEM_USER`, `expires_at: 0`), app "clientco" (`REDACTED`), scope `ads_read`.
- **Pull:** `insights?fields=spend,impressions,clicks&time_increment=1&level=account`, daily granularity.
- **Gotcha:** Meta's `date_preset=maximum` is unreliable vs explicit `time_range`. Always use explicit `time_range` (`since`/`until` ISO dates).

## Destination

- **Project:** `darpa-pipeline`
- **Dataset:** `darpa`
- **Table:** `daily_meta`
- **Schema:** `date DATE, spend FLOAT, impressions INTEGER, clicks INTEGER, account_id STRING`

## Credentials (Secret Manager)

- Secret **`darpa-meta-token`** — the Meta system-user token (plain string). The job reads it from Secret Manager at runtime; it is never baked into the image.

## Deployment

- **Cloud Run job:** `darpa-meta-loader`, region `us-west1`, image from Artifact Registry.
- **Schedule:** Cloud Scheduler, every hour (`0 * * * *`).
- **Trigger:** Scheduler → HTTP POST → Cloud Run jobs API `run` endpoint (OAuth token, not unauthenticated).

## Idempotency

Meta is daily-granularity. Each run pulls the **last 3 days** and MERGEs into BigQuery keyed on `date` (plus `account_id`), so re-runs are idempotent and intraday runs refresh today's number without duplicating history.

## Runtime service account

- `redacted@example.com`
- Needs `roles/secretmanager.secretAccessor` (read the token) — `roles/bigquery.dataOwner` on `darpa-pipeline` is **already granted**.
