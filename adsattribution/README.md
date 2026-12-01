# clientco booking Google Ads attribution

The Cloud Run job `clientco-booking-google-ads-attribution` runs in `darpa-pipeline/us-west1`. Cloud Scheduler invokes it at 00:45 and 12:45 UTC every day. Purchase dates follow the GA4 properties' reporting dates. The job uses Pacific time to determine the current reporting day.

## Output

`darpa-pipeline.darpa.clientco_booking_google_ads_attribution` has one row per transaction ID with evidence of a Google paid visit. Use `attribution_status = 'attributed'` for booking counts and GA4 purchase revenue. Multiple guests, activities or tour dates on one booking are represented by arrays. GA4 revenue is in USD. A disagreement between revenue values sets `revenue_conflict` and leaves the amount null.

```sql
SELECT campaign_id, campaign_name, COUNT(*) AS bookings,
       SUM(ga4_purchase_revenue_usd) AS ga4_purchase_revenue_usd,
       COUNTIF(ga4_purchase_revenue_usd IS NULL) AS bookings_without_a_verified_amount
FROM `darpa-pipeline.darpa.clientco_booking_google_ads_attribution`
WHERE attribution_status = 'attributed'
  AND purchase_date BETWEEN @start_date AND @end_date
GROUP BY campaign_id, campaign_name
ORDER BY ga4_purchase_revenue_usd DESC
```

`awaiting_clientco_booking` means the campaign was verified and the transaction ID has no matching synced booking number. `campaign_unresolved` means the campaign could not be verified against the configured Ads account. `conflicting_campaign_evidence` means the transaction has incompatible campaign evidence. These rows remain available for investigation.

## Inputs and refresh

The function in `job/attribution.py` reads the property registry from `darpa.dim_ga4_property`. It fetches transaction-level GA4 reports through Google's Data API using the existing GA4 loader identity arrangement. It enriches these with available BigQuery event exports, preferring finalized daily exports over intraday shards and reporting data over exports for the same property, purchase date and transaction. The Ads customer ID is deployment configuration.

On the first run for a property, the job discovers the earliest reported purchase and earliest available raw export. Subsequent runs reload from the previous successful reporting date minus seven days through today. An interrupted series of runs catches up from the last successful date. The overlap handles reporting corrections. To refresh older GA4 corrections explicitly, execute the job with `--args=--backfill`.

`job/publish.sql` validates campaign IDs against `google_ads.campaign`, matches the transaction ID with `darpa.daily_clientco.booking_number`, and groups by transaction. Each run rechecks the entire evidence history against current bookings and campaigns. The job publishes the refreshed evidence, output and per-property coverage checkpoint in one BigQuery transaction. A failed run leaves the preceding published snapshot available.

The support tables use the output table name followed by `_purchase_evidence` and `_coverage`. The latter records the dates checked and last successful publication time per property. Stage tables are unique to each execution and expire after two days if the process stops before cleanup.

## Operations

Run immediately with the job's default incremental behavior:

```sh
gcloud run jobs execute clientco-booking-google-ads-attribution --project=darpa-pipeline --region=us-west1 --wait
```

Run the SQL regression tests against temporary BigQuery tables:

```sh
python3 tests/bigquery_fixture.py | bq --project_id=darpa-pipeline --location=US query --nouse_legacy_sql
```

The scheduler issues an authenticated request to start Cloud Run. Check the Cloud Run execution result for completion. The job retries failed tasks once.
