# darpa-clientco-loader

Hourly Cloud Run job that pulls the **clientco daily booking manifest** and lands it in BigQuery, so DARPA can see booking volume and *who is on each boat* next to ad spend and GA4 traffic.

This is the fourth loader in the DARPA pipeline, alongside `darpa-ga4-loader`, `darpa-google-ads-loader` and `darpa-meta-loader`. It follows the same shape: Python, credentials from Secret Manager, one target BigQuery table, hourly Cloud Run job + Cloud Scheduler, `MERGE` keyed on stable IDs.

```
clientco clientco v2.1 (clientcoGetManifestEntireDayByDate)
        │  hourly, one XML POST per day in the window
        ▼
Cloud Run job  darpa-clientco-loader   (us-west1, project darpa-pipeline)
        │  parse → one row per passenger → MERGE
        ▼
BigQuery  darpa.daily_clientco   keyed on (date, activity_id, booking_attribute_id)
```

## What is in the table

Grain: **one row per passenger (booking attribute) per activity per travel date.**

> clientco's manifest emits one `<booking>` element **per passenger**, not per booking:
> a group reservation (one `booking_number`) with N people arrives as N elements,
> each with its own `booking_attribute_id`, guest name and 1-person passenger
> count. The unique row identity is therefore `booking_attribute_id`.
> `booking_number` is the *group* — it repeats once per passenger and is the
> column you GROUP BY to reassemble a group.

| group | columns |
|---|---|
| key | `date` (travel date), `activity_id`, `booking_attribute_id` |
| activity | `activity_name`, `availability`, `capacity`, `guide_count`, `guides_json` |
| booking | `booking_number` (the group), `group_name`, `supplier_confirmation_number`, `voucher_id`, `has_signed_waiver`, `activity_time`, `activity_type_id`, `notes`, `client_id` |
| guest | `guest_first_name`, `guest_last_name`, `mobile`, `email` |
| headcount | `seniors`, `adults`, `students`, `children`, `infants`, `passenger_count` (derived sum), `passengers_as_string` |
| ops | `checked_in_status`, `pickup_location`, `pickup_time`, `pickup_location_time`, `dropoff_location`, `dropoff_time`, `dropoff_location_time`, `airlines` |
| money (balance only) | `outstanding_balance`, `has_outstanding_balance`, `balance`, `balance_formatted` |
| attribution | `booking_created_at`, `booking_created_at_source` |
| load | `ingested_at` |

`guides_json` is a JSON array of `{"user_id","first_name","last_name"}` (STRING, queryable with `JSON_QUERY_ARRAY`). Guides are stored, not counted, because clientco also lists venues/vehicles as "guide" records (`WC- Gainey`, `Vehicle- Maisie`).

String values are kept **verbatim** (`activity_time` is `10:30`, `10:30:00` or `09:30` depending on the activity — it is not normalised, because normalising was how a booking time previously got mangled). Empty XML elements become `NULL`, never `""`.

## The revenue gap (read this before joining to spend)

**The manifest does not carry money beyond a balance.** It has passenger headcounts, `outstandingBalance` and `balance` — that is, what is still *owed*. It has **no price, no revenue, no margin, no cost**. Do not derive revenue from it: a booking whose balance is $0 was paid, but the $0 does not tell you what was paid.

Revenue per booking requires a different clientco method, all read-only, for a later phase:

- **Booking Details** — `clientcoGetBookingDetails`-family call; single-booking detail, includes pricing/totals.
- **Voucher/Invoice Transaction** — `Transaction Details` → voucher/invoice node; the invoice lines behind a booking.
- **Price Code** — the configured price codes a booking's lines reference.

Named from clientco's own index (`https://docs.clientco.com/clientco/llms.txt`, 2026-11-21). Until one of those is loaded, `darpa.daily_clientco` answers *how many people booked and who is on the boat*, not *how much money it made*.

## Booking creation time (attribution) — `booking_created_at`

`booking_created_at` is when the **customer booked**, not when the tour departs and
not when this loader first saw the row. Attribution depends on it: a summer tour
booked in February only appears in the manifest on its **trip date**, so a
conversion timestamped at trip time lands months after the click, past Google's
~90-day and Meta's ~7-day match windows, and is silently lost.

The manifest carries **no creation date** (`0` future-dated rows in the table —
a booking simply does not exist here until its trip day). The loader therefore
asks clientco for it directly:

- `clientcoSearchBookings`, `searchType=103` (**Booking ID**), `searchText` = the
  numeric `bookingNumber` (the manifest's `booking_number`), `verboseMode=True`,
  `includeCancelled=True`.
- clientco exposes no dedicated "created" field on any documented booking call. The
  only creation signal it returns is the transaction ledger — clientco writes the
  first payment/voucher transaction when the booking is confirmed — so
  `booking_created_at` is the **earliest `<transactionDate>`**, converted from
  the booking's own `<timeZone>` to UTC.
- `booking_created_at_source` records provenance: `clientcoSearchBookings` for a real
  clientco time, `derived_min_ingested_at` for the legacy fake (kept only so history
  is never silently relabelled). Never mix the two in one time series.
- A booking with no transactions (fully comped / voided before payment) gets
  `NULL`, not a guess. The MERGE `COALESCE`s it, so a failed lookup can never
  erase a timestamp we already have.

Only distinct booking numbers are looked up, and bookings already carrying a
`clientcoSearchBookings` timestamp are skipped (creation time is immutable), so the
hourly refresh costs a handful of calls. clientco throttles bursts (HTTP 200 with
`<error>2</error>`), so a history sweep paces itself:
`BOOKING_TIME_MIN_INTERVAL_SECONDS` (default 0) spaces calls client-side.

```bash
# one-off: give every booking in history its real creation time (resumable —
# re-running only touches bookings still on the derived/NULL value)
gcloud run jobs execute darpa-clientco-loader --region=us-west1 --project=darpa-pipeline \
  --args=--backfill-timestamps \
  --update-env-vars BOOKING_TIME_MIN_INTERVAL_SECONDS=1.0,BOOKING_TIME_WORKERS=4 --wait

# small trial first
gcloud run jobs execute darpa-clientco-loader --region=us-west1 --project=darpa-pipeline \
  --args=--backfill-timestamps,--limit=50 --wait
```

## Read-only guarantee

This loader makes exactly two clientco calls, both read-only:
`clientcoGetManifestEntireDayByDate` (the manifest) and `clientcoSearchBookings`
(booking creation times). No cancel, no payment, no cart, no check-in. The token
is read from Secret Manager at runtime into memory and is never logged or written
anywhere; every log line passes through a PII redactor for guest email/phone.

## Running it

```bash
# deployed: Cloud Scheduler fires the job hourly (see setup.md)
gcloud run jobs execute darpa-clientco-loader --region=us-west1 --project=darpa-pipeline --wait

# one-off single day (safe, idempotent)
gcloud run jobs execute darpa-clientco-loader --region=us-west1 --project=darpa-pipeline \
  --args=--date=2026-11-21 --wait

# wider backfill
gcloud run jobs execute darpa-clientco-loader --region=us-west1 --project=darpa-pipeline \
  --args=--lookback-days=60 --wait

# fetch + parse, write nothing
gcloud run jobs execute darpa-clientco-loader --region=us-west1 --project=darpa-pipeline \
  --args=--dry-run --wait
```

Local (needs `gcloud auth application-default login`):

```bash
pip install -r requirements.txt
BQ_PROJECT=darpa-pipeline BQ_DATASET=darpa python3 main.py --dry-run --date=2026-11-21
```

## Verification queries

```sql
-- row count and date span
SELECT COUNT(*) AS rows, MIN(date) AS first_day, MAX(date) AS last_day
FROM `darpa-pipeline.darpa.daily_clientco`;

-- the MERGE key must be unique (the job asserts this every run, too)
SELECT COUNT(*) AS duplicate_keys FROM (
  SELECT date, activity_id, booking_attribute_id
  FROM `darpa-pipeline.darpa.daily_clientco`
  GROUP BY date, activity_id, booking_attribute_id HAVING COUNT(*) > 1
);

-- who is on each departure tomorrow
SELECT date, activity_name, activity_time, guide_count, booking_number,
       guest_first_name, guest_last_name, passenger_count, checked_in_status
FROM `darpa-pipeline.darpa.daily_clientco`
WHERE date = DATE_ADD(CURRENT_DATE(), INTERVAL 1 DAY)
ORDER BY activity_name, activity_time, guest_last_name;

-- booking time vs trip time: real booking dates must span MONTHS of history,
-- not the 2-3 days the row was first ingested on
SELECT booking_created_at_source AS source, COUNT(*) AS rows,
       MIN(DATE(booking_created_at)) AS first_booking_day,
       MAX(DATE(booking_created_at)) AS last_booking_day,
       COUNTIF(booking_created_at > TIMESTAMP(date)) AS created_after_trip
FROM `darpa-pipeline.darpa.daily_clientco`
GROUP BY source;

-- lead time distribution (0 = booked the day of the trip)
SELECT APPROX_QUANTILES(DATE_DIFF(date, DATE(booking_created_at), DAY), 100)[OFFSET(50)] AS p50_days,
       APPROX_QUANTILES(DATE_DIFF(date, DATE(booking_created_at), DAY), 100)[OFFSET(90)] AS p90_days,
       MAX(DATE_DIFF(date, DATE(booking_created_at), DAY)) AS max_days
FROM `darpa-pipeline.darpa.daily_clientco`
WHERE booking_created_at IS NOT NULL;
```

## Tests

`pytest -q` — offline only (synthetic manifests; no network, no BigQuery).
