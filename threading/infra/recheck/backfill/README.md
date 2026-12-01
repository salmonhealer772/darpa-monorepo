# google_ads backfill (maximum historical depth)

Fills `darpa-pipeline.google_ads.*` beyond the job's rolling 30-day window by
re-running the existing stream modules from `../streams/` with wider date
windows. No stream module or `main.py` is modified — this directory only
imports `Stream` / `run_streams` and overrides `days` + the date filter.

## Depths (live-verified 2026-11-28)

| resource | depth | why |
| --- | --- | --- |
| `click_view` (gclid) | **90 days** | Google hard-caps it: any date older than 90 days returns HTTP 400 "The requested date is too old." Currently 30 days are filled. |
| every `ranged` resource | **1095 days** (3 years) | Data is served 3+ years back (campaign returns 2023 rows). |
| `snapshot` resources | unchanged | No date segment. |

`WHERE segments.date DURING LAST_1095_DAYS` is **rejected** (HTTP 400
INVALID_ARGUMENT), while an explicit
`segments.date BETWEEN '<start>' AND '<end>'` is accepted for the full span, so
`backfill.py` rewrites each ranged query's `DURING LAST_*` filter into BETWEEN
windows of 30 days by default.

30 days is the proven-safe default: at 365-day windows the MERGE for the four
largest resources (`search_term_view`, `campaign_search_term_view`,
`expanded_landing_page_view`, `ad_group_ad_asset_view`) fails with BigQuery's
on-demand guard ("Query exceeded resource limits … CPU seconds vs Analysis
bytes"), because `run_streams`' `MERGE … ON T.k IS NOT DISTINCT FROM S.k`
degrades badly on large tables. Smaller windows keep each MERGE cheap. Use
`--chunk-days 365` only when you want fewer, faster queries and can retry.

## Run

```bash
# SA key: secret darpa-google-ads-key in project darpa-pipeline
gcloud secrets versions access latest --secret=darpa-google-ads-key \
  --project=darpa-pipeline > /tmp/ads-key.json && chmod 600 /tmp/ads-key.json

cd infra/recheck/backfill
GOOGLE_APPLICATION_CREDENTIALS=/tmp/ads-key.json \
  /opt/darpa/venv-margin/bin/python backfill.py --dry-run     # plan only
GOOGLE_APPLICATION_CREDENTIALS=/tmp/ads-key.json \
  /opt/darpa/venv-margin/bin/python backfill.py               # run
```

Useful flags: `--only campaign,search_term_view`, `--chunk-days 180`,
`--click-days 90`, `--ranged-days 1095`.

## Guarantees

* Read-only on the Ads account (only `googleAds:searchStream` POSTs).
* Idempotent: `run_streams` MERGE-writes on each stream's merge keys, so a
  re-run only fills dates that are not already in the table.
* `click_view` is clamped at 90 days and refuses a ranged window.
* Logs carry row counts only, never row values.
