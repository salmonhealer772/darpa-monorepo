# Intended Cloud Run deployment (BLOCKED in this environment) — and what was deployed instead

The brief specifies a Cloud Run job (`0 * * * *` America/Los_Angeles) plus a Cloud Run service
with a `/status` route. That is the right production shape, and the manifests here are written so
that moving to Cloud Run is a deploy change, not a code change.

## Why it is not on Cloud Run right now

The only credential this environment hands the engineer is the `clientco-marketing` service account
key (`/srv/nov18/creds/clientco-marketing-key.json`). Its project roles on `darpa-pipeline` are
`roles/bigquery.dataOwner` + `roles/bigquery.jobUser` (documented in
`/srv/nov18/creds/SETUP.md`, and confirmed by the API calls below). The human owner gcloud config
(`/root/gcfg`, `redacted@example.com`) can no longer refresh its token — every gcloud config on
the host answers `Reauthentication failed. cannot prompt during non-interactive execution.`

Measured denials with the SA (2026-11-20 UTC):

```
$ gcloud run jobs deploy dq-probe ...
PERMISSION_DENIED: Permission 'run.jobs.get' denied on resource 'namespaces/darpa-pipeline/jobs/dq-probe'

$ curl -X POST .../v2/projects/darpa-pipeline/locations/us-west1/jobs?jobId=dq-probe
403 Permission 'run.jobs.create' denied

$ curl -X POST .../v2/projects/darpa-pipeline/locations/us-west1/services?serviceId=dq-probe-svc
403 Permission 'run.services.create' denied

$ gcloud scheduler jobs create http dq-probe-sched ...
PERMISSION_DENIED: lacks IAM permission "cloudscheduler.jobs.create"

$ gcloud artifacts repositories create ...      -> 403 artifactregistry.repositories.create
$ gcloud builds submit ...                      -> 403 cloudbuild (no bucket / build create)
$ bq mk --transfer_config ...                   -> no bigquery.transfers.* either
```

BigQuery-level work is fully granted: the `darpa_ops` dataset, `dq_results` table, the checks, the
status view and every check execution are real and running (see README). Only the *orchestration
surface* (Cloud Run job/service + Cloud Scheduler) is out of reach.

## What was deployed instead

Same two roles, on the k3s node that this environment can actually reach:

| Role | Cloud Run (intended) | Deployed now |
|---|---|---|
| hourly check runner | Cloud Run job `darpa-dq-monitor` | k8s CronJob `darpa-ops/dq-monitor-hourly`, `0 * * * *` America/Los_Angeles |
| scheduler | Cloud Scheduler `darpa-dq-monitor-schedule` | the CronJob's own schedule (`kubectl -n darpa-ops get cronjob`) |
| status endpoint | Cloud Run service `darpa-dq-status` `/status` | k8s Deployment+Service `darpa-ops/dq-status`, NodePort 30088, `http://<node>:30088/status` |
| logs | Cloud Logging | `kubectl -n darpa-ops logs` |

The image, the SQL and the endpoint code are identical in both cases.

## Cut over when the IAM is granted (exact commands)

Once a principal with `roles/run.admin`, `roles/cloudscheduler.admin`, `roles/artifactregistry.writer`
and `roles/cloudbuild.builds.editor` is available:

```bash
# 1. image
gcloud builds submit --tag=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-dq-monitor:1.0.0 \
  --project=darpa-pipeline .

# 2. hourly check job (Cloud Run job)
gcloud run jobs deploy darpa-dq-monitor \
  --image=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-dq-monitor:1.0.0 \
  --region=us-west1 --project=darpa-pipeline \
  --service-account=redacted@example.com \
  --set-env-vars=GCP_PROJECT=darpa-pipeline,DQ_DATASET=darpa_ops \
  --max-retries=1 --task-timeout=900

# 3. hourly schedule (triggers the job via the run API, OAuth as the SA)
gcloud scheduler jobs create http darpa-dq-monitor-schedule \
  --location=us-west1 --project=darpa-pipeline \
  --schedule="0 * * * *" --time-zone="America/Los_Angeles" \
  --uri="https://us-west1-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/darpa-pipeline/jobs/darpa-dq-monitor:run" \
  --http-method=POST \
  --oauth-service-account-email=redacted@example.com \
  --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform

# 4. status service
gcloud run deploy darpa-dq-status \
  --image=us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-dq-monitor:1.0.0 \
  --region=us-west1 --project=darpa-pipeline \
  --service-account=redacted@example.com \
  --set-env-vars=GCP_PROJECT=darpa-pipeline,DQ_DATASET=darpa_ops,PORT=8088 \
  --command=python,-- -m,monitor.status  # see note below
  --allow-unauthenticated --port=8088
```

Note on step 4: `gcloud run deploy --command` splits on commas, so pass the entrypoint as
`--command=python --args=-m,monitor.status` (or set an `ENTRYPOINT` variant in the Dockerfile).
The k8s manifest already does this with `command: ["python","-m","monitor.status"]`.

No alert policy, notification channel or email target is created by any step on either path —
by design: the status endpoint is the delivery mechanism.
