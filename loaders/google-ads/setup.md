# darpa-google-ads-loader — Setup (rebuild from scratch)

Agent-facing instructions to recreate this loader from nothing. All commands run in the `darpa-pipeline` GCP project. **Research each gcloud command's current flags before running** — Cloud Run / Scheduler syntax changes across versions.

## Prerequisites

- `gcloud` authed with access to `darpa-pipeline` (billing `REDACTED`).
- APIs enabled: `run.googleapis.com`, `cloudbuild.googleapis.com`, `artifactregistry.googleapis.com`, `cloudscheduler.googleapis.com`, `secretmanager.googleapis.com`, `bigquery.googleapis.com`.
- The service-account JSON key on hand — it is the *Google Ads* identity
  (`clientco-marketing@REDACTED`), which holds Explorer access on
  customer `REDACTED`.

## 1. Store the secret

```bash
gcloud secrets create darpa-google-ads-key \
  --data-file=/path/to/clientco-marketing-key.json \
  --replication-policy=automatic --project=darpa-pipeline
```

## 2. Create the runtime service account

The job's *runtime* identity must live in `darpa-pipeline` itself: the org
enforces `constraints/iam.disableCrossProjectServiceAccountUsage`, so a
`REDACTED` SA cannot be attached to a `darpa-pipeline` job (Cloud Run and
Cloud Scheduler both return `iam.serviceaccounts.actAs denied`).

```bash
SA=redacted@example.com
gcloud iam service-accounts create darpa-loader --project=darpa-pipeline \
  --display-name="DARPA Google Ads loader (Cloud Run job + Scheduler)"

for ROLE in roles/bigquery.dataEditor roles/bigquery.jobUser roles/run.invoker; do
  gcloud projects add-iam-policy-binding darpa-pipeline --member="serviceAccount:$SA" \
    --role="$ROLE" --condition=None
done

gcloud secrets add-iam-policy-binding darpa-google-ads-key --project=darpa-pipeline \
  --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor

# deployer + Scheduler service agent must be able to act as it
gcloud iam service-accounts add-iam-policy-binding $SA --project=darpa-pipeline \
  --member="user:$(gcloud config get-value account)" --role=roles/iam.serviceAccountUser
gcloud iam service-accounts add-iam-policy-binding $SA --project=darpa-pipeline \
  --member="serviceAccount:redacted@example.com" \
  --role=roles/iam.serviceAccountUser
```

## 3. Build & push the image

Build on **amd64**. Cloud Run runs amd64 only; building on an arm64 host without
`--platform=linux/amd64` produces an image that fails with
`Application failed to start` / exit code 1. Cloud Build is amd64 natively:

```bash
gcloud builds submit --tag=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-google-ads-loader:latest \
  --project=darpa-pipeline
```

(Local alternative: `docker buildx build --platform=linux/amd64 -t <tag> --push .`)

## 4. Deploy the Cloud Run job

```bash
gcloud run jobs deploy darpa-google-ads-loader \
  --image=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-google-ads-loader:latest \
  --region=us-west1 --project=darpa-pipeline \
  --service-account=redacted@example.com \
  --set-env-vars=SECRET_NAME=darpa-google-ads-key,CUSTOMER_ID=REDACTED,BQ_PROJECT=darpa-pipeline,BQ_DATASET=darpa \
  --task-timeout=600 --max-retries=1
```

## 5. Schedule it (hourly)

Cloud Run **jobs** are triggered through the v2 API endpoint (the old
`us-west1-run.googleapis.com/apis/run.googleapis.com/v1/...` form is legacy):

```bash
gcloud scheduler jobs create http darpa-google-ads-loader-schedule \
  --location=us-west1 --project=darpa-pipeline \
  --schedule="0 * * * *" --time-zone="UTC" \
  --uri="https://run.googleapis.com/v2/projects/darpa-pipeline/locations/us-west1/jobs/darpa-google-ads-loader:run" \
  --http-method=POST \
  --oauth-service-account-email=redacted@example.com \
  --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform
```

## 6. Verify

```bash
gcloud run jobs execute darpa-google-ads-loader --region=us-west1 --project=darpa-pipeline --wait
gcloud logging read 'resource.type="cloud_run_job" AND resource.labels.job_name="darpa-google-ads-loader"' \
  --project=darpa-pipeline --limit=30 --format="value(textPayload)"
bq query --project_id=darpa-pipeline --nouse_legacy_sql \
  'SELECT date, COUNT(*) AS n, ROUND(SUM(spend),2) AS spend
     FROM `darpa-pipeline.darpa.daily_google_ads`
    WHERE date BETWEEN DATE_SUB(CURRENT_DATE(), INTERVAL 3 DAY) AND CURRENT_DATE()
    GROUP BY date ORDER BY date'
```

Offline unit tests (no GCP calls): `python test_smoke.py`.

## Notes

- **Idempotent:** MERGE keyed on `(date, campaign_id)`. Safe to run hourly / re-run
  manually. The loader also dedupes the fetched payload in-code (identical copies
  collapse, conflicting numbers raise) and asserts post-merge that the window
  holds no duplicate `(date, campaign_id)`.
- **Daily-granularity** — hourly runs just refresh the last 3 days (`DAYS_BACK`, default 3).
- **Streaming buffer:** if another writer streamed into `daily_google_ads` in the
  last ~90 minutes, BigQuery refuses the MERGE (`UPDATE or DELETE statement over
  table ... would affect rows in the streaming buffer`). The job retries with
  exponential backoff (`MERGE_RETRIES`, default 4; `MERGE_RETRY_DELAY_SECONDS`,
  default 60) and only fails if the buffer never clears. There is deliberately no
  full-table-rebuild fallback: a `CREATE OR REPLACE TABLE` rewrite re-published
  bad history once and would drop partitioning. Batch loads (which this job uses)
  are unaffected.
- **Timezone:** the window end is today in `REPORT_TIMEZONE` (default
  `America/Los_Angeles`, the ad account timezone), not UTC.
- **Schema:** `date, campaign, status, spend, impressions, clicks, campaign_id` —
  `campaign_id` is appended, so `SELECT *` consumers gain one trailing column.
- **One-off checks:** `python main.py --assert-only --from 2023-11-18 --to 2026-11-19`
  runs just the uniqueness assertion; `--from/--to` also drive a bounded re-pull.
- If the SA key rotates, only the Secret Manager value changes; the job does not.
