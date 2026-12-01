# darpa-clientco-loader — Setup (rebuild from scratch)

Everything below was executed and verified on 2026-11-21. Project `darpa-pipeline`
(region `us-west1`); the clientco token lives in `REDACTED`.

## Prerequisites

- `gcloud` authed as a user with `owner`/`editor` on both projects.
- The clientco token already in Secret Manager as `clientco-token` in
  `REDACTED` (accountId `1`, userId `REDACTED`).
- Artifact Registry repo `darpa` in `us-west1` (already exists for the sibling loaders).

## 1. Runtime service account

```bash
gcloud iam service-accounts create darpa-clientco-loader --project=darpa-pipeline \
  --display-name="DARPA clientco manifest loader (hourly)"
SA=redacted@example.com
```

Project-local on purpose: `darpa-pipeline` cannot act as the
`clientco-marketing@…` cross-project SA (Cloud Run/Scheduler return
`iam.serviceaccounts.actAs denied`), the same constraint the Meta loader hit.

## 2. Grant it exactly four things

```bash
# run BigQuery jobs
gcloud projects add-iam-policy-binding darpa-pipeline \
  --member="serviceAccount:$SA" --role=roles/bigquery.jobUser

# let Cloud Scheduler invoke the job
gcloud projects add-iam-policy-binding darpa-pipeline \
  --member="serviceAccount:$SA" --role=roles/run.invoker

# read the cross-project token (binding goes on the secret, in the other project)
gcloud secrets add-iam-policy-binding clientco-token --project=REDACTED \
  --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor

# write the table: WRITER on dataset darpa ($SA must be in the dataset's access list)
```

The dataset entry is not a project-level role, so add it to the dataset policy:

```bash
TOKEN=$(gcloud auth print-access-token)
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://bigquery.googleapis.com/bigquery/v2/projects/darpa-pipeline/datasets/darpa" \
  -o /tmp/ds.json
jq --arg sa "$SA" '{access: (.access + [{role:"WRITER", userByEmail:$sa}])}' \
  /tmp/ds.json > /tmp/ds-patch.json
curl -s -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  --data @/tmp/ds-patch.json \
  "https://bigquery.googleapis.com/bigquery/v2/projects/darpa-pipeline/datasets/darpa"
```

## 3. Build the image

```bash
gcloud builds submit \
  --tag=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-clientco-loader:v1 \
  --project=darpa-pipeline --region=us-west1 .
# -> digest sha256:bb97be535e60343112ea78ff4fedcb11fe37d5768c0eb67636e4b61ab7e4988b
```

## 4. Deploy the Cloud Run job (image pinned by digest)

```bash
gcloud run jobs deploy darpa-clientco-loader \
  --image=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-clientco-loader@sha256:bb97be535e60343112ea78ff4fedcb11fe37d5768c0eb67636e4b61ab7e4988b \
  --region=us-west1 --project=darpa-pipeline \
  --service-account=$SA \
  --set-env-vars=clientco_SECRET_PROJECT=REDACTED,clientco_SECRET_NAME=clientco-token,clientco_ACCOUNT_ID=1,clientco_USER_ID=REDACTED,BQ_PROJECT=darpa-pipeline,BQ_DATASET=darpa,LOOKBACK_DAYS=7,FORWARD_DAYS=0,REPORT_TIMEZONE=America/Los_Angeles,MERGE_RETRIES=4,MERGE_RETRY_DELAY_SECONDS=60,clientco_RETRIES=4,clientco_RETRY_DELAY_SECONDS=30 \
  --memory=512Mi --cpu=1 --task-timeout=900s --max-retries=1
```

## 5. Schedule it hourly

```bash
gcloud scheduler jobs create http darpa-clientco-loader-schedule \
  --location=us-west1 --project=darpa-pipeline \
  --schedule="0 * * * *" --time-zone="America/Los_Angeles" \
  --uri="https://run.googleapis.com/v2/projects/darpa-pipeline/locations/us-west1/jobs/darpa-clientco-loader:run" \
  --http-method=POST \
  --oauth-service-account-email=$SA \
  --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform \
  --attempt-deadline=1200s \
  --description="Hourly clientco manifest -> BigQuery (darpa-clientco-loader)"
```

## 6. Verify

```bash
gcloud run jobs execute darpa-clientco-loader --region=us-west1 --project=darpa-pipeline --wait
# and prove the scheduler path itself works:
gcloud scheduler jobs run darpa-clientco-loader-schedule --location=us-west1 --project=darpa-pipeline

bq query --project_id=darpa-pipeline --use_legacy_sql=false \
"SELECT COUNT(*) AS n FROM \`darpa-pipeline.darpa.daily_clientco\`"          # 56 after the first window

bq query --project_id=darpa-pipeline --use_legacy_sql=false \
"SELECT COUNT(*) AS dupes FROM (SELECT date, activity_id, booking_attribute_id
 FROM \`darpa-pipeline.darpa.daily_clientco\` GROUP BY 1,2,3 HAVING COUNT(*)>1)"  # 0
```

## Notes / deviations learned the hard way

1. **Cross-project secret read is fine**, but the IAM binding must go on the
   secret in `REDACTED` — a project-level binding there is not
   needed (and was not granted).
2. **`bq show --format=prettyjson` + `bq update --source`** is brittle for
   dataset ACLs; the BigQuery REST `PATCH` on the dataset's `access` array (step
   2) is what actually worked. Back the current policy up before patching.
3. **Local ADC on the VM is stale** (`Reauthentication is needed`). To exercise
   the code paths locally, use the installed `gcloud` CLI auth and run parse-only
   verification, or run the job in Cloud Run. `--dry-run` exists for exactly this.
4. **`activity_time` is not normalised.** clientco returns `09:30`, `10:00`,
   `10:30:00`, `09:00:00` in the same manifest. Store verbatim; normalising
   corrupts times.
5. **Guides include non-people** (`WC- Gainey`, `Vehicle- Maisie`) — stored in
   `guides_json`, not counted as staff.
6. **Manifest date is echoed back** as `<manifestDate>`; the loader hard-fails if
   it differs from the requested day, so a timezone/param slip can never write
   rows under the wrong date.
