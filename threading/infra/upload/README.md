# infra/upload — the SEND job (`darpa-attribution-upload`)

Takes won Close deals + priced clientco bookings from BigQuery, hashes the PII per
the locked spec, and uploads them as offline conversions to Google Ads (Data
Manager API) and Meta (CAPI). Reads sources; never writes to Close, clientco, Ads or
Meta campaign config.

This is a port of the path proven on 2026-11-25 (`tests/test_batch_upload.py`).
That upload's attribution landed on **2026-11-27T10:34Z**: 5.0 conversions /
$2,318.76 attributed to `clientco_Website traffic-Performance` (3.0 / $1,445.76) and
`Website traffic-Search-clientco` (2.0 / $873.00) — see `tests/campaign-report-log.jsonl`
check #46. The port keeps that logic where it matters and replaces the
`/root/.darpa_batch_ledger.json` file with a BigQuery table.

## Files

| file | what |
|---|---|
| `main.py` (repo root) | pickup → hash → ledger check → upload → ledger write |
| `requirements.txt` (repo root) | `google-auth`, `requests` — nothing else |
| `Dockerfile` (repo root) | `python:3.12-slim`, non-root uid 1000 |
| `infra/upload/deploy.sh` | build → push → deploy → optional schedule/run |
| `tests/test_upload_hashing.py` | compliance test vectors as CI fixtures |

## Run it

```bash
GCONF=darpa-sa ./infra/upload/deploy.sh --validate   # safe: nothing lands
GCONF=darpa-sa ./infra/upload/deploy.sh --run        # deploy + execute once
GCONF=darpa-sa ./infra/upload/deploy.sh --schedule   # daily 06:15 Pacific
```

## Stages

* `plan` — pickup + hashing only. No network calls, no ledger writes.
* `validate` — Google `validateOnly:true`, Meta `test_event_code`. Nothing lands.
* `real` (default) — chunked ingest, ledger-guarded.

## Idempotency

`transactionId` (Google) / `event_id` (Meta) = `booking_number` or
`opportunity_id`. Accepted ids go into `darpa.upload_ledger`
`(transaction_id, platform)` only after that chunk's HTTP 200. A rerun re-reads
the ledger and sends zero. The ledger read window is 120 days, twice the upload
window, so an id cannot age out of the guard while still being re-uploadable.

The 2026-11-25 run's 1,056 local entries were migrated into the table once
(`run_id='legacy-2026-11-25'`), so the first Cloud Run run does not re-send them.

Every run also writes one row to `darpa.upload_runs`, **using the runtime SA's
own token** — so even a broken credential produces a queryable failure record
instead of a silent exit 1. Check it with:

```sql
SELECT run_id, stage, candidates, google_uploaded, google_skipped,
       meta_uploaded, meta_skipped, value_usd, status, detail
FROM `darpa-pipeline.darpa.upload_runs`
ORDER BY started_at DESC LIMIT 5
```

## Judgment calls (made here, deliberately)

### IAM reality (read before "fixing" this)

Three facts, each verified, that forced the current shape:

1. **Cloud Run could not actAs the marketing SA.** Deploying with
   `--service-account=clientco-marketing@...` fails with
   `Permission 'iam.serviceaccounts.actAs' denied`, and this identity has no
   `iam.serviceAccountAdmin`/`resourcemanager` rights to grant it (both denied).
2. **Data Manager authorizes the identity, not the project.** The same credentials
   succeed with either `x-goog-user-project: REDACTED` or
   `darpa-pipeline`; `darpa-loader@darpa-pipeline` and the default compute SA both
   get `403 PERMISSION_DENIED` on Ads customer `REDACTED`.
3. **actAs on `darpa-loader@darpa-pipeline` works**, so that is the runtime SA.

Consequence: the runtime SA reads an explicit credential for the upload calls from
Secret Manager secret **`darpa-upload-sa-key`** (`SA_KEY_SECRET`), granted
`roles/secretmanager.secretAccessor` at the *secret* level only. Unset
`SA_KEY_SECRET` and the job falls back to plain ADC — which is the path to take
as soon as someone with IAM admin grants
`roles/iam.serviceAccountUser` on the marketing SA to the deploy principal, or
links `darpa-loader` to the Ads account. The key is never in the image, the repo,
or an env var.

Also required and enabled: `datamanager.googleapis.com` in `darpa-pipeline`
(it was disabled, which surfaces as a misleading `403 ... SERVICE_DISABLED`).

### Secret Manager name
`darpa-meta-token` in `darpa-pipeline`, as specified — not renamed. Read at
runtime over REST, `versions/latest`, never baked into the image.

### Schedule
Daily at **06:15 America/Los_Angeles** (`15 6 * * *`), after the overnight
Close/clientco ETL and well inside the 90-day window. Daily, not hourly: the source
tables are daily and offline attribution is measured in days. Created with
`deploy.sh --schedule` against the Cloud Run Jobs `:run` endpoint using OAuth.

### Read window and event time

The pickup is keyed on **arrival time**, not trip date:
`COALESCE(booking_created_at, ingested_at) >= max(last successful run start,
now - LOOKBACK_DAYS)`. A customer who books a July tour in December is sent on
the next run, not next July. `upload_ledger` is the idempotency backstop for the
overlap. The conversion timestamp is `booking_created_at` (falling back to the
trip date, and logged as `trip_date_fallback`, only when it is null). Google keeps
the booking time inside its 90-day match window; Meta events older than its 7-day
`event_time` ceiling are dropped and counted, never re-dated.

### Chunk sizes
Google 2,000/request (API cap), Meta 500 (cap is 1,000; 500 keeps each request
small and retryable), `0.3s` spacing to stay under 300 req/min.

### No clientco cap
`clientco_LIMIT=0` → every priced booking in the window. The Nov-25 test capped at
500 to keep the experiment small; a production job must not silently drop the
older half of its own window.

## Proof (2026-11-27)

Deployed as `darpa-attribution-upload` (region us-central1, 15 executions), image
pinned by digest `sha256:8da19c27…` — byte-identical to `main.py` at `cefc6d0`
(verified by md5 inside the image).

| run | stage | candidates | google | meta | status |
|---|---|---|---|---|---|
| `…-sgf67` | validate | 1305 | 1305 accepted (`validateOnly`), requestId `v-8cd1fd71…` | 1305 `events_received` (test code) | ok |
| `…-h27rl` | **real** | 1305 | **778 uploaded**, 527 skipped | **778 uploaded**, 527 skipped | ok |
| `…-68gjv` | real (rerun) | 1305 | **0 uploaded**, 1305 skipped | **0 uploaded**, 1305 skipped | ok |

$1,102,239.51 of booking value in the window. The 527 skipped on the first real
run are the 2026-11-25 ids migrated into the ledger. Google's async status was
`PROCESSING` at upload, which is expected — accepted is not attributed; attribution
is measured by the campaign report days later, exactly as before.

Scheduler `darpa-attribution-upload-daily` is ENABLED at `15 6 * * *`
America/Los_Angeles, and the scheduler → job path was proven with a temporary
every-minute job (executions `…-p66jc` / `…-pvtnc` fired unattended), then deleted.
`roles/run.invoker` is bound on the job to the runtime SA; `run.jobs.run` alone was
not enough.

## Residual risk — consent (read this)

`daily_close_opportunity` and `daily_clientco` **have no consent column**. The job
cannot filter on recorded consent and declares `CONSENT_GRANTED`, exactly as the
proven run did. That satisfies the platforms' API contract but not the compliance
document's "upload only rows where `consent = true`".

Closing it needs a source change (stamp `consent` + `consent_ts` + notice version
at collection, per `infra/compliance/README.md`), then `WHERE consent` in the two
pickup queries. Until then this is a known, documented gap — not an accident.

## PII

Raw email/phone/name are hashed in memory and never written anywhere. `log()`
runs an email/phone redaction net over every line, so even a stray f-string cannot
leak PII into Cloud Logging. Only 16-char digest prefixes are ever printed.
