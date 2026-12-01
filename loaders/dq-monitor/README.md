# darpa-dq-monitor

The watchman for the DARPA warehouse (`darpa-pipeline` / dataset `darpa`).

**Why this exists:** every defect found in the 2026-11-18 audit was silent. The Meta pipe went 49
days without a fresh row while the Cloud Run job reported success every hour, because *"the job
exited 0"* is not the same statement as *"fresh data landed"*. Nothing in the project watched the
data itself.

This repo measures the data, hourly, and publishes a signal anyone can read:

* an hourly check run writes one row per check into **`darpa_ops.dq_results`**
* **`darpa_ops.v_current_status`** turns the newest run into `OK` / `DEGRADED` / `DOWN`
* a tiny HTTP service serves that signal at **`/status`**

There is **no email and no paging** anywhere in here, by design. The endpoint is the delivery
mechanism; `dq_results` is the source of truth.

## Live right now

```
endpoint   http://0.0.0.0:30088/status     (tailnet)  -> {"signal": "OK", ...}
           http://192.168.5.15:30088/status      (lan)
           http://127.0.0.1:30088/status         (on the node)
checks     darpa-ops/dq-monitor-hourly  CronJob, 0 * * * *, America/Los_Angeles
results    darpa-pipeline.darpa_ops.dq_results     (one row per check per run)
```

## The signal

```
GET /status      -> JSON   { signal: OK|DEGRADED|DOWN, reason, run_ts, age_minutes, counts, checks[] }
                    HTTP 200 for OK / DEGRADED, HTTP 503 for DOWN (so `curl -f` notices)
GET /            -> one text line, e.g.  DEGRADED - warnings only (known issues included) (run=..., age=3 min)
GET /checks      -> the per-check array on its own
GET /healthz     -> 200 while the endpoint process is alive
```

`DOWN` means: no results yet, **the monitor itself is stale (> 180 min — dead-man's switch)**, a
check errored, or a critical freshness/heartbeat check failed.
`DEGRADED` means: warnings and/or non-critical failures — known issues land here *with a reason*.
`OK` means: everything PASS/INFO.

## The checks (19 per run)

| check | type | table | what it proves | PASS/WARN/FAIL rule |
|---|---|---|---|---|
| `liveness.monitor` | liveness | — | the monitor itself is still running (dead-man's switch) | age of previous run <= 2h / 2-4h / >4h |
| `freshness.ga4` | freshness | `darpa.daily_ga4` | data age from `MAX(date)` (never table metadata) | 0d / 1d / >=2d |
| `freshness.google_ads` | freshness | `darpa.daily_google_ads` | same | 0d / 1d / >=2d |
| `freshness.meta` | freshness | `darpa.daily_meta` | same, but **winter Nov-Mar -> INFO** (Meta spend is $0) | in-season 0-1d / 1-3d / >3d |
| `freshness.clientco` | freshness | `darpa.daily_clientco` | data age from `MAX(date)` of the bookings ledger (critical: stale = DOWN) | 0d / 1d / >=2d |
| `uniqueness.ga4` | uniqueness | `darpa.daily_ga4` | dup rows on `(date, property_id, brand, channel)` | 0 / >0 |
| `uniqueness.google_ads` | uniqueness | `darpa.daily_google_ads` | dup rows on the post-B3 key `(date, campaign_id)` | 0 / >0 (known issue B3) |
| `uniqueness.meta` | uniqueness | `darpa.daily_meta` | dup rows on `(date, account_id)` | 0 / >0 (known issue B4) |
| `uniqueness.clientco` | uniqueness | `darpa.daily_clientco` | dup rows on the loader MERGE key / table grain `(date, activity_id, booking_number)` | 0 / >0 |
| `completeness.ga4` | completeness | `darpa.daily_ga4` | last completed day's sessions vs **same-weekday 4-week median** | ratio >= 0.5 / < 0.5 |
| `completeness.google_ads` | completeness | `darpa.daily_google_ads` | same on impressions | ratio >= 0.5 / < 0.5 |
| `completeness.meta` | completeness | `darpa.daily_meta` | same on spend; winter -> INFO | ratio >= 0.5 / < 0.5 |
| `completeness.zero_days` | completeness | `darpa.*` | **row count per day**: a day inside each table's own 14-day coverage with zero rows ("a day vanished") | 0 zero-days / any zero-day |
| `heartbeat.ga4` | heartbeat | `darpa.daily_ga4` | **rows actually written for today (PT)** — catches "job exited 0, wrote nothing" | >0 / 0 before 06:00 PT / 0 after |
| `heartbeat.google_ads` | heartbeat | `darpa.daily_google_ads` | same | >0 / 0 before 06:00 PT / 0 after |
| `heartbeat.meta` | heartbeat | `darpa.daily_meta` | rows on the newest date; winter -> INFO | >0 / 0 |
| `heartbeat.clientco` | heartbeat | `darpa.daily_clientco` | **rows actually written for today (PT)** on the bookings ledger (critical) | >0 / 0 before 06:00 PT / 0 after |
| `schema.drift` | schema | `darpa.*` | column set of the four tables vs expected | 0 diffs / any diff |
| `selfcheck.accumulation` | selfcheck | `dq_results` | the monitor is accumulating runs: distinct hours seen in the last 24h vs hours that should have run since the first row | within 2h of expectation / below |

Deliberate design choices, all forced by measured facts:

* **No 3-sigma volume thresholds.** Daily GA4 sessions have a ~38% coefficient of variation, so the
  3-sigma lower bound is *negative* and the alert would never fire. The volume checks use a
  same-weekday rolling median instead.
* **Freshness reads `MAX(date)`, never table metadata.** `daily_meta`'s table
  `lastModifiedTime` is current even though its newest row is 50 days old.
* **`COUNT(*)`/`COUNTIF`, not `numRows`.** `numRows` / `__TABLES__.row_count` exclude the streaming
  buffer.
* **Known issues are reported, not escalated.** The 3 Meta dups (B4) and the Meta winter gap are
  counted and tagged `known_issue` so day one does not scream about things already owned. They
  surface as `DEGRADED` with a reason, or `INFO`, never `DOWN`.
* **Read-only on the warehouse.** Every check is a `SELECT`; the only write is to `darpa_ops`.

## Layout

```
sql/            one .sql per check (each returns status, value, detail) + DDL for the table & view
monitor/checks.py   check registry (name, type, table, sql file, known-issue tag)
monitor/runner.py   runs every check, appends one row per check to dq_results
monitor/status.py   the /status HTTP service (reads v_current_status)
Dockerfile          one image, two roles (default = checks, `python -m monitor.status` = endpoint)
deploy/k8s.yaml     hourly CronJob + status Deployment/Service (what is deployed today)
deploy/cloudrun-intended.md  the Cloud Run job/service/Scheduler commands + the IAM blocker
```

## Run it

```bash
# one check run by hand (needs GOOGLE_APPLICATION_CREDENTIALS for a principal with
# bigquery.dataOwner + bigquery.jobUser on darpa-pipeline)
python -m monitor.runner

# the endpoint
python -m monitor.status           # then: curl -s localhost:8088/status
```

## Deploy

```bash
./deploy/deploy.sh                 # build image -> import into k3s -> apply manifests
kubectl -n darpa-ops get cronjob
kubectl -n darpa-ops create job --from=cronjob/dq-monitor-hourly dq-manual-$(date +%s)
curl -s http://$(hostname -I | awk '{print $1}'):30088/status
```

### Deployment surface, honestly

The brief asks for a Cloud Run job + Cloud Scheduler + a Cloud Run service. **This environment
cannot create any of them**: the only credential available (`clientco-marketing` service account) has
`roles/bigquery.dataOwner` + `roles/bigquery.jobUser` on `darpa-pipeline`, and every
`run.*` / `cloudscheduler.*` / `artifactregistry.*` / `cloudbuild.*` / `bigquery.transfers.*` call
returns `PERMISSION_DENIED` (see `deploy/cloudrun-intended.md` for the verbatim denials). The human
owner gcloud config (`/root/gcfg`) can no longer refresh its token.

So the two roles run on the k3s node instead — identical code, identical SQL, same schedule
(`0 * * * *`, `America/Los_Angeles`), same signal:

* checks: `darpa-ops/dq-monitor-hourly` CronJob
* endpoint: `darpa-ops/dq-status` Deployment + NodePort service, `http://<node>:30088/status`

`deploy/cloudrun-intended.md` holds the exact `gcloud` commands to cut over the moment the IAM
exists; nothing in the code changes.
