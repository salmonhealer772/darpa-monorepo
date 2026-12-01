# darpa-close-loader — Setup (rebuild from scratch)

Everything below was executed and verified on **2026-11-24**. Project `darpa-pipeline`,
region `us-west1`. Unlike the clientco loader there is **no cross-project work**: the
Close API key `darpa-close-key` lives in `darpa-pipeline` itself.

## Prerequisites

- `gcloud` authed as an identity with, on `darpa-pipeline`: `roles/run.admin`,
  `roles/cloudscheduler.admin`, `roles/resourcemanager.projectIamAdmin`,
  `roles/secretmanager.admin`, `roles/artifactregistry.admin`,
  `roles/bigquery.dataOwner` (the `clientco-marketing@…` automation account has all
  of these — see "Deviations" for what it lacks).
- Secret Manager secret **`darpa-close-key`** (version 1) already holding the
  Close.com API key.
- Artifact Registry repo `darpa` in `us-west1` (shared with the sibling loaders).
- Dataset `darpa` in BigQuery exists (all four sibling loader tables live there).

## 1. Runtime service account

```bash
SA=redacted@example.com
gcloud iam service-accounts create darpa-close-loader --project=darpa-pipeline \
  --display-name="DARPA Close.com CRM loader (hourly)" \
  --description="Hourly Close.com leads+opportunities -> BigQuery"
```

Project-local on purpose: `darpa-pipeline` cannot act as a cross-project SA
(`iam.serviceaccounts.actAs denied`), the same constraint the Meta and clientco
loaders hit.

## 2. Grant it exactly four things

```bash
# run BigQuery jobs
gcloud projects add-iam-policy-binding darpa-pipeline \
  --member="serviceAccount:$SA" --role=roles/bigquery.jobUser

# let Cloud Scheduler invoke the job
gcloud projects add-iam-policy-binding darpa-pipeline \
  --member="serviceAccount:$SA" --role=roles/run.invoker

# read the API key — binding on the SECRET, not project-wide
gcloud secrets add-iam-policy-binding darpa-close-key --project=darpa-pipeline \
  --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor
```

Write access to the tables is a **dataset** entry, not a project role:

```bash
TOKEN=$(gcloud auth print-access-token)
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://bigquery.googleapis.com/bigquery/v2/projects/darpa-pipeline/datasets/darpa" \
  -o /tmp/ds.json
python3 - <<PY
import json
d = json.load(open("/tmp/ds.json"))
d["access"].append({"role": "WRITER", "userByEmail": "$SA"})
json.dump({"access": d["access"]}, open("/tmp/ds-patch.json", "w"))
PY
curl -s -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  --data @/tmp/ds-patch.json \
  "https://bigquery.googleapis.com/bigquery/v2/projects/darpa-pipeline/datasets/darpa"
```

Back up `/tmp/ds.json` first — the PATCH replaces the whole `access` array.

## 3. Build the image

```bash
docker login --username=oauth2accesstoken \
  --password-stdin https://us-west1-docker.pkg.dev < <(gcloud auth print-access-token)

docker buildx build --platform linux/amd64 \
  -t us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-close-loader:v1 --push .
# -> manifest sha256:8369ddc5731f6731e273e460ddda74c51e9600d49a779bc3d20a10f4a20b8ef5
```

`--platform linux/amd64` is not optional: the build host is `aarch64`, and Cloud
Run rejects an image index without an `amd64/linux` manifest
(`Container manifest type 'application/vnd.oci.image.index.v1+json' must support
amd64/linux`).

## 4. Deploy the Cloud Run job (image pinned by digest)

```bash
gcloud run jobs deploy darpa-close-loader \
  --image=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-close-loader@sha256:8369ddc5731f6731e273e460ddda74c51e9600d49a779bc3d20a10f4a20b8ef5 \
  --region=us-west1 --project=darpa-pipeline \
  --service-account=$SA \
  --set-env-vars=BQ_PROJECT=darpa-pipeline,BQ_DATASET=darpa,CLOSE_SECRET_PROJECT=darpa-pipeline,CLOSE_SECRET_NAME=darpa-close-key,CLOSE_PAGE_SIZE=200,CLOSE_MAX_PAGES=500,CLOSE_RETRIES=5,CLOSE_RETRY_DELAY_SECONDS=5,MERGE_CHUNK_SIZE=1000,MERGE_RETRIES=4,MERGE_RETRY_DELAY_SECONDS=60 \
  --memory=1Gi --cpu=1 --task-timeout=900s --max-retries=1
```

1 GiB (not the clientco loader's 512Mi): a full Close pull is 12,126 leads with
their contacts plus 2,769 opportunities in memory at once.

## 5. Schedule it hourly

```bash
gcloud scheduler jobs create http darpa-close-loader-schedule \
  --location=us-west1 --project=darpa-pipeline \
  --schedule="0 * * * *" --time-zone="America/Los_Angeles" \
  --uri="https://run.googleapis.com/v2/projects/darpa-pipeline/locations/us-west1/jobs/darpa-close-loader:run" \
  --http-method=POST \
  --oauth-service-account-email=$SA \
  --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform \
  --attempt-deadline=1200s \
  --description="Hourly Close.com leads+opportunities -> BigQuery (darpa-close-loader)"
```

## 6. Verify

```bash
gcloud run jobs execute darpa-close-loader --region=us-west1 --project=darpa-pipeline --wait
# and prove the Scheduler path itself works (job runs as the job's own SA):
gcloud scheduler jobs run darpa-close-loader-schedule --location=us-west1 --project=darpa-pipeline

bq query --project_id=darpa-pipeline --use_legacy_sql=false "
SELECT
  (SELECT COUNT(*) FROM \`darpa-pipeline.darpa.daily_close_opportunity\`) AS opp_rows,   -- 2769
  (SELECT COUNT(*) FROM \`darpa-pipeline.darpa.daily_close_lead\`)        AS lead_rows,  -- 12126
  (SELECT STRING(MAX(date_updated)) FROM \`darpa-pipeline.darpa.daily_close_opportunity\`) AS opp_fresh,
  (SELECT COUNT(*) FROM (SELECT opportunity_id FROM \`darpa-pipeline.darpa.daily_close_opportunity\`
     GROUP BY 1 HAVING COUNT(*)>1)) AS opp_dupes,                                        -- 0
  (SELECT COUNT(*) FROM (SELECT lead_id FROM \`darpa-pipeline.darpa.daily_close_lead\`
     GROUP BY 1 HAVING COUNT(*)>1)) AS lead_dupes"                                       -- 0
```

Run the execute twice: the counts must not move and the duplicate queries must
still return 0 (that is the idempotency proof, not a claim).

## Deviations learned the hard way

1. **`gcloud builds submit` does not work for this identity.** It fails with
   `The user is forbidden from accessing the bucket [darpa-pipeline_cloudbuild]`.
   Build with `docker buildx` on the VM and `docker push` to Artifact Registry
   instead (step 3). `gcloud auth configure-docker` only writes a config that
   calls `docker-credential-gcloud`, which is not installed — log in with an
   explicit access token, or point `DOCKER_CONFIG` at a throwaway config dir.
2. **The build host is `aarch64`** (Lima VM on Apple silicon). Building without
   `--platform linux/amd64` produces an arm64 image index that Cloud Run refuses.
3. **`iam.serviceAccounts.create` is denied** to `clientco-marketing@…`. Creating
   the SA needs `roles/iam.serviceAccountAdmin` granted temporarily
   (`gcloud projects add-iam-policy-binding … --role=roles/iam.serviceAccountAdmin`),
   then removed again once the SA exists. The final project policy holds only the
   four roles from step 2 — no standing grant was left behind.
4. **`gcloud artifacts docker images describe` needs `containeranalysis`**, which
   the automation account does not have; the digest in step 3/4 comes from the
   `docker buildx --push` output.
5. **Dataset ACLs**: `bq show --format=prettyjson` + `bq update --source` is
   brittle; the REST `PATCH` on the dataset's `access` array (step 2) is what
   actually works.
6. **Local ADC on the VM is stale** (`Reauthentication is needed`), so the code
   paths are exercised with a scratch script that imports `main` and calls
   `fetch_all()` directly, or by running the job in Cloud Run. `--dry-run` exists
   for exactly that.
7. **Close returns custom fields twice** — as flattened top-level
   `custom.<field_id>` keys *and* inside a name-keyed `custom` object whose keys
   carry Close's trailing `*` (`"County*"`). `custom_value()` reads both; reading
   only one shape yields silent NULLs.
8. **`date_updated__gte` is ignored on `/lead/`** (it returns every lead), so
   there is no reliable incremental filter. Each run is a full pull + MERGE; the
   whole set is ~150 paged GETs and ~110 s.
9. **`date_won` is a plain date, `date_lost` is a full UTC timestamp.** They are
   normalised into the business timezone (`America/Los_Angeles`) before the date
   is taken, so a deal lost at 18:00 Pacific keeps its local day.
10. **`value` is cents** on every opportunity in this org, `value_period` is
    `one_time`. Store raw; divide only at query time.
11. **"Final Guest Count Given Prior to Trip" is free text** (`"50 students + 6
    chaperones"`), so `group_size` is STRING. Casting to a number would throw
    data away.
