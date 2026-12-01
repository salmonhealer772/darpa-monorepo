# darpa-close-loader

Hourly Cloud Run job that pulls **Close.com CRM** — leads and opportunities — and lands them in BigQuery, so DARPA can see the sales pipeline and the won deals that never touch clientco's online calendar, next to ad spend, GA4 traffic and bookings.

This is the **fifth** loader in the DARPA pipeline, alongside `darpa-ga4-loader`, `darpa-google-ads-loader`, `darpa-meta-loader` and `darpa-clientco-loader`. Same shape: Python, API key from Secret Manager, Cloud Run job + Cloud Scheduler, `MERGE` keyed on stable ids.

```
Close.com REST API v1  (https://api.close.com/api/v1/)
        │  HTTP Basic auth — API key as username, empty password
        │  paginate with _skip / _limit + has_more
        ▼
Cloud Run job  darpa-close-loader   (us-west1, project darpa-pipeline)
        │  one row per lead / per opportunity → MERGE
        ▼
BigQuery  darpa.daily_close_lead  ·  darpa.daily_close_opportunity
```

## Code layout

One table per spec, one module per Close object, so B2–B5 can each add their
object without touching the shared code or the run loop:

```
loaders/close/
  main.py           CLI + the run loop — object-agnostic; pulls, dedupes,
                    MERGEs and asserts for every table spec it is given
  close_client.py   the shared read-only client: Secret Manager auth, the
                    `_fields` projection, _skip/_limit paging, 429/5xx backoff.
                    Exposes `client_for(key) -> get(path, params) -> dict`
  close_fields.py   custom-field resolution and value coercion — pure functions
                    (dates, timestamps, cents, booleans, nested JSON, the
                    channel normalizer, contact/address derivation)
  close_bq.py       the MERGE helper: SQL generation, schema reconciliation,
                    chunked writes, the post-merge uniqueness assertion
  objects/
    __init__.py     the registry: MODULES, ENABLED, specs(), validate()
    table_spec.py   TableSpec — the table descriptor the loop consumes
    run_context.py  the per-run context (the lead index the deal join needs)
    lead.py         GET /lead/         -> daily_close_lead
    opportunity.py  GET /opportunity/  -> daily_close_opportunity
  tests/            offline pytest suite (synthetic payloads, no network)
```

An object module declares `TABLES`, a tuple of table specs:

| field | meaning |
|---|---|
| `name` | BigQuery table — the MERGE target (`daily_close_lead`) |
| `schema` | `(column, BigQuery type)` in write order; `[0]` is the MERGE key |
| `keys` | the MERGE key columns |
| `build(payloads, ingested_at)` | pure row builder — no I/O, no clock |
| `fetch(get)` | pulls payloads through the shared client, which hands it only `get(path, params)`; it never sees the API key |
| `source` | the endpoint(s) it reads, for logs and docs |

plus an optional `summarise`/`log_summary(rows)` for a per-run log line.

A module may instead declare the **module-level** form (`NAME`, `ENDPOINT`,
`TABLE`, `FIELDS`, `SCHEMA`, `KEYS`, `DERIVED`, `build_rows`, optional `fetch`) —
one table per module, the shape B2–B5's modules use. `objects.specs_for()` adapts
either shape, so nothing has to be rewritten to be wired.

**Adding an object:** write `objects/<name>.py` against that contract and add it
to `MODULES` in `objects/__init__.py`. Its tables join the loop automatically:
projection, schema, MERGE, chunking, missing-column DDL and the uniqueness
assertion all follow from the declaration. The loop duck-types the spec, so a
module with its own `TableSpec` class (as `objects/activity.py` and
`objects/engagement.py` have) plugs in unchanged.

**Not wired yet** (owned by the other engineers, listed in `objects/__init__.py`):
`contact` (B2), `activity` (B3), `event` (B4), `dimensions` + `engagement` (B5).
They are deliberately not imported until wired — a half-written module must not
be able to break the hourly pull of the two live tables.

## Why Close.com (it closes the revenue hole)

DARPA's money sources today are GA4 (traffic — unreliable for revenue) and clientco (online bookings). But the **biggest-ticket** bookings — group, team, school, and all of clientco — never hit clientco's online calendar; they go through a human quote/contact flow, so their revenue is invisible to every other loader.

Close.com is where that sales motion lives: **leads** (the account + its contacts) and **opportunities** (the deal, its value and won/lost state). Streaming it:

1. **Fills the revenue hole** — won opportunities are the group/team/CTB money clientco can't see.
2. **Supplies identity** — a contact's `email`/`phone` is the join key back to clientco's booking `email`/`mobile`, the cross-channel bridge that makes lifetime-value attribution possible at all.

## The attribution reality (read before designing any join)

Close.com records "where did this lead come from" in exactly one place: the lead custom field **"How did they hear about us/contact us?"** — a dropdown. Its choices are coarse *channels*, not ads:

`Google`, `Search Engine`, `Facebook, Insta, Twitter, other Social Media`, `Called clientco directly (phone)`, `Emailed us directly`, `Online Chat`, `Friend`, `Hotel Referral`, `DMC Referral`, `School/fellow teacher Referral`, `Visit clientco Referral`, `Request for Proposal form - CTB website`, `Request for Proposal form - clientco website`, `Outbound`, `Repeat`, `Other`, …

There is **no campaign name, no ad id, no gclid, no UTM** on the lead or the opportunity, and the field is frequently left blank. Consequences:

- **Possible today:** tag revenue to a *channel* — `google` / `search` → Google Ads, `facebook-social` → Meta, everything else → organic.
- **Not possible today:** tag revenue to a *specific campaign or ad*. That needs either the office logging the campaign/UTM in Close, or a click-id captured at form-fill and stored on the lead.

The loader stores the raw choice verbatim as `lead_source` and a normalized bucket as `lead_source_channel`, so the channel-level join works today and nothing is thrown away if campaign data is added later.

## What lands in each table

Two flat, wide tables — deliberately shaped like `daily_clientco` (denormalized, one row per record, `ingested_at`). Identity and source are denormalized onto the revenue row so tagging revenue to a channel is a single query.

### `daily_close_opportunity` — one row per deal (the money table, 43 columns)

| column | from Close | clientco equivalent |
|---|---|---|
| `opportunity_id` (key) | `id` | `booking_attribute_id` |
| `lead_id` | `lead_id` | `booking_number` (the group) |
| `lead_name` | `lead_name` | `activity_name` |
| `contact_id`, `contact_name` | `contact_id`, `contact_name` | `guest_first_name` |
| `contact_email`, `contact_phone` | primary contact's `emails[0]` / `phones[0]` | `email`, `mobile` |
| `value` (cents), `value_currency`, `value_period` | `value`, `value_currency`, `value_period` | — |
| `status_type`, `status_label`, `date_won`, `date_lost` | same | `checked_in_status` |
| `confidence`, `expected_value` | same | — |
| `lead_source`, `lead_source_channel` | lead's "how did they hear" field | — |
| `trip_start_date`, `trip_end_date` | lead custom fields | `date` (travel date) |
| `date_updated` | Close's last-modified stamp | — |
| **B1 additions** | | |
| `pipeline_id`, `pipeline_name` | `pipeline_id`, `pipeline_name` | — |
| `user_id`, `user_name` | `user_id`, `user_name` (the owner) | — |
| `date_created` | `date_created` | — |
| `status_id`, `status_display_name` | `status_id`, `status_display_name` | — |
| `value_formatted` | `value_formatted` | — |
| `annualized_value`, `annualized_expected_value` | same (cents) | — |
| `created_by`, `created_by_name`, `updated_by`, `updated_by_name` | same | — |
| `note`, `note_html` | same (raw) | — |
| `is_stalled`, `suggested_action`, `stall_status` | same (`suggested_action` / `stall_status` as JSON) | — |
| `attachments` | `attachments[]` as JSON | — |
| `organization_id` | `organization_id` | — |
| `ingested_at` | load timestamp | `ingested_at` |

### `daily_close_lead` — one row per lead (the account + attribution context, 31 columns)

| column | from Close |
|---|---|
| `lead_id` (key) | `id` |
| `lead_name` | `name` / `display_name` |
| `status_label` | `status_label` |
| `address` | `addresses[0]` flattened |
| `lead_source`, `lead_source_channel` | "how did they hear" field |
| `contacts_json` | full `contacts[]` (like clientco's `guides_json`) |
| `primary_email`, `primary_phone` | first contact's email/phone |
| `trip_start_date`, `trip_end_date` | custom fields |
| `budget`, `group_size`, `county`, `activity_category` | custom fields |
| `date_updated` | `date_updated` |
| **B1 additions** | |
| `date_created` | `date_created` |
| `status_id` | `status_id` |
| `created_by`, `created_by_name`, `updated_by`, `updated_by_name` | same |
| `description` | `description` |
| `url`, `html_url` | same |
| `organization_id` | `organization_id` |
| `contact_ids` | `contact_ids` as JSON |
| `contacts_summary` | `contacts_summary` |
| `primary_address_full`, `primary_address_summary` | same |
| `ingested_at` | load timestamp |

> **`value` is in cents** — `636260` = `$6,362.60` (matches Close's `value_formatted`). Normalize to dollars before summing; never sum across `value_period` (`one_time` vs `monthly` vs `annual`). `annualized_value` and `annualized_expected_value` are cents too.

> **`date_created` is a TIMESTAMP**, kept as Close sends it so the instant survives; `DATE(date_created)` in `America/Los_Angeles` is the spend day. `date_won` / `date_lost` stay DATE (business-day semantics).

## Dedupe warning (read before summing revenue)

Close has a **won** opportunity status `Booked in clientco` — those deals are *also* in `daily_clientco`. Treat `daily_close_opportunity` as "the group/quote revenue clientco can't see": when summing Close-side revenue, **exclude `status_label = 'Booked in clientco'`** (and anything with `status_type != 'won'`) so you don't double-count.

## Channel normalization (`lead_source_channel`)

`google` → `Google` · `search` → `Search Engine` · `facebook-social` → `Facebook, Insta, Twitter, other Social Media` · `direct` → `Called…`, `Emailed…`, `Online Chat` · `referral` → `Friend`, `Hotel Referral`, `DMC Referral`, `School…Referral`, `Visit clientco Referral` · `repeat` → `Repeat*`, `Previous "Did Not Book" lead` · `outbound` → `Outbound` · `web-form` → `Request for Proposal form - … website` · `other` → everything else. Empty field → `NULL`.

## Read-only guarantee

This loader only GETs: `GET /api/v1/lead/` and `GET /api/v1/opportunity/`. No create/update/delete exists in the code — it is read-only by construction, and every request goes through one function (`close_client.close_get`) whose verb is fixed to GET. The API key is read from Secret Manager at runtime into memory and never logged or written anywhere.

## Auth

Close.com uses HTTP Basic auth with the **API key as the username and an empty password**:

```
Authorization: Basic base64("<key>:")
```

The key lives in Secret Manager as `darpa-close-key` (project `darpa-pipeline`). Base URL `https://api.close.com/api/v1/`.

## Sync strategy (idempotent MERGE)

List endpoints paginate with `_skip`/`_limit` and return `has_more` (some orgs cap `_skip` at 35,000 — above that, use the Export endpoint). Each run pulls the full object set and `MERGE`s on the object id, so re-runs are safe and duplicates impossible. Rate limits are per endpoint group and reported in the `ratelimit` header (`limit`/`remaining`/`reset`); the loader backs off exponentially on `429`.

### Column evolution

`ensure_table` creates a missing table with the declared schema, and on an
existing table **adds only the columns it lacks** (`ALTER TABLE … ADD COLUMN IF
NOT EXISTS`). It never drops a column and never changes a type: a declared type
that disagrees with the live table is logged as a warning and left alone. So
adding a column to a module's `SCHEMA` is enough to land it on the next run —
no manual DDL, and no window where the MERGE would fail on an unknown column.

## Running it

```bash
# deployed: Cloud Scheduler fires hourly (see setup.md)
gcloud run jobs execute darpa-close-loader --region=us-west1 --project=darpa-pipeline --wait

# fetch + parse, write nothing
gcloud run jobs execute darpa-close-loader --region=us-west1 --project=darpa-pipeline \
  --args=--dry-run --wait
```

## Verification queries

```sql
-- won revenue by channel (excludes the clientco-booked overlap)
SELECT lead_source_channel, SUM(value)/100 AS won_usd, COUNT(*) AS deals
FROM `darpa-pipeline.darpa.daily_close_opportunity`
WHERE status_type = 'won' AND status_label != 'Booked in clientco'
GROUP BY 1 ORDER BY 2 DESC;

-- won revenue by pipeline and rep (columns added by B1)
SELECT pipeline_name, user_name, SUM(value)/100 AS won_usd, COUNT(*) AS deals
FROM `darpa-pipeline.darpa.daily_close_opportunity`
WHERE status_type = 'won' AND status_label != 'Booked in clientco'
GROUP BY 1, 2 ORDER BY 3 DESC;

-- lead→deal lag: how long after a lead entered Close did the deal open?
SELECT DATE_DIFF(DATE(o.date_created, 'America/Los_Angeles'),
                 DATE(l.date_created, 'America/Los_Angeles'), DAY) AS lag_days,
       COUNT(*) AS deals
FROM `darpa-pipeline.darpa.daily_close_opportunity` o
JOIN `darpa-pipeline.darpa.daily_close_lead` l USING (lead_id)
WHERE o.date_created IS NOT NULL AND l.date_created IS NOT NULL
GROUP BY 1 ORDER BY 1;

-- MERGE keys must be unique
SELECT opportunity_id, COUNT(*) c
FROM `darpa-pipeline.darpa.daily_close_opportunity`
GROUP BY 1 HAVING c > 1;
```

## Tests

```bash
cd loaders/close && pytest -q     # offline: synthetic Close payloads, no network
```

The suite pins the **live 17 + 22 columns** the tables already had (same names,
same order, same types) alongside the columns B1 added, so a future edit cannot
quietly move or retype an existing column.

## Sources

- Close.com API overview — https://developer.close.com/api/overview
- Docs index for AI agents — https://developer.close.com/api/llms.txt
- List Leads (pagination, `_fields`) — https://developer.close.com/api/resources/leads/list
- What DARPA streams today (ground truth) — `research/close-stream/current-stream.md`
- What the API can give us (field inventory) — `research/close-stream/api-capabilities.md`
