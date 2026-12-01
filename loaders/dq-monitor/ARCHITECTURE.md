# Architecture

```
                       (hourly, 0 * * * *, America/Los_Angeles)
  k8s CronJob  darpa-ops/dq-monitor-hourly  ──┐
  [intended: Cloud Run job darpa-dq-monitor]  │
                                              ▼
                              monitor/runner.py  (one process, 19 checks)
                                              │  SELECT only
              ┌───────────────────────────────┼───────────────────────────────┐
              ▼                               ▼                               ▼
      darpa.daily_ga4               darpa.daily_google_ads            darpa.daily_meta
              │                               │                               │
              └───────────────┬───────────────┘                               │
                              ▼                                               │
                  darpa_ops.dq_results  ◄──── one row per check per run ──────┘
                              │
                              ▼
                  darpa_ops.v_current_status     (newest run -> OK / DEGRADED / DOWN)
                              │
                              ▼
      monitor/status.py  /status  ◄── curl, a dashboard, a script, a human
      [intended: Cloud Run service darpa-dq-status]
```

## Components

**`monitor/runner.py`** — the hourly check job. For each registered check it executes one SQL file
that returns `(status, value, detail)`, then appends one row per check to `darpa_ops.dq_results` in
a single streaming insert, all tagged with a shared `run_id` and `run_ts`. It reads *data*, never
job exit codes. A check that throws becomes a row with `status=ERROR` instead of killing the run,
so a broken check is visible rather than silent. Exit code 0 means "results were recorded" (a FAIL
is a finding, not a job failure); exit code 1 means "results could not be written".

**`sql/*.sql`** — one file per check, the actual assertions. Keeping the logic in SQL means the
check reads the warehouse directly and the thresholds are reviewable in one place.

**`darpa_ops.dq_results`** — the source of truth. `run_id, run_ts, check_name, check_type,
table_name, status, value, detail, known_issue`; partitioned by `DATE(run_ts)`, clustered by
`check_name`. Nothing else in the project writes here.

**`darpa_ops.v_current_status`** — collapses the newest run into one signal:
`DOWN` if there is no run, the newest run is older than 180 minutes (dead-man's switch), a check
errored, or a critical (`freshness`/`heartbeat`) check failed; `DEGRADED` if there are any warnings
or non-critical failures; else `OK`. The `checks` array carries the per-check breakdown with the
`known_issue` tag, so `DEGRADED` always comes with a reason.

**`monitor/status.py`** — stdlib HTTP server, `/status`, `/checks`, `/`, `/healthz`. It answers
`503` when the signal is `DOWN` and `200` otherwise, and it answers `DOWN` even when the BigQuery
query itself fails — an endpoint that cannot see the data must not claim health. A 15-second cache
keeps a burst of curls from hammering BigQuery.

## Failure modes this is built to survive

| failure | what it looked like before | what it looks like now |
|---|---|---|
| loader exits 0, writes no rows | invisible for 49 days | `heartbeat.*` FAIL -> `DOWN` |
| loader stops refreshing a table | invisible | `freshness.*` FAIL -> `DOWN` |
| duplicate rows pile up | found by a manual audit | `uniqueness.*` WARN -> `DEGRADED` (or PASS once B3 landed) |
| a busy day collapses to zero | invisible | `completeness.*` FAIL -> `DEGRADED` |
| a loader renames a column | breaks a downstream report | `schema.drift` FAIL -> `DEGRADED` |
| **the monitor itself dies** | n/a — nothing was watching | `liveness.monitor` FAIL + `age_minutes > 180` -> `DOWN` |

## What this deliberately does not do

* No email, no paging, no notification channels, no alert policies. The endpoint is the delivery
  mechanism the brief asked for; anything that wants to escalate can poll it.
* No writes to the `darpa` tables, no changes to the loaders.
* No raw event-level data in results. Every check is aggregate-only (`date`-level counts and sums);
  no `user_pseudo_id`, no `transaction_id`, nothing row-identifying reaches `dq_results` or the logs.
