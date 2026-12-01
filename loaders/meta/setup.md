# darpa-meta-loader — Setup (rebuild from scratch)

Agent-facing instructions to recreate this loader from nothing. All commands run in the `darpa-pipeline` GCP project. **Research each gcloud command's current flags before running** — Cloud Run / Scheduler syntax changes across versions.

## Prerequisites

- `gcloud` authed with access to project `darpa-pipeline` (billing account `REDACTED`).
- The Meta **system-user token** on hand (never-expiring, `type SYSTEM_USER`). It lives at `/home/node/.config/clientco/fb2.txt` in the agent container, but for the deployed job it goes into Secret Manager.
- Docker available (or use Cloud Build).

## 1. Store the secret

```bash
printf '%s' "$META_TOKEN" | gcloud secrets create darpa-meta-token \
  --data-file=- --replication-policy=automatic --project=darpa-pipeline
```

(Or `--data-file=/path/to/fb2.txt` if the token is the raw file content.)

## 2. Grant the runtime service account access

The job runs as `redacted@example.com`:

```bash
gcloud secrets add-iam-policy-binding darpa-meta-token \
  --member="serviceAccount:redacted@example.com" \
  --role=roles/secretmanager.secretAccessor --project=darpa-pipeline
```

(BigQuery `dataOwner` on `darpa-pipeline` is already granted to this SA.)

## 3. Build & push the image

```bash
gcloud builds submit --tag=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-meta-loader:latest \
  --project=darpa-pipeline
```

## 4. Deploy the Cloud Run job

```bash
gcloud run jobs deploy darpa-meta-loader \
  --image=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-meta-loader:latest \
  --region=us-west1 --project=darpa-pipeline \
  --service-account=redacted@example.com \
  --set-env-vars=SECRET_NAME=darpa-meta-token,AD_ACCOUNT_ID=act_REDACTED,BQ_PROJECT=darpa-pipeline,BQ_DATASET=darpa
```

## 5. Schedule it (hourly)

```bash
gcloud scheduler jobs create http darpa-meta-loader-schedule \
  --location=us-west1 --project=darpa-pipeline \
  --schedule="0 * * * *" --time-zone="America/Los_Angeles" \
  --uri="https://us-west1-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/darpa-pipeline/jobs/darpa-meta-loader:run" \
  --http-method=POST \
  --oauth-service-account-email=redacted@example.com \
  --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform
```

## 6. Verify

```bash
# run once manually
gcloud run jobs execute darpa-meta-loader --region=us-west1 --project=darpa-pipeline
# check rows landed
bq query --project_id=darpa-pipeline 'SELECT * FROM `darpa-pipeline.darpa.daily_meta` ORDER BY date DESC LIMIT 5'
```

## Notes

- **Idempotent:** MERGE keyed on `date`. Safe to run hourly / re-run manually.
- **Meta is daily-granularity** — hourly runs just refresh the last 3 days.
- If the token ever rotates, only the Secret Manager value changes; the job itself does not.

## Deviations from the commands above (verified against the live deployment, 2026-11-18)

1. **Runtime service account is project-local.** The scheduler/job cannot act as
   `redacted@example.com` from
   `darpa-pipeline`: Cloud Run and Cloud Scheduler both return
   `Permission 'iam.serviceaccounts.actAs' denied` for that cross-project SA
   (while `testIamPermissions` on the SA reports the permission as granted, so the
   deny comes from outside the project's allow policy). The job therefore runs as
   `redacted@example.com`, which has:
   - `roles/bigquery.jobUser` on `darpa-pipeline`
   - `WRITER` on dataset `darpa`
   - `roles/secretmanager.secretAccessor` on secret `darpa-meta-token`
   - `roles/run.invoker` on `darpa-pipeline` (so Cloud Scheduler can call `jobs:run`)

2. **Artifact Registry repo `darpa` must exist** (`us-west1`), and
   `artifactregistry`, `cloudbuild`, `run` and `cloudscheduler` APIs must be enabled
   on `darpa-pipeline` before the build/deploy steps.

3. **Scheduler URI is the v2 jobs.run endpoint** (the `us-west1-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/...` form in step 5 is the legacy v1
   path; the current documented endpoint is region-agnostic):

   ```
   https://run.googleapis.com/v2/projects/darpa-pipeline/locations/us-west1/jobs/darpa-meta-loader:run
   ```

4. **BigQuery MERGE + JSON parameter.** Pass the row payload as a `STRING`
   parameter and convert with `PARSE_JSON`; a `JSON`-typed parameter through
   `UNNEST(JSON_QUERY_ARRAY(@rows_json))` silently yields zero rows (MERGE reports
   `0` affected and writes nothing).

5. **Streaming buffer.** BigQuery refuses DML that would touch rows still in the
   table's streaming buffer (rows written by streaming inserts in the last ~90 min).
   `upsert_bq` retries on that specific `BadRequest` (`MERGE_RETRIES`,
   `MERGE_RETRY_DELAY_SECONDS`), and the job's task timeout is 900s so the retries fit.

6. **Backfills.** `LOOKBACK_DAYS` (default `3`) sets the refresh window; a one-off
   execution can override it without changing the deployed job:

   ```bash
   gcloud run jobs execute darpa-meta-loader --region=us-west1 --project=darpa-pipeline \
     --args=--lookback-days=120 --wait
   ```

   Meta's insights are reported in the ad account's timezone, so the window is
   computed in `America/Los_Angeles` (`REPORT_TIMEZONE`) rather than container UTC.

