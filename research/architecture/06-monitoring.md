# 06 — Monitoring (data-quality watchman)

Built by **B6**. No email / no paging — the delivery mechanism is a **checkable status endpoint**, not alerts to humans.

## Why

The Meta pipe went ~49 days without a single fresh row while reporting "success" every hour, and nobody knew — because "job exited 0" is not the same as "fresh data landed." The watchman measures the **data**, not the job exit code.

## What runs

- An hourly **Cloud Run job** (same shape as the loaders) runs a read-only check suite and writes one row per check to `darpa_ops.dq_results`.
- A small **Cloud Run service** exposes a `/status` route that reads the latest `dq_results` and returns a machine- and human-readable signal.

## Checks

| Check | What it detects |
|---|---|
| **freshness** | `MAX(date)` per table vs expected (data age exceeds SLA). Uses the data's `MAX(date)`, never table metadata — `lastModifiedTime` stays fresh even when no rows land. |
| **uniqueness** | duplicate-key counts on all three tables (0 after B3/B4). |
| **completeness / volume** | row count per day per table (flag a day that drops to 0 unexpectedly). |
| **write heartbeat** | "job succeeded but wrote nothing" — the exact silent failure that bit Meta. |
| **dead-man's switch** | if the monitor itself stops running, that must be visible (a liveness row + the endpoint reports DOWN). |

## The status signal

`GET /status` → `OK` / `DEGRADED` / `DOWN`, plus a per-check breakdown. Anything (a dashboard, a script, a human) can hit it and read "is the pipeline working."

## Deliberate non-alerts (known issues, not failures)

The check does **not** hard-fail on the known-legacy conditions — those are being fixed at source and a naive check would cry wolf on day one:

- 269 Google Ads duplicate rows (B3 fixed),
- 3 Meta duplicate rows (B4 fixed),
- Meta winter $0 (deliberate seasonal pause).

## Statistical note

A static 3-sigma volume threshold is useless on this data (daily GA4 sessions have a ~38% coefficient of variation). The check uses a same-weekday / rolling-median baseline instead.

## Objects

| Object | Purpose |
|---|---|
| `darpa_ops.dq_results` | one row per check per run: `(check_name, table, run_ts, status, value, detail)` |
| `darpa_ops.v_current_status` | latest rollup → feeds `/status` |

Repo: `clientco/darpa-dq-monitor`.
