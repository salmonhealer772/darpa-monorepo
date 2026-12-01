#!/usr/bin/env bash
# deploy.sh — build and deploy the darpa-attribution-recheck Cloud Run job.
#
# Idempotent: every step creates-or-updates, so re-running it is safe.
#
# Cadence: hourly (SCHEDULE default `20 * * * *` UTC, off the :00 loader wave). The
# job streams the FULL campaign report (every campaign x conversion action x day)
# into darpa.attribution_report on every run; the summary row in
# darpa.attribution_recheck still diffs our action against the latest baseline.
#
# Image: the job is always deployed by immutable digest (`<repo>@sha256:...`), never
# by `:latest`. The digest is resolved from Artifact Registry after the push.
#
#   ./deploy.sh                 # build (docker buildx, amd64) + deploy job + scheduler
#   GCONF=darpa-sa ./deploy.sh  # ...using a named gcloud configuration/account
#   ./deploy.sh --no-build      # skip the build (resolve + redeploy the current :latest digest)
#   ./deploy.sh --cloud-build   # build with Cloud Build instead of local buildx
#   ./deploy.sh --run           # ...and execute the job once, waiting for it
#
# Build note: Cloud Run needs linux/amd64. This host is arm64, so the image is
# cross-built with `docker buildx build --platform linux/amd64` (qemu binfmt is
# registered) and pushed straight to Artifact Registry. Cloud Build does the same
# job natively, but `gcloud builds submit` needs write access to the
# `<project>_cloudbuild` staging bucket, which the deployer service account used
# here does not have — hence the local buildx default. Use --cloud-build when
# running with a user identity that owns that bucket.
#
# Identity note: Cloud Run + Cloud Scheduler in this project must use a
# darpa-pipeline service account (org policy
# constraints/iam.disableCrossProjectServiceAccountUsage blocks attaching
# REDACTED SAs). The deployer identity here does not hold
# iam.serviceAccounts.create, so the job reuses `darpa-loader@`, which already has
# exactly what this job needs: bigquery.dataEditor, bigquery.jobUser,
# run.invoker, and secretAccessor on darpa-google-ads-key. Create a dedicated
# `darpa-recheck@` SA later if stricter separation is wanted (no code change:
# re-run this script with RUNTIME_SA=...).
set -euo pipefail

PROJECT="${PROJECT:-darpa-pipeline}"
REGION="${REGION:-us-west1}"
JOB="${JOB:-darpa-attribution-recheck}"
RUNTIME_SA="${RUNTIME_SA:redacted@example.com}"
AR_REPO="${AR_REPO:-darpa}"
IMAGE="${IMAGE:-${REGION}-docker.pkg.dev/${PROJECT}/${AR_REPO}/${JOB}:latest}"
SECRET_KEY="${SECRET_KEY:-darpa-google-ads-key}"
SCHEDULER_JOB="${SCHEDULER_JOB:-${JOB}-schedule}"
GCONF="${GCONF:-}"                    # e.g. GCONF=darpa-sa when the active account is not the deployer
SCHEDULE="${SCHEDULE:-20 * * * *}"      # hourly at :20 UTC, off the :00 loader wave (supersedes the daily 06:15 PT send-clock)
SCHEDULE_TZ="${SCHEDULE_TZ:-UTC}"
TASK_TIMEOUT="${TASK_TIMEOUT:-600}"

BUILD_MODE="docker"
RUN_NOW=0
for arg in "$@"; do
  case "$arg" in
    --no-build)    BUILD_MODE="none" ;;
    --cloud-build) BUILD_MODE="cloudbuild" ;;
    --run)         RUN_NOW=1 ;;
    -h|--help)     sed -n '2,36p' "$0"; exit 0 ;;
    *) echo "unknown flag: $arg" >&2; exit 2 ;;
  esac
done

cd "$(dirname "$0")"

g() { gcloud ${GCONF:+--configuration=$GCONF} "$@"; }

# One token-authenticated docker config for this run (build + digest resolution).
# `docker login` would want the docker-credential-gcloud helper, which is not
# installed here; write the config by hand instead.
DCONF="$(mktemp -d)"
trap 'rm -rf "$DCONF"' EXIT
AUTH="$(printf 'oauth2accesstoken:%s' "$(g auth print-access-token)" | base64 -w0)"
printf '{"auths":{"%s":{"auth":"%s"}}}' "${REGION}-docker.pkg.dev" "$AUTH" \
  > "$DCONF/config.json"

if [[ "$BUILD_MODE" == "cloudbuild" ]]; then
  echo "==> building with Cloud Build (amd64): $IMAGE"
  g builds submit --project "$PROJECT" --tag "$IMAGE" .
elif [[ "$BUILD_MODE" == "docker" ]]; then
  echo "==> building with docker buildx --platform linux/amd64: $IMAGE"
  if docker buildx version >/dev/null 2>&1; then
    DOCKER_CONFIG="$DCONF" docker buildx build --platform linux/amd64 \
      -t "$IMAGE" --push .
  else
    # No buildx plugin (e.g. the docker CLI that ships inside the lima pod).
    # The legacy builder still honours DOCKER_DEFAULT_PLATFORM and the host
    # daemon has qemu binfmt registered, so this produces a real amd64 image.
    DOCKER_CONFIG="$DCONF" DOCKER_DEFAULT_PLATFORM=linux/amd64 \
      docker build -t "$IMAGE" .
    DOCKER_CONFIG="$DCONF" docker push "$IMAGE"
  fi
fi

echo "==> resolving immutable digest for $IMAGE"
# Never deploy :latest. Resolve the digest of what was just pushed and deploy that
# exact image, so the running job is reproducible and immune to later pushes.
DIGEST=""
if docker buildx version >/dev/null 2>&1; then
  DIGEST="$(DOCKER_CONFIG="$DCONF" docker buildx imagetools inspect "$IMAGE" 2>/dev/null \
    | grep -o 'sha256:[0-9a-f]\{64\}' | head -1 || true)"
fi
if [[ -z "$DIGEST" ]]; then
  # Legacy-builder path: the push leaves the digest on the local image record.
  DIGEST="$(docker images --digests --format '{{.Digest}}' "$IMAGE" 2>/dev/null \
    | head -1 || true)"
  if [[ "$DIGEST" == "<none>"* ]]; then
    DIGEST=""
  fi
fi
if [[ -z "$DIGEST" ]]; then
  echo "ERROR: could not resolve a digest for $IMAGE (refusing to deploy :latest)" >&2
  exit 1
fi
PINNED="${IMAGE%:*}@${DIGEST}"
echo "    digest: $DIGEST"

echo "==> deploying Cloud Run job: $JOB ($REGION) -> $PINNED"
g run jobs deploy "$JOB" \
  --project "$PROJECT" \
  --region "$REGION" \
  --image "$PINNED" \
  --service-account "$RUNTIME_SA" \
  --tasks 1 \
  --max-retries 1 \
  --task-timeout "$TASK_TIMEOUT" \
  --set-env-vars "CUSTOMER_ID=REDACTED,CONVERSION_ACTION_ID=7915528261,DATE_RANGE=LAST_30_DAYS,BQ_PROJECT=${PROJECT},BQ_DATASET=darpa,ADS_API_VERSION=v23,GOOGLE_APPLICATION_CREDENTIALS=/secrets/ads-key.json" \
  --set-secrets "/secrets/ads-key.json=${SECRET_KEY}:latest" \
  --quiet

echo "==> wiring Cloud Scheduler: $SCHEDULER_JOB ($SCHEDULE $SCHEDULE_TZ)"
RUN_URI="https://run.googleapis.com/v2/projects/${PROJECT}/locations/${REGION}/jobs/${JOB}:run"
if g scheduler jobs describe "$SCHEDULER_JOB" \
      --project "$PROJECT" --location "$REGION" >/dev/null 2>&1; then
  g scheduler jobs update http "$SCHEDULER_JOB" \
    --project "$PROJECT" --location "$REGION" \
    --schedule "$SCHEDULE" --time-zone "$SCHEDULE_TZ" \
    --uri "$RUN_URI" --http-method POST \
    --oauth-service-account-email "$RUNTIME_SA" \
    --oauth-token-scope "https://www.googleapis.com/auth/cloud-platform" \
    --quiet
else
  g scheduler jobs create http "$SCHEDULER_JOB" \
    --project "$PROJECT" --location "$REGION" \
    --schedule "$SCHEDULE" --time-zone "$SCHEDULE_TZ" \
    --uri "$RUN_URI" --http-method POST \
    --oauth-service-account-email "$RUNTIME_SA" \
    --oauth-token-scope "https://www.googleapis.com/auth/cloud-platform" \
    --quiet
fi

if [[ "$RUN_NOW" == "1" ]]; then
  echo "==> executing once and waiting"
  g run jobs execute "$JOB" --project "$PROJECT" --region "$REGION" --wait
fi

echo "==> done"
echo "    image: $PINNED"
echo "    schedule: $SCHEDULE ($SCHEDULE_TZ)"
g run jobs describe "$JOB" --project "$PROJECT" --region "$REGION" \
  --format="value(status.latestCreatedExecution.name)"
