# darpa-clientco-loader — Architecture

Hourly Cloud Run job that pulls the **clientco booking manifest** (`clientcoGetManifestEntireDayByDate`, clientco v2.1) plus each booking's **real creation time** (`clientcoSearchBookings`, searchType 103) and MERGEs them into BigQuery, so DARPA holds live booking volume and per-departure passenger manifests beside GA4, Google Ads and Meta spend.

## Data flow

```
clientco clientco (XML POST) ──→ Cloud Run job darpa-clientco-loader (hourly) ──→ BigQuery darpa.daily_clientco
  clientcoGetManifestEntireDayByDate   (one call per day in the window)
  clientcoSearchBookings searchType=103 (one call per DISTINCT booking number)
```

Refresh window: **today − LOOKBACK_DAYS (default 7) … today + FORWARD_DAYS (default 0)**, computed in `America/Los_Angeles` (the business day, not container UTC). One XML POST per day — clientco has no range method.

Booking times are resolved only for booking numbers not already carrying a
`clientcoSearchBookings` timestamp (creation time is immutable), so an hourly refresh
makes a handful of search calls, not ~1,500. `--backfill-timestamps` sweeps
history instead of the manifest and is resumable.

## Source

- **Endpoint:** `https://clientco.clientco.net/clientco/` — XML POST.
- **Methods:** `clientcoGetManifestEntireDayByDate` (the manifest) and `clientcoSearchBookings` with `searchType=103` / `searchText=<numeric bookingNumber>` / `verboseMode=True` (booking creation time). Both read-only; no cancel/payment/cart/check-in call exists in the code.
- **Identity in the request:** `clientcoAccountId=1`, `clientcoUserId=REDACTED`.
- **Response:** `<error>0</error>` + `<methodResponse>` with `<activities>/<activity>/<allBookings>/<booking>`. A `<manifestDate>` that differs from the requested date is a hard error (a silent shift would corrupt the MERGE key). `<error>1</error>` ("Validation error. Check your login credentials") aborts the run. A throttled search answers **HTTP 200 with `<error>2</error>`** ("request throttle limit reached") — the loader treats it as transient and backs off; a sweep paces itself with `BOOKING_TIME_MIN_INTERVAL_SECONDS`.
- **Verified live 2026-11-21:** day 2026-11-21 → 6 activities / 25 bookings / 78 guests; day 2026-11-20 → 2 activities / 3 bookings.
- **Verified live 2026-11-28:** `clientcoSearchBookings` searchType 103 on numeric `bookingNumber` → the booking with `<transactions>`; `searchType=103` on the alphanumeric `bookingReference` returns zero results. clientco documents **no** created-date field, so `booking_created_at` = earliest `<transactionDate>` in the booking's `<timeZone>` (see README).

## Destination

- **Project:** `darpa-pipeline` · **Dataset:** `darpa` · **Table:** `daily_clientco`
- **Grain:** one row per `(date, activity_id, booking_attribute_id)` — one row per passenger, because the manifest emits one `<booking>` element per passenger.
- **Schema:** 43 columns, snake_case; stable IDs are STRING. Full list in `README.md`. `date` is the **travel date** (the manifest date asked for), not the load date; `ingested_at` records the load; `booking_created_at` is when the customer booked (with `booking_created_at_source` provenance).
- The table is created by the loader on first run if absent; no partitioning/clustering, matching the sibling `daily_*` tables.

## Credentials (Secret Manager)

- Secret **`clientco-token`** in project **`REDACTED`** (the token already lived there; it is not copied into `darpa-pipeline`). Cross-project read: the job's service account is granted `roles/secretmanager.secretAccessor` **on that secret**.
- The token is fetched at runtime into a local variable, placed in the XML envelope, and never logged. Nothing about the token is baked into the image or the deploy config.

## Deployment

- **Cloud Run job:** `darpa-clientco-loader`, region `us-west1`, image `us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-clientco-loader@sha256:…` (**pinned by digest**), 1 vCPU / 512Mi, task timeout 900s, `maxRetries: 1`.
- **Runtime SA:** `redacted@example.com` — project-local, because a cross-project SA cannot be acted as from `darpa-pipeline` (same constraint the Meta loader hit).
  - `roles/bigquery.jobUser` on `darpa-pipeline`
  - `WRITER` on dataset `darpa`
  - `roles/secretmanager.secretAccessor` on `REDACTED/clientco-token`
  - `roles/run.invoker` on `darpa-pipeline` (so Scheduler can call `jobs:run`)
- **Cloud Scheduler:** `darpa-clientco-loader-schedule`, `0 * * * *`, `America/Los_Angeles`, HTTP POST → `https://run.googleapis.com/v2/projects/darpa-pipeline/locations/us-west1/jobs/darpa-clientco-loader:run`, OAuth as the job SA, attempt deadline 1200s.

## Idempotency

`MERGE` on `(date, activity_id, booking_attribute_id)`: `WHEN MATCHED` refreshes the booking's mutable state (balance, check-in status, notes, waiver, pickup/dropoff), `WHEN NOT MATCHED` inserts. Re-running any hour, or re-running a past day, converges to the same rows.

`booking_created_at` / `booking_created_at_source` are updated with
`COALESCE(S.x, T.x)` — a booking search that failed this hour can never blank a
timestamp the table already holds. The backfill MERGE touches **only** those two
columns and is keyed on `booking_number` (the timestamp is a property of the
booking, so every passenger row of it is stamped).

Guards, in order:

1. **In-process dedupe** on the MERGE key — identical duplicates collapse; a key that appears twice with *different* values raises `ConflictingDuplicateError` (never pick one silently).
2. **Streaming-buffer retry** on `MERGE` (BigQuery refuses DML over streaming-inserted rows for ~90 min).
3. **Post-merge uniqueness assertion** — any duplicate `(date, activity_id, booking_attribute_id)` in the window fails the run.
4. **Header cross-check** — parsed `passenger_count` sum against clientco's `totalGuests` (logged, not fatal: a booking that spans two activities is counted once per activity).

## Known limits

- **No revenue.** The manifest carries headcounts + balances only. Price/revenue/margin needs Booking Details, Voucher/Invoice Transaction or Price Code — a later phase. Nothing here invents a revenue number.
- **Booking time is inferred from the transaction ledger.** clientco exposes no created-date field on any documented call, so `booking_created_at` is the earliest `<transactionDate>` (clientco writes the first transaction when the booking is confirmed). Known edge: a booking voided before payment, or a fully comped booking with no transaction, stays `NULL`; a booking whose first payment was a deposit later refunded keeps its original date (MIN, not latest).
- **Current booking volume never appears before its trip date.** The manifest only lists a booking on its travel date, so a booking made today for next August is not in the warehouse until August. `booking_created_at` is therefore only *retrospectively* accurate for long-lead bookings — a live feed of new bookings needs a different source (the manifest cannot provide it).
- A day with no bookings produces **no rows**, which looks the same as a day that failed to load. The per-day log line (`X activity(ies), Y booking row(s)`) is the signal; a failed pull raises rather than logging zero.
- `activity_time` is stored verbatim (`09:30`, `10:30:00`); the format is inconsistent in clientco's own payload.
- Manifests are live: a booking cancelled after the lookback window closes will keep its last-seen row until the window next covers that date.
