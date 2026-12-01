# darpa-ga4-loader — Setup (rebuild from scratch)

Agent-facing instructions to recreate this loader from nothing. All commands run in the `darpa-pipeline` GCP project. **Research each gcloud command's current flags before running** — Cloud Run / Scheduler syntax changes across versions.

## Prerequisites

- `gcloud` authed with access to `darpa-pipeline` (billing `REDACTED`).
- APIs enabled: `run.googleapis.com`, `cloudbuild.googleapis.com`, `artifactregistry.googleapis.com`, `cloudscheduler.googleapis.com`, `secretmanager.googleapis.com`, `bigquery.googleapis.com`, `analyticsdata.googleapis.com`.
- The service-account JSON key on hand — it is the *marketing* identity
  (`clientco-marketing@REDACTED`), which holds GA4 property access
  on all four properties. It is **already stored** as secret `darpa-google-ads-key`
  (shared with the Google Ads loader) — reuse it, do not create a second copy.

## 1. Confirm the secret

```bash
gcloud secrets versions access latest \
  --secret=darpa-google-ads-key --project=darpa-pipeline \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["client_email"])'
# → redacted@example.com
```

## 2. Create the runtime service account

The job's *runtime* identity must live in `darpa-pipeline` itself: the org
enforces `constraints/iam.disableCrossProjectServiceAccountUsage`, so a
`REDACTED` SA cannot be attached to a `darpa-pipeline` job (Cloud Run and
Cloud Scheduler both return `iam.serviceaccounts.actAs denied`).

```bash
SA=redacted@example.com
gcloud iam service-accounts create darpa-ga4-loader --project=darpa-pipeline \
  --display-name="DARPA GA4 loader (Cloud Run job + Scheduler)"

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

(The GA4 property-level grants live inside GA4's own ACL — no GCP IAM role is
needed for `analyticsdata.googleapis.com`.)

## 3. Build & push the image

Build on **amd64**. Cloud Run runs amd64 only; building on an arm64 host without
`--platform=linux/amd64` produces an image that fails with
`Application failed to start` / exit code 1. Cloud Build is amd64 natively:

```bash
gcloud builds submit --tag=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-ga4-loader:latest \
  --project=darpa-pipeline
```

## 4. Deploy the Cloud Run job

```bash
gcloud run jobs deploy darpa-ga4-loader \
  --image=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-ga4-loader:latest \
  --region=us-west1 --project=darpa-pipeline \
  --service-account=redacted@example.com \
  --set-env-vars=SECRET_NAME=darpa-google-ads-key,BQ_PROJECT=darpa-pipeline,BQ_DATASET=darpa,LOOKBACK_DAYS=3,REPORT_TIMEZONE=America/Los_Angeles \
  --task-timeout=600 --max-retries=1
```

## 5. Schedule it (hourly)

Cloud Run **jobs** are triggered through the v2 API endpoint (the old
`us-west1-run.googleapis.com/apis/run.googleapis.com/v1/...` form is legacy):

```bash
gcloud scheduler jobs create http darpa-ga4-loader-schedule \
  --location=us-west1 --project=darpa-pipeline \
  --schedule="0 * * * *" --time-zone="America/Los_Angeles" \
  --uri="https://run.googleapis.com/v2/projects/darpa-pipeline/locations/us-west1/jobs/darpa-ga4-loader:run" \
  --http-method=POST \
  --oauth-service-account-email=redacted@example.com \
  --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform
```

## 6. Verify

```bash
gcloud run jobs execute darpa-ga4-loader --region=us-west1 --project=darpa-pipeline --wait
gcloud logging read 'resource.type="cloud_run_job" AND resource.labels.job_name="darpa-ga4-loader"' \
  --project=darpa-pipeline --limit=40 --format="value(textPayload)"
bq query --project_id=darpa-pipeline --nouse_legacy_sql \
  'SELECT MAX(date) AS max_date, COUNT(*) AS rows_today
     FROM `darpa-pipeline.darpa.daily_ga4`
    WHERE date = (SELECT MAX(date) FROM `darpa-pipeline.darpa.daily_ga4`)'
```

Offline unit tests (no GCP calls): `python test_smoke.py`.

## Notes

- **Idempotent:** MERGE keyed on `(date, property_id, brand, channel)`. Safe to run hourly / re-run manually.
- **Daily-granularity** — hourly runs just refresh the last 3 days (`LOOKBACK_DAYS`, default 3).
- **GA4 data settles** for ~24–48h, so the trailing window is what makes hourly
  runs correct: yesterday's row keeps improving after the first write.
- **Streaming buffer:** if another writer streamed into `daily_ga4` in the
  last ~90 minutes, BigQuery refuses the MERGE (`UPDATE or DELETE statement over
  table ... would affect rows in the streaming buffer`). The job retries with
  backoff (`MERGE_RETRIES` × `MERGE_RETRY_DELAY_SECONDS`) and fails loudly if the
  buffer never clears.
- **API version:** `v1beta` — the GA4 Data API has no `v1` surface.
- If the SA key rotates, only the Secret Manager value changes; the job does not.
