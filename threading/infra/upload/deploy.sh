#!/usr/bin/env bash
# deploy.sh — build, push and deploy the darpa-attribution-upload Cloud Run job.
#
# Usage (from anywhere; paths are resolved from the repo root):
#   ./infra/upload/deploy.sh                 # build + push + deploy, does not execute
#   ./infra/upload/deploy.sh --run           # ... then execute once
#   ./infra/upload/deploy.sh --schedule      # ... also create/update the daily scheduler
#   ./infra/upload/deploy.sh --validate      # deploy stage=validate (nothing lands)
#
# Auth: a gcloud configuration that can push to Artifact Registry, deploy Cloud
# Run jobs in $PROJECT, and actAs $RUN_SA. On this box that is the marketing SA:
#   gcloud --configuration=darpa-sa config list
#   GCONF=darpa-sa ./infra/upload/deploy.sh
#
# One-time prerequisites (already done, kept here so the next engineer can rebuild):
#   1. gcloud services enable datamanager.googleapis.com --project=$PROJECT
#   2. gcloud secrets create darpa-upload-sa-key --data-file=marketing-key.json --project=$PROJECT
#      gcloud secrets add-iam-policy-binding darpa-upload-sa-key \
#        --member=serviceAccount:$RUN_SA --role=roles/secretmanager.secretAccessor --project=$PROJECT
#   See "IAM reality" in infra/upload/README.md before changing any of this.
set -euo pipefail

PROJECT="${PROJECT:-darpa-pipeline}"
REGION="${REGION:-us-central1}"
JOB="${JOB:-darpa-attribution-upload}"
AR_REPO="${AR_REPO:-darpa-upload}"
RUN_SA="${RUN_SA:redacted@example.com}"
SA_KEY_SECRET="${SA_KEY_SECRET:-darpa-upload-sa-key}"
SCHEDULE="${SCHEDULE:-15 6 * * *}"          # 06:15 Pacific, after the overnight ETL
SCHEDULE_TZ="${SCHEDULE_TZ:-America/Los_Angeles}"
GCONF="${GCONF:-}"
STAGE="${STAGE:-real}"
TAG="${TAG:-$(date -u +%Y%m%d-%H%M%S)}"
IMAGE="${IMAGE:-${REGION}-docker.pkg.dev/${PROJECT}/${AR_REPO}/${JOB}:${TAG}}"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../.." && pwd)"
cd "${ROOT}"

g() { gcloud ${GCONF:+--configuration=$GCONF} "$@"; }

for arg in "$@"; do
  [[ "${arg}" == "--validate" ]] && STAGE="validate"
done

echo "==> project=${PROJECT} region=${REGION} job=${JOB} stage=${STAGE}"
echo "==> image=${IMAGE}  runtime_sa=${RUN_SA}"

# ---- 1. Artifact Registry repository ---------------------------------------
if ! g artifacts repositories describe "${AR_REPO}" --location="${REGION}" \
      --project="${PROJECT}" >/dev/null 2>&1; then
  echo "==> creating Artifact Registry repo ${AR_REPO}"
  g artifacts repositories create "${AR_REPO}" --repository-format=docker \
    --location="${REGION}" --project="${PROJECT}" \
    --description="darpa attribution upload job images"
fi

# ---- 2. build + push --------------------------------------------------------
# --platform linux/amd64 is required: this build host is aarch64 and Cloud Run
# only accepts amd64/linux. --provenance=false keeps the manifest a plain image
# (Cloud Run rejects the OCI index that buildx emits by default).
echo "==> build + push (linux/amd64)"
g auth configure-docker "${REGION}-docker.pkg.dev" --quiet
docker buildx build \
  --platform linux/amd64 \
  --provenance=false --sbom=false \
  -f Dockerfile \
  -t "${IMAGE}" \
  --push .

# ---- 3. deploy the job (create or update) ----------------------------------
echo "==> deploying Cloud Run job ${JOB}"
g run jobs deploy "${JOB}" \
  --image="${IMAGE}" \
  --region="${REGION}" \
  --project="${PROJECT}" \
  --service-account="${RUN_SA}" \
  --command=python \
  --args=main.py,--stage,"${STAGE}" \
  --set-env-vars="GCP_PROJECT=${PROJECT},DARPA_DATASET=darpa,LOOKBACK_DAYS=90,clientco_LIMIT=0,GOOGLE_ADS_ACCOUNT_ID=REDACTED,GOOGLE_CONVERSION_ACTION=7915528261,META_PIXEL_ID=REDACTED,META_TOKEN_SECRET=darpa-meta-token,SA_KEY_SECRET=${SA_KEY_SECRET}" \
  --memory=1Gi \
  --cpu=1 \
  --task-timeout=3600 \
  --max-retries=2 \
  --quiet

echo "==> deployed:"
g run jobs describe "${JOB}" --region="${REGION}" --project="${PROJECT}" \
  --format="value(metadata.name,metadata.labels['run.googleapis.com/lastUpdatedTime'])"

# ---- 4. optional: daily schedule -------------------------------------------
if [[ " $* " == *" --schedule "* ]]; then
  URI="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT}/jobs/${JOB}:run"
  echo "==> scheduler ${JOB}-daily (${SCHEDULE} ${SCHEDULE_TZ}) -> ${URI}"
  if g scheduler jobs describe "${JOB}-daily" --location="${REGION}" \
        --project="${PROJECT}" >/dev/null 2>&1; then
    g scheduler jobs update http "${JOB}-daily" --location="${REGION}" \
      --project="${PROJECT}" --schedule="${SCHEDULE}" --time-zone="${SCHEDULE_TZ}" \
      --uri="${URI}" --http-method=POST \
      --oauth-service-account-email="${RUN_SA}" \
      --oauth-token-scope="https://www.googleapis.com/auth/cloud-platform" \
      --attempt-deadline=1800s
  else
    g scheduler jobs create http "${JOB}-daily" --location="${REGION}" \
      --project="${PROJECT}" --schedule="${SCHEDULE}" --time-zone="${SCHEDULE_TZ}" \
      --uri="${URI}" --http-method=POST \
      --oauth-service-account-email="${RUN_SA}" \
      --oauth-token-scope="https://www.googleapis.com/auth/cloud-platform" \
      --attempt-deadline=1800s
  fi
fi

# ---- 5. optional: one execution --------------------------------------------
if [[ " $* " == *" --run "* ]]; then
  echo "==> executing ${JOB} once"
  g run jobs execute "${JOB}" --region="${REGION}" --project="${PROJECT}" --wait
fi

echo "==> done"
