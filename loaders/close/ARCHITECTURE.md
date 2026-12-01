# darpa-close-loader — Architecture

Hourly Cloud Run job that pulls **Close.com CRM** — leads and opportunities — and MERGEs them into two BigQuery tables, so DARPA holds the group/team/school/CTB sales pipeline beside GA4, Google Ads, Meta spend and clientco bookings.

## Data flow

```
Close.com REST API v1  (GET only)  ──→  Cloud Run job darpa-close-loader  ──→  BigQuery darpa
   /lead/        12,126 objects                                                daily_close_lead
   /opportunity/  2,769 objects                                                daily_close_opportunity
                                  join on lead_id → source + contact identity
```

Full pull every hour — no watermark. Close has no "changed since" filter that behaves consistently across `/lead/` (the `date_updated__gte` parameter is ignored there), so a complete pull + MERGE is the only honest incremental strategy, and it is cheap: ~150 paged GETs, ~110 s.

## Code layout

| file | what it owns |
|---|---|
| `main.py` | CLI + the run loop. Object-agnostic: for every table spec it pulls, dedupes, MERGEs and asserts. |
| `close_client.py` | the shared client — Secret Manager auth, the `_fields` projection, `_skip`/`_limit` paging, 429/5xx backoff, and `client_for(key)` which returns the only thing a module may touch: `get(path, params) -> dict`. Its verb is fixed to GET. |
| `close_fields.py` | custom-field resolution and value coercion (dates, timestamps, cents, booleans, nested JSON), the channel normalizer, contact and address derivation. Pure functions, no I/O. |
| `close_bq.py` | the MERGE helper — SQL generation, schema reconciliation (`ADD COLUMN IF NOT EXISTS`), chunked writes, the post-merge uniqueness assertion. |
| `objects/__init__.py` | the registry (`MODULES`, `ENABLED`, `specs()`, `validate()`) and the list of modules not yet wired. |
| `objects/table_spec.py` | `TableSpec` — one instance per BigQuery table. |
| `objects/run_context.py` | the per-run context: the lead index the opportunity join needs, bound once by `main.py`. |
| `objects/lead.py`, `objects/opportunity.py` | the two live objects: their `_fields` projection, schema, key, row builder and table spec. |
| `tests/` | the offline suite. |

A module is **declarations plus two pure functions**: either `TABLES` (each spec
carrying `name`, `schema`, `keys`, `build(payloads, ingested_at)`, `fetch(get)`,
`source`), or the equivalent module-level form (`NAME`/`ENDPOINT`/`TABLE`/`FIELDS`/
`SCHEMA`/`KEYS`/`DERIVED`/`build_rows`, optional `fetch`) which `specs_for()`
adapts
and optionally `log_summary(rows)`. Nothing in `main.py` needs to change when one
is added — it is one import plus one entry in `MODULES`. The loop duck-types the
spec, so a module that declares its own `TableSpec` class (as the B2–B5 modules
do) plugs in unchanged.

## Source

- **Base URL:** `https://api.close.com/api/v1/` — overridable with `CLOSE_BASE_URL`.
- **Endpoints called:** `GET /lead/`, `GET /opportunity/`. Nothing else. No create, update or delete exists anywhere in the code — the loader is read-only by construction, and the key it holds is only ever placed in an `Authorization` header.
- **Auth:** HTTP Basic, API key as username and an **empty password** — `Authorization: Basic base64("<key>:")`.
- **Pagination:** `_limit` (max 200) + `_skip`, loop while `has_more` is true. `_fields` trims each object to the columns the tables need (a requested `custom` still returns the flattened `custom.<field_id>` keys). A repeated object id, an empty page with `has_more=true`, or hitting `CLOSE_MAX_PAGES` (default 500) each abort the run rather than silently under-collecting.
- **Rate limits:** Close reports them in `ratelimit-*` headers. A `429` (or 5xx) is retried with `Retry-After` → `ratelimit-reset` → exponential backoff (5s, doubling, capped at 120s), up to `CLOSE_RETRIES` (default 5). When a page's `ratelimit-remaining` hits 0 the loader sleeps out the window before the next call instead of walking into a 429.
- **Verified live 2026-11-24:** 12,126 leads / 2,769 opportunities; 1,877 won / 660 lost / 232 active; every opportunity `value_period = one_time`.

## The join (why two pulls, not one)

The opportunity object carries the money and the deal state but **not** the attribution source and **not** the contact's email/phone — those live on the lead. So:

1. Pull all leads into a `lead_id → lead` map.
2. Pull all opportunities; for each, look up its lead and denormalize:
   - `lead_source` — the lead's custom field **"How did they hear about us/contact us?"** (`lcf_A91Dx7I1c6xlvBXnBiwVmgeTidAUWeC6Dx2d94Fjjnr`), verbatim. Multi-select answers are joined with `"; "`.
   - `lead_source_channel` — that choice normalized to a channel (below).
   - `contact_email` / `contact_phone` — the deal's `contact_id` resolved against the lead's `contacts[]`; when the deal has no contact (or points at a deleted one) it falls back to the lead's first contact with an email, then the first with a phone.
3. An opportunity whose lead was not returned keeps its money but gets NULL source/contact, and the count is logged (`orphaned`) — never guessed.

The lead index is placed in the per-run context (`objects/run_context.py`) right
after the lead pull, and `opportunity.build_rows` reads it from there. That keeps
every module's builder signature uniform — `build(payloads, ingested_at)` — while
`build_opportunity_rows(payloads, leads_by_id, ingested_at)` stays a pure,
directly testable function that takes the index explicitly. Nothing else in the
run is order-dependent.

Custom fields are read through `custom_value()`, which checks the flattened top-level `custom.<field_id>` key first, then the name-keyed `custom` object (with and without Close's trailing `*`), then a bare-id key. Close exposes a value under more than one of these shapes and has renamed fields before; reading only one shape produces silent NULLs.

## Destinations

**`darpa.daily_close_opportunity`** — one row per deal, key `opportunity_id`:

`opportunity_id, lead_id, lead_name, contact_id, contact_name, contact_email, contact_phone, value, value_currency, value_period, status_type, status_label, date_won, date_lost, confidence, expected_value, lead_source, lead_source_channel, trip_start_date, trip_end_date, date_updated,`
`pipeline_id, pipeline_name, user_id, user_name, date_created, status_id, status_display_name, value_formatted, annualized_value, annualized_expected_value, created_by, created_by_name, updated_by, updated_by_name, note, note_html, is_stalled, suggested_action, stall_status, attachments, organization_id, ingested_at`

**`darpa.daily_close_lead`** — one row per lead, key `lead_id`:

`lead_id, lead_name, status_label, address, lead_source, lead_source_channel, contacts_json, primary_email, primary_phone, trip_start_date, trip_end_date, budget, group_size, county, activity_category, date_updated,`
`date_created, status_id, created_by, created_by_name, updated_by, updated_by_name, description, url, html_url, organization_id, contact_ids, contacts_summary, primary_address_full, primary_address_summary, ingested_at`

(The second line of each is the block B1 added; the first 17 / 22 columns are
unchanged in name, order and type, and `ingested_at` is still the last column.)

Notes:

- `value` is **raw cents** (`636260` = `$6,362.60`). Nothing divides by 100 anywhere; `value_period` is stored alongside so `one_time` / `monthly` / `annual` are never summed together by mistake.
- `date_updated` is Close's own last-modified stamp, carried so "is this feed current?" is a one-line query (`MAX(date_updated)`). It is not a load timestamp — that is `ingested_at`.
- `group_size` is **STRING**: the source field ("Final Guest Count Given Prior to Trip") is free text — real values include `"32 total (28 students, 4 chaperones) | 10th graders"`. Casting to a number would destroy information and invent precision.
- `contact_phone` stores Close's `phone_formatted` (falling back to raw `phone`); `contacts_json` keeps the whole array, so nothing is lost if a different number is wanted later.
- Trip dates: taken from the opportunity's own custom fields when a rep filled them there, else from the lead's.
- Tables are created on first run with the declared schema; no partitioning/clustering, matching the sibling `daily_*` tables. An existing table is brought forward by adding only the declared columns it lacks (`ADD COLUMN IF NOT EXISTS`) — never a drop or a retype.
- `contact_ids` and `attachments` are JSON arrays and `suggested_action` / `stall_status` are JSON objects in Close, stored as JSON strings; `is_stalled` is a real BOOL, and a boolean `false` is written as `false` (never collapsed to NULL).

## Channel normalization

`lead_source_channel` is one of `google`, `search`, `facebook-social`, `direct`, `referral`, `repeat`, `outbound`, `web-form`, `other`, or `NULL`:

| channel | Close choices |
|---|---|
| `google` | Google |
| `search` | Search Engine |
| `facebook-social` | Facebook, Insta, Twitter, other Social Media |
| `direct` | Called clientco directly (phone), Emailed us directly, Online Chat |
| `referral` | Friend, Hotel Referral, DMC Referral, School/fellow teacher Referral, Visit clientco Referral |
| `repeat` | Repeat, Repeat from inbound, Repeat from outbound, Previous "Did Not Book" lead |
| `outbound` | Outbound |
| `web-form` | Request for Proposal form - CTB website, Request for Proposal form - clientco website |
| `other` | Other, CINP, Aquasports, Camping or Visiting CHI, Conference…, El Capitan Canyon, IPCO, Chamber of Commerce Meeting… |
| `NULL` | field left empty |

Exact choice → channel first, then prefix rules (`Repeat…`, `Request for Proposal form…`) for wording drift, then `other`. **An empty field is NULL, not `other`** — 9,131 of 12,126 leads have never been asked, and counting those as "some other channel" would be a fabrication. 63 of the 100 sampled leads carry a populated source.

## Idempotency

`MERGE` on the key: `WHEN MATCHED` refreshes every mutable column (value, status, dates, contact, source, `date_updated`), `WHEN NOT MATCHED` inserts. Re-running an hour, or re-running after a manual execute, converges to the same rows — zero duplicates on the key.

Guards, in order:

1. **In-process dedupe** on the MERGE key — identical duplicates collapse; a key present twice with *different* values raises `ConflictingDuplicateError` (never pick one silently).
2. **Chunked MERGE** — `MERGE_CHUNK_SIZE` (default 1000) rows per query, so a 12k-row lead payload stays under BigQuery's ~10 MB request cap.
3. **Streaming-buffer retry** — BigQuery refuses DML over streaming-inserted rows for ~90 min; transient `streaming buffer` rejections back off instead of failing the hour.
4. **Post-merge uniqueness assertion** — any duplicate key in either table fails the run.
5. **Empty-tenant guard** — zero leads AND zero opportunities is an error, not a successful empty load.

## Deployment

- **Cloud Run job:** `darpa-close-loader`, region `us-west1`, image `us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-close-loader@sha256:…` (pinned by digest), 1 vCPU / 1Gi, task timeout 900s, `maxRetries: 1`.
- **Runtime SA:** `redacted@example.com` — project-local, like the clientco/Meta loaders.
  - `roles/bigquery.jobUser` on `darpa-pipeline`
  - `WRITER` on dataset `darpa`
  - `roles/secretmanager.secretAccessor` **on the secret** `darpa-close-key` (same project; no cross-project binding needed)
  - `roles/run.invoker` on `darpa-pipeline` (so Scheduler can call `jobs:run`)
- **Cloud Scheduler:** `darpa-close-loader-schedule`, `0 * * * *`, `America/Los_Angeles`, HTTP POST → `https://run.googleapis.com/v2/projects/darpa-pipeline/locations/us-west1/jobs/darpa-close-loader:run`, OAuth as the job SA, attempt deadline 1200s.

## Known limits

- **No campaign granularity.** Close stores where a lead came from as one coarse dropdown. Channel-level attribution works today; campaign/ad-level attribution needs the office to log a campaign or a click-id on the lead. The raw choice is kept verbatim so nothing is lost when that changes.
- **Empty source is common** (75% of leads) — channel attribution covers the deals where the office asked, not the whole book.
- **`Booked in clientco` double-count.** Deals with `status_label = 'Booked in clientco'` also exist in `daily_clientco`; exclude them (and `status_type != 'won'`) when summing Close revenue.
- A lead/opportunity deleted in Close keeps its last-seen row — the MERGE never deletes.
