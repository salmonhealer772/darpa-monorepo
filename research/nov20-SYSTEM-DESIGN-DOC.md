# DARPA — System Design Document: What We Have NOW
**Date:** 2026-11-20

**System:** DARPA — ad-spend data pipeline for clientco (clientco)
**Document type:** AS-IS system design (current state only — this document does not propose or design changes)
**Snapshot date:** 2026-11-20 (all figures measured live on this date unless stated otherwise)
**Prepared for:** Will (marketing manager), Suzanne (runs the ad process by hand), Brian
**Prepared by:** DARPA engineering

**How to read this:** Sections 1–3 and 5 are written in plain English and are safe to read without any
technical background. Sections 4, 6 and 7 carry the technical detail (table names, row counts, schemas,
defects). Section 8 is a glossary of every term used in this document.

**Attribution:** every number in this document is sourced. The tag `(P01 §2)` means "info-dump
`01-gcp-infra.md`, section 2". The six dumps are: `P01` GCP infrastructure, `P02` Google Ads, `P03` Meta,
`P04` GA4, `P05` BigQuery, `P08` GTM. Facts marked `(prior art)` come from the earlier read-only audits in
`/root/darpa-research/` (2026-11-16/17) and are used only where the 2026-11-20 dumps did not re-measure them.
Facts marked `(measured by SDD author)` were re-verified live while writing this document.

> **Scope boundary.** DARPA today is a **read-only data pipeline**. It reads three advertising/analytics
> systems and loads them into a warehouse. It does **not** change any ad setting, budget, bid, tag or pixel.
> The output side of the architecture — the self-adjusting budget model that writes settings back — is
> **NOT BUILT**. Section 2 shows it as an empty box, and nothing in this document designs it.

---

## 1. Executive summary

DARPA is the data layer that clientco has never had for its advertising. The company runs four brands —
**clientco**, **clientco** (clientco),
**clientco**, and **clientco** — and today the office buys ads in two
separate places by hand: one Google Ads account (`REDACTED`) and one Meta ad account
(`act_REDACTED`), configured in a GUI roughly once a quarter. The website-side measurement (four GA4
properties, four Google Tag Manager containers, one Meta pixel) was set up years ago, largely by a previous
agency, and nobody has a single view across the four brands.

As of this snapshot the pipeline is **live and running hourly**. Three Cloud Run jobs on GCP project
`darpa-pipeline` (created 2026-11-16, region `us-west1`) pull Google Ads spend, Meta spend, and GA4 web
outcomes into BigQuery, on a Cloud Scheduler tick every hour at `0 * * * *`. All three jobs are succeeding
hourly; the last three executions before capture all returned `EXECUTION_SUCCEEDED` (P01 §1.4). The warehouse
holds **three years of daily history** — 26,997 GA4 rows, 8,154 Google Ads rows, 462 Meta rows — plus a native
GA4 event-level export that started 2026-11-17 and runs forward from there (P05 §1, §2). A single unified view,
`darpa.vw_daily_performance`, joins the three sources at **date × brand** grain and is the one place in the
company where Google Ads, Meta and GA4 sit side by side.

What the pipeline does **not** yet do is decide anything. There is no model, no recommendation, no write-back
to Google Ads or Meta. The output half of the architecture is unbuilt by design; this document records the
input half as it actually stands.

The honest current state is therefore: **the data plumbing works, the measurement underneath it is
structurally flawed, and the office's decisions are still made by hand in a GUI.** Three findings dominate,
and they are worth stating before any of the detail:

1. **The pipeline sees three years of history but the joins are shallow.** Google Ads and GA4 can both be
   resolved to a brand; **Meta cannot be resolved to a brand at all**. 100% of Meta spend — $24,266.63 — sits
   in an `UNALLOCATED` bucket (`brand_id = 0`), because Meta is read at the ad-account level and GA4 carries no
   Facebook click identifier. `date` is the only key all three sources share (P05 §3).
2. **Several conversion numbers the office is shown are not revenue.** Wine Tours counts page views as
   conversions (4,177 of 4,502 in the last 365 days, 92.8%); the account reports 871.9 "all conversions" in 30
   days against 192.9 "conversions", the gap being store-listing clicks and page views valued at $1 each; and
   Google Ads carries a $500 conversion action that fired 130 times in 2026 against $1,627 of Coastal Team
   Building spend (P02 §6.2–6.4, P04, measured by SDD author).
3. **No brand sends a consent signal.** There is no Google Consent Mode v2 anywhere in the estate, on any of
   the four sites, even though a Consent-Mode-capable template is imported and unused in all four containers
   (P08 §8.1). Anything DARPA models on top of unconsented traffic inherits that gap.

None of these is a failure of the pipeline. They are the state of the system the pipeline was built to read,
and they are documented here so that the next stage starts from facts rather than from the dashboard.

---

## 2. Current architecture

The system has two halves that were built by different people at different times, and one half that does not
exist yet. It is worth seeing all three in one picture.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ HALF A — THE OFFICE'S EXISTING SETUP        (live for years; not built by DARPA)      │
├──────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                      │
│  FOUR WEBSITE BRANDS                        GOOGLE ADS ACCOUNT                       │
│  ───────────────────                        ──────────────────                       │
│  clientco.com ────┐                    REDACTED                               │
│  islandkayaking.com ───┤                    "clientco"         │
│  winetours-sb.com ─────┼──► 4 GTM ───┐      USD · America/Los_Angeles · auto-tagging  │
│  clientco ──┘   containers│      53 campaigns: 9 ENABLED / 35 PAUSED /     │
│                            (54 tags) │      9 REMOVED · $153/day budget ·            │
│                                      │      $2,486.48 spent last 30 days              │
│                                      │      conversion tag AW-1071254412              │
│                                      │                                                │
│                                      ├──► 4 GA4 PROPERTIES (4 separate accounts)      │
│                                      │      REDACTED  Adventure Co                   │
│                                      │      REDACTED  clientco                │
│                                      │      REDACTED  Wine Tours                     │
│                                      │      REDACTED  clientco          │
│                                      │      one web stream each, 14-mo retention      │
│                                      │                                                │
│                                      └──► META PIXEL REDACTED                 │
│                                           META AD ACCOUNT act_REDACTED        │
│                                           35 campaigns · 0 delivering (all paused)    │
│                                           $22,693.55 over 3 years · summer only       │
└──────────────────────────────────────────────────────────────────────────────────────┘
              │ GA4 Data API          │ Google Ads API          │ Meta Marketing API
              │ (read)                │ (read)                  │ (read)
              ▼                       ▼                         ▼
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ HALF B — THE DARPA DATA LAYER       (built 2026-11-16 → 11-20; live, hourly)          │
├──────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                      │
│  CLOUD SCHEDULER  (us-west1, 3 tickers, all "0 * * * *")                             │
│    darpa-ga4-loader-schedule   darpa-google-ads-loader-schedule   darpa-meta-…       │
│              │                          │                            │               │
│              ▼                          ▼                            ▼               │
│  CLOUD RUN JOBS  (us-west1 · 1 task · 1 vCPU / 512 MiB · no services, batch only)    │
│    darpa-ga4-loader          darpa-google-ads-loader       darpa-meta-loader         │
│    600 s · SA ga4-loader     600 s · SA darpa-loader       900 s · SA meta-loader     │
│              │                          │                            │               │
│              └─────────► SECRET MANAGER ◄───────────────────────────┘                │
│                   darpa-google-ads-key · darpa-meta-token  (names only; values       │
│                   never leave Secret Manager, never printed)                          │
│              │                          │                            │               │
│              ▼                          ▼                            ▼               │
│  ╔═════════════════════ BIGQUERY · project darpa-pipeline (REDACTED) ══════════╗ │
│  ║  dataset `darpa`  — the modelled layer                                           ║ │
│  ║    daily_ga4        26,997 rows   brand × date × channel                         ║ │
│  ║    daily_google_ads  8,154 rows   campaign × date                                ║ │
│  ║    daily_meta          462 rows   account × date                (brand_id = 0)   ║ │
│  ║    dim_brand · dim_campaign · dim_ga4_property · dim_google_ads_campaign         ║ │
│  ║    vw_daily_performance   VIEW    date × brand_id  ← the join surface            ║ │
│  ║                                                                                  ║ │
│  ║  datasets analytics_<property_id> — GA4's OWN native export (4)                   ║ │
│  ║    events_YYYYMMDD + events_intraday_YYYYMMDD   from 2026-11-17, forward-only     ║ │
│  ║                                                                                  ║ │
│  ║  dataset `darpa_ops` — observability                                             ║ │
│  ║    dq_results (hourly data-quality checks) · v_current_status                    ║ │
│  ╚══════════════════════════════════════════════════════════════════════════════════╝ │
└──────────────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ HALF C — OUTPUT / AUTO-CONFIGURATION                    ███████  NOT BUILT  ███████  │
├──────────────────────────────────────────────────────────────────────────────────────┤
│  Budget-allocation model (self-adjusting) ──► Google Ads mutate ──► Meta mutate      │
│  ──► GUI / approval / audit trail.                                                   │
│                                                                                      │
│  Nothing in this box exists. No model, no writer, no scheduler, no GUI, no write     │
│  credential is configured. Both platforms are today READ-ONLY to DARPA.               │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 What travels on each arrow

| Arrow | Direction | What moves | Credential / mechanism |
|---|---|---|---|
| GA4 Data API | office → DARPA | daily aggregate: sessions, active users, revenue, key events, by property and channel | Google service account, `analytics.readonly` |
| Google Ads API v26 | office → DARPA | daily spend, impressions, clicks, by campaign (`searchStream`, SELECT only) | service-account JWT, `auth/adwords` |
| Meta Marketing API v26.0 | office → DARPA | daily spend, impressions, clicks at ad-account level | never-expiring system-user token in Secret Manager |
| GA4 → BigQuery | office → DARPA | event-level records (`events_*` tables), GA4's own export, no loader involved | GA4 BigQuery link, created 2026-11-18 |
| Scheduler → Cloud Run | control | an empty POST to the job's `:run` endpoint | OAuth2 SA token + `run.invoker` |
| Cloud Run → Secret Manager | control | the secret *name* only; the value is fetched at runtime | per-secret `secretAccessor` |
| Half B → Half C | — | **nothing** | no credential exists |

### 2.2 Four facts about the shape of this system

1. **It is a batch design, deliberately.** There are zero Cloud Run *services* in the project — only three
   jobs. Nothing listens on a port; nothing is publicly reachable; the whole system wakes up once an hour,
   writes, and exits (P01 §0).
2. **The two halves are joined by a spreadsheet-shaped accident.** The office's four brands live inside one
   Google Ads account but four separate GA4 accounts, and Meta has no brand concept at all. The only reason
   the pipeline can produce a per-brand view is that `dim_campaign` and `dim_ga4_property` were hand-curated
   with a written rationale per row (P05 §1.6). The mapping is the architecture.
3. **Two independent paths reach BigQuery.** Our loaders write the modelled `darpa.*` tables from the
   platforms' reporting APIs. GA4 separately writes raw events into `analytics_<property_id>` via its own
   native export. They do not share storage, they have very different histories (3 years vs 3 days), and only
   `darpa._raw_export_ledger` knows both exist (P05 §4).
4. **The timestamps are only as good as each platform's own reporting day.** Every fact table stores a `DATE`
   that is the business day in *that platform's* reporting timezone (Google Ads account timezone, Meta ad-account
   timezone, GA4 property timezone). No timezone column exists and nothing reconciles them (P05 §3.5).

---

## 3. Component inventory

Everything below exists right now. Nothing in this section is planned. Names are exact; secret **values** are
deliberately absent.

### 3.1 Cloud Run jobs — 3

| Job | Image | Runtime SA | CPU / memory | Timeout | Retries | Region |
|---|---|---|---|---|---|---|
| `darpa-ga4-loader` | `us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-ga4-loader:latest` | `redacted@example.com` | 1000m / 512Mi | 600 s | 1 | us-west1 |
| `darpa-google-ads-loader` | `…/darpa-google-ads-loader@sha256:a02644186c01…06ad76` | `redacted@example.com` | 1000m / 512Mi | 600 s | 1 | us-west1 |
| `darpa-meta-loader` | `…/darpa-meta-loader@sha256:b16bae16989b…55648` | `redacted@example.com` | 1000m / 512Mi | 900 s | 1 | us-west1 |

All three: `taskCount = 1`, parallelism unset (1), no `command`/`args` override (the image entrypoint drives
execution), no Cloud Run services anywhere in the project (P01 §1).

**Configuration environment variables** (all non-sensitive; no credential is ever inlined):

| Job | Variables |
|---|---|
| `darpa-ga4-loader` | `SECRET_NAME=darpa-google-ads-key`, `BQ_PROJECT=darpa-pipeline`, `BQ_DATASET=darpa`, `LOOKBACK_DAYS=3`, `REPORT_TIMEZONE=America/Los_Angeles` |
| `darpa-google-ads-loader` | `SECRET_NAME=darpa-google-ads-key`, `CUSTOMER_ID=REDACTED`, `BQ_PROJECT=darpa-pipeline`, `BQ_DATASET=darpa` |
| `darpa-meta-loader` | `SECRET_NAME=darpa-meta-token`, `AD_ACCOUNT_ID=act_REDACTED`, `BQ_PROJECT`, `BQ_DATASET`, `LOOKBACK_DAYS=3`, `REPORT_TIMEZONE=America/Los_Angeles`, `GRAPH_VERSION=v26.0`, `MERGE_RETRIES=4`, `MERGE_RETRY_DELAY_SECONDS=60` |

Two observations worth recording: the GA4 loader is configured to read the **Google Ads key** secret (the
same SA key JSON serves the GA4 Data API), and the GA4 job alone runs a **mutable `:latest` tag** while the
other two are pinned by digest (P01 §1.1, §8).

### 3.2 Cloud Scheduler jobs — 3

| Name | Cron | Timezone | Target | OAuth SA | Deadline |
|---|---|---|---|---|---|
| `darpa-google-ads-loader-schedule` | `0 * * * *` | **UTC** | `…/jobs/darpa-google-ads-loader:run` | `darpa-loader@` | 180 s |
| `darpa-ga4-loader-schedule` | `0 * * * *` | **America/Los_Angeles** | `…/jobs/darpa-ga4-loader:run` | `darpa-ga4-loader@` | 180 s |
| `darpa-meta-loader-schedule` | `0 * * * *` | **America/Los_Angeles** | `…/jobs/darpa-meta-loader:run` | `darpa-meta-loader@` | 1200 s |

All three are HTTP `POST`, empty body, `run.invoker` auth, retry `5 s → 3600 s`, unlimited retries. All
`ENABLED`; last attempt 2026-11-20T21:00Z with no error (P01 §2).

### 3.3 Secret Manager — 2

| Secret | Versions | Replication | Readable by |
|---|---|---|---|
| `darpa-google-ads-key` | 1 (`ENABLED`, created 2026-11-18) | automatic (Google-managed) | `darpa-google-ads-loader@`, `darpa-ga4-loader@` |
| `darpa-meta-token` | 1 (`ENABLED`, created 2026-11-18) | automatic (Google-managed) | `darpa-meta-loader@` |

Neither is rotated, neither has a rotation schedule, neither has labels or CMEK (P01 §3, §4.6). The
secret-access grants sit **on the secret resource**, not in project IAM — the correct least-privilege pattern.

### 3.4 Service accounts — 4 (3 purpose-built + 1 default)

| SA | Purpose | Project roles |
|---|---|---|
| `darpa-loader@` | runs `darpa-google-ads-loader` + its scheduler tick | `bigquery.dataEditor`, `bigquery.jobUser`, `run.invoker` |
| `darpa-ga4-loader@` | runs `darpa-ga4-loader` + its scheduler tick | `bigquery.dataEditor`, `bigquery.jobUser`, `run.invoker` |
| `darpa-meta-loader@` | runs `darpa-meta-loader` + its scheduler tick | `bigquery.jobUser`, `run.invoker` (+ dataset-level write ACL, see below) |
| `REDACTED-compute@developer` | Compute default — **unused by the pipeline** | `roles/editor` |

Also load-bearing but **not** a project member: `redacted@example.com`,
a cross-project automation identity holding 9 roles (artifact registry admin, BQ data owner, scheduler admin,
run admin, secret manager admin, IAM admin, service usage admin, SA user). It builds and administers the
pipeline; it is not in the runtime path (P01 §4.2, §5).

The `darpa-meta-loader` SA lacks project-level `bigquery.dataEditor` (the other two have it) but writes
through a dataset-level grant on `darpa` — functional, but asymmetric, and worth knowing before anyone
audits "can the Meta loader write?" (P01 §4.3).

### 3.5 Enabled APIs — 40 (the 8 that matter)

`run.googleapis.com` (the jobs), `cloudscheduler.googleapis.com` (the tickers),
`bigquery.googleapis.com` (the warehouse), `bigquerystorage.googleapis.com` (fast reads),
`secretmanager.googleapis.com` (the two secrets), `artifactregistry.googleapis.com` (the images),
`cloudbuild.googleapis.com` (image builds), `iamcredentials.googleapis.com` (scheduler → run OAuth).
The remaining 32 are default/transitive and are not exercised by the pipeline (P01 §6).

Note that **`googleads.googleapis.com` and `tagmanager.googleapis.com` are not enabled on
`darpa-pipeline`** — and do not need to be. The Ads API access level attaches to the *Cloud project of the
credential*, which is `REDACTED`, not `darpa-pipeline` (P01 §6, P02 §1).

### 3.6 BigQuery — 6 datasets

| Dataset | Purpose | Objects |
|---|---|---|
| `darpa` | modelled layer the loaders write | 9 base tables + 1 view + 3 dated ad-hoc backups |
| `darpa_ops` | pipeline observability | `dq_results` (238 rows, partitioned by day, clustered on `check_name`), `v_current_status` |
| `analytics_REDACTED` | GA4 native export — Adventure Co | 3 daily + 2 intraday event tables |
| `analytics_REDACTED` | GA4 native export — clientco | 3 daily + 1 intraday |
| `analytics_REDACTED` | GA4 native export — Wine Tours | 3 daily + 1 intraday |
| `analytics_REDACTED` | GA4 native export — clientco | 3 daily + 1 intraday |

All in location `US`. Full table inventory, schemas, row counts and bytes are in §4 (source P05 §0–§2).

### 3.7 External systems and exact identifiers

| System | Identifier | Notes |
|---|---|---|
| Google Ads account | `REDACTED` — "clientco" | USD, `America/Los_Angeles`, auto-tagging on, conversion tag `AW-1071254412`, 87.4% optimisation score (P02 §1) |
| Meta ad account | `act_REDACTED` — "clientco" | USD, `America/Los_Angeles`, created 2021-04-13 (P03 §3) |
| Meta business portfolio | `897625827089532` — "clientco." | verified; the only working account-discovery path (P03 §2) |
| Meta app | `REDACTED` — "clientco" | issues the system-user token (P03 §2) |
| Meta pixel | `REDACTED` — "clientco Pixel (NEW)" | the one live pixel, installed on all four sites (P03 §6, P08 §7) |
| GA4 properties | `REDACTED`, `REDACTED`, `REDACTED`, `REDACTED` | one per brand, in **four separate GA4 accounts** (P04 §2) |
| GA4 streams | `G-E63WX2LWL6`, `G-1MQ79JFDKC`, `G-MTG2TFEFHY`, `G-3RQS7LGZ1H` | one web stream per property (P04 §3) |
| GTM accounts / containers | `6000561349` / `GTM-T6SX446`; `6000810626` / `GTM-NCS24CC`; `6071888000` / `GTM-T9L9TK3`; `6245510968` / `GTM-K7ZRXKMN` | 4 accounts, 4 containers, 54 tags, 47 triggers, 10 variables (P08 §2–§3) |

### 3.8 Where the data actually lands, by date

| Layer | Coverage | Grain |
|---|---|---|
| `darpa.daily_ga4` | 2023-11-18 → 2026-11-20 | brand × date × channel |
| `darpa.daily_google_ads` | 2023-11-18 → 2026-11-20 | campaign × date |
| `darpa.daily_meta` | 2023-10-19 → **2026-09-30** | account × date |
| `analytics_*.events_*` | 2026-11-17 → today | event |

`daily_meta` stopping on 2026-09-30 is **not a loader failure**: Meta spend is zero from October onward, and
the API returns no rows for zero-spend days (P03 §7.2, §8.5; P05 §3.5). The data-quality checks record this
as `INFO`, not `FAIL` — `freshness.meta` and `completeness.meta` are the only non-`PASS` rows in
`darpa_ops.dq_results` at 2026-11-20 21:00 (measured by SDD author).

---

## 4. Data model

A small star schema at **`(date, brand_id)`** grain, built from three APIs by three hourly loaders, plus a
parallel raw event layer that GA4 writes itself.

### 4.1 Table inventory — dataset `darpa`

| Table | Type | Rows | Bytes | Logical key |
|---|---|---:|---:|---|
| `daily_ga4` | TABLE | 26,997 | 2,120,759 | `(date, property_id, channel)` |
| `daily_google_ads` | TABLE | 8,154 | 624,711 | `(date, campaign_id)` |
| `daily_meta` | TABLE | 462 | 24,486 | `(date, account_id)` |
| `meta_history_raw` | TABLE | 462 | 28,182 | `(date, account_id)` |
| `_raw_export_ledger` | TABLE | 4 | 2,484 | `(property_id)` — partitioned by day on `recorded_at`, clustered on `property_id` |
| `dim_brand` | TABLE | 5 | 893 | `(brand_id)` |
| `dim_campaign` | TABLE | 10 | 1,992 | `(campaign_id)` |
| `dim_ga4_property` | TABLE | 4 | 652 | `(property_id)` |
| `dim_google_ads_campaign` | TABLE | 53 | 4,345 | `(campaign_id)` |
| `vw_daily_performance` | **VIEW** | 5,645 (computed) | — | `(date, brand_id)` |
| `daily_google_ads_snapshot_20261120T0059Z` | TABLE (ad-hoc backup) | 8,415 | — | `(date, campaign_id)` |
| `daily_meta_snapshot_20261120T0100Z` | TABLE (ad-hoc backup) | 404 | — | `(date, account_id)` |
| `daily_meta_dedup_20261120T0100Z` | TABLE (ad-hoc backup) | 401 | — | `(date, account_id)` |

The three dated tables are one-off copies taken during the 2026-11-20 dedup work. They are not part of the
model and nothing reads them; they are listed so nobody mistakes them for pipeline output (P05 §1).

### 4.2 Fact table schemas

**`daily_ga4`** — web outcomes, one row per property-channel-day.
`date DATE · property_id STRING · brand STRING · channel STRING · sessions INT64 · active_users INT64 · revenue FLOAT64 · key_events INT64`

Live contents: Adventure Co 9,539 rows / 570,648 sessions / $3,843,874.76 · clientco 7,613 / 473,084 /
$4,210,065.20 · Wine Tours 6,718 / 107,757 / $379,734.76 · clientco 3,127 / 13,895 / **$0.00**.
Total 26,997 rows, 1,165,384 sessions, $8,433,674.72 (P05 §1.3). `key_events` is the GA4 key-event count; it
carries the page-view noise described in §6.

Two usage rules that are easy to get wrong: **`active_users` is not additive across channels** (the view uses
`MAX`, never `SUM`), and **`COUNT(*)` is not a day count** because of the channel grain (P05 §1.3, P04 §6).

**`daily_google_ads`** — spend, one row per campaign-day.
`date DATE · campaign STRING · status STRING · spend FLOAT64 · impressions INT64 · clicks INT64 · campaign_id STRING`

8,154 rows, 10 distinct campaigns, 2023-11-18 → 2026-11-20, $89,239.91 all-time spend. The loader stores only
campaigns that actually spent, which is why 10 campaigns appear here against 53 in the account (P02 §10).

**`daily_meta`** — spend, one row per account-day.
`date DATE · spend FLOAT64 · impressions INT64 · clicks INT64 · account_id STRING`

462 rows, 1 account, 2023-10-19 → 2026-09-30, $24,266.63. This reconciles to the Meta API lifetime figure to
the cent once the single pre-window day (2023-10-19, $78.17) is removed: $24,266.63 − $78.17 = $24,188.46,
which is exactly Meta's reported lifetime spend (P03 §9). Zero-spend days have **no row** — a consumer must
`COALESCE(…, 0)` or dashboards will show "missing" for October–May instead of "$0 spent".

**`meta_history_raw`** — the same figures in an append-capture shape, with `captured_at TIMESTAMP`, used as a
landing/audit copy of Meta before it is folded into `daily_meta`.

### 4.3 Dimension tables — where brand comes from

**`dim_brand`** (5 rows) is the spine. `brand_id` 1–4 are the four brands; **`brand_id = 0` is not a brand** —
it is the bucket for spend that cannot be attributed:

| brand_id | brand_name | parent | business_model |
|---|---|---|---|
| 0 | **UNALLOCATED** | — | UNALLOCATED |
| 1 | Adventure Co | — | ECOMMERCE |
| 2 | clientco | 1 | ECOMMERCE |
| 3 | Wine Tours | 1 | ECOMMERCE |
| 4 | clientco | 1 | LEAD_GEN |

`brand_id = 0` currently holds **all Meta spend ($24,266.63) plus one Google Ads campaign ($12,123.88)**.
Filtering to `is_allocated = true` silently hides ~$36k of real spend; it must never be filtered out of a
total (P05 §1.6).

**`dim_ga4_property`** (4 rows) maps `property_id STRING → brand_id INTEGER`, all four `confidence = HIGH`.
**`dim_campaign`** (10 rows) maps `campaign_id STRING → brand_id`, with `confidence` and a written
`mapping_basis` per row. Two rows are deliberately imperfect:

- `9222446295` "clientco Winery Tour" — mapped Wine Tours at **LOW** confidence (~$8,496 of spend): the
  name says Wine Tours, the performance data leans Adventure Co.
- `1001110748` "clientco Tour Center" — mapped to **brand 0** at MEDIUM confidence (~$12,123.88 of real
  spend): nobody can identify which brand it belongs to, so it is exposed rather than guessed.

**`dim_google_ads_campaign`** (53 rows) is a *different object*: a full inventory of every campaign in the Ads
account including paused and removed, with no brand column. 53 rows there vs 10 rows in `dim_campaign` is
account history vs allocation map (P05 §1.6).

### 4.4 `vw_daily_performance` — the only place the three sources meet

A view, 19 columns, 5,645 rows, keyed `(date, brand_id)`. It builds a **calendar × brand spine**
(`GENERATE_DATE_ARRAY` × every row of `dim_brand`) and left-joins each source onto it, so a day with no data
appears as an explicit zero with a `*_reported = FALSE` flag instead of vanishing. Columns: `date`,
`brand_id`, `brand_name`, `parent_brand_id`, `business_model`, `ga4_sessions`, `ga4_active_users`,
`ga4_revenue`, `ga4_key_events`, `ga4_reported`, `google_ads_spend`, `google_ads_impressions`,
`google_ads_clicks`, `google_ads_reported`, `meta_spend`, `meta_impressions`, `meta_clicks`, `meta_reported`,
`paid_spend_total`.

Three properties carry into everything downstream:

1. **Duplicates are tolerated by design** — each source is `SELECT DISTINCT`-ed on its full row before
   aggregation, because the source tables have carried duplicates historically.
2. **Meta is pinned to `brand_id = 0` by construction.** The view does not fabricate a brand split it cannot
   support.
3. **It cannot answer "what did Meta return for Wine Tours"** — that data does not exist anywhere.

### 4.5 Join keys — the central structural finding

| # | Join | Key(s) | Status |
|---|---|---|---|
| J1 | `daily_google_ads` → `dim_campaign` → `dim_brand` | `campaign_id` | **works** — 8,154/8,154 rows, 10/10 campaigns |
| J2 | `daily_ga4` → `dim_ga4_property` → `dim_brand` | `property_id` | **works** — 26,997/26,997 rows, 4/4 properties |
| J3 | `daily_google_ads` ↔ `daily_ga4` | `date` + `brand_id` | **works at brand-day only** |
| J4 | `daily_meta` ↔ `daily_google_ads` | `date` | **date only** — no account, campaign or brand link (434 shared dates) |
| J5 | `daily_meta` ↔ `daily_ga4` | `date` | **date only** — brand unreachable |
| J6 | all three | `date` | **works at company-total day** (434 dates present in all three) |
| J7 | raw GA4 → `daily_google_ads` | `session_traffic_source_last_click.google_ads_campaign.campaign_id` | **possible, not built** — 662 events on 2026-11-17, ids match exactly |
| J8 | raw GA4 → `daily_meta` | — | **missing** — no `fbclid` field, no Meta struct in the export |
| J9 | `_raw_export_ledger` → `dim_ga4_property` | `property_id` | **works** |

So: **`brand_id` is the integration point, and it is reachable from two of the three fact tables.** `date` is
the only universal key. J7 is the interesting one for later — GA4's raw export already records which Google Ads
campaign drove a session (`customer_id`, `campaign_id`, `ad_group_id`), and the modelled layer throws that away
by collapsing to GA4's `channel` grouping. The bridge exists in raw data and nothing consumes it.

### 4.6 Coverage asymmetries a consumer must handle

| Asymmetry | Consequence |
|---|---|
| `daily_google_ads` / `daily_ga4` run to 2026-11-20; `daily_meta` stops 2026-09-30 | 51 dates where Meta is legitimately zero |
| 1,099 Ads/GA4 days vs 462 Meta days | an inner join on `date` silently drops 665 days of Google Ads spend |
| raw export has 3 days; aggregate has 3 years | they are not interchangeable and raw can never backfill |
| brand attribution is 2-of-3 | any brand-level ROAS must exclude Meta or label it unallocated |
| no timezone column | a "date" is not guaranteed to be the same 24-hour window across sources |
| `event_date` is STRING `YYYYMMDD` in raw | cross-layer date joins need an explicit cast |

### 4.7 The raw layer — GA4's own export

Four datasets, one per property, written by GA4's native BigQuery link (created 2026-11-18T09:49Z, daily +
streaming export on). Tables follow GA4's convention: `events_YYYYMMDD` (finalised, immutable) and
`events_intraday_YYYYMMDD` (live, deleted after consolidation). 13,904 rows total, all 2026-11-17 → 2026-11-20;
first-day counts 2,354 / 1,678 / 229 / 27 (P05 §2.2, P04 §7).

31 top-level fields per row, most nested: `event_date`, `event_timestamp`, `event_name`, `event_params`,
`user_id`, `user_pseudo_id`, `device`, `geo`, `traffic_source`, `ecommerce`, `items`, `collected_traffic_source`
(which carries `gclid`, `dclid`, `srsltid` — **and no `fbclid`**), and
`session_traffic_source_last_click` (which carries the Google Ads campaign/ad-group ids). This is the only
event-level history that will ever exist: the export is forward-only and GA4 cannot backfill it.
---

## 5. The office's current ad-spend process

This is the section that describes what the office actually does today, and what the two ad platforms and the
tracking layer actually contain. It is the largest section in the document because it is the part Will, Suzanne
and Brian can read and recognise.

### 5.1 How the process runs today

The ad process is **manual, GUI-driven, and event-triggered rather than scheduled**. The office describes it as
"about once a quarter", and the Google Ads change log confirms that shape exactly: in the 30 days to 2026-11-20
there were **67 change events in the account, and all 67 were the same action** — `redacted@example.com`
created 67 text assets in the web UI, in a single ~2-minute burst between 16:47:02 and 16:47:56 UTC on
2026-11-18 (P02 §9).

Two facts follow directly from that log, and both matter:

- **No machine touches this account.** Zero events carry `client_type = GOOGLE_ADS_API`. Every write is a human
  in a browser. DARPA has never written to it.
- **The account's own history is short.** `change_event` retention is 30 days — a 365-day query is rejected as
  too old. If a record of "who changed what, when" is ever wanted beyond a month, the pipeline has to capture
  it itself; Google will not keep it.

The work itself splits along platform lines, and the two platforms are used very differently:

| | Google Ads | Meta |
|---|---|---|
| Account | `REDACTED` (one account, all 4 brands) | `act_REDACTED` (one account, all 4 brands) |
| Campaigns that exist | 53 | 35 |
| Campaigns delivering today | **9 enabled, 8 spending** | **0 — all paused** |
| Spend, last 30 days | $2,486.48 | **$0.00** |
| Spend, 3 years | $88,893.53 (prior art) / $89,239.91 warehouse all-time | $22,693.55 |
| Season | Year-round, steady ~$83/day | **Summer only**; zero from October to April |
| Optimisation | Mostly automated bidding (Max Conversions / Max Conv. Value / tCPA / tROAS) | **Traffic** — landing-page views, not purchases |

Google is the always-on channel and carries roughly **3.9× Meta's three-year spend**. Meta is a seasonal
top-up that runs May–September and is entirely switched off the rest of the year.

### 5.2 Google Ads — the live operation

**Account identity.** Customer `REDACTED`, "clientco", USD, timezone
`America/Los_Angeles`, not a test account, no manager (MCC) account above it, auto-tagging on, conversion
tracking id `AW-1071254412`, optimisation score 87.4% (P02 §1). All four brands are **campaigns inside this one
account**, not separate accounts.

**Scale of the account.** 53 campaigns exist: **9 ENABLED, 35 PAUSED, 9 REMOVED** (a removed campaign is
terminal). 105 ad groups, **8,286 keywords** of which 1,991 sit in live campaigns and only **50 ever spent a
dollar**. 52 conversion actions, 28 of them enabled.

**Money, last 30 days (2026-10-22 → 2026-11-20).** $2,486.48 on 2,682 clicks and 76,170 impressions — CTR
3.52%, average CPC $0.93, **$82.88/day**. Calendar 2026 to date: **$29,799.61** (P02 §2.1, §2.5).

**The nine live campaigns** (this is the whole live ad operation):

| Campaign | Brand | Channel | Bidding | Daily budget | 30d spend | Budget used |
|---|---|---|---|---:|---:|---:|
| Activities and Tours | Adventure Co | SEARCH | Max Conv. Value (shared portfolio, no target) | $25.00 | $720.45 | 96% |
| Wine Tours | Wine Tours | SEARCH | Max Conversions, tCPA $110 | $15.00 | $442.47 | 98% |
| clientco Tour Center | Adventure Co | SMART | Target Spend | $11.00 | $346.83 | 105% |
| clientco Winery Tour | Wine Tours | SMART | Target Spend | $10.00 | $295.24 | 98% |
| Website traffic-Search-clientco | clientco | SEARCH | Max Conversions, tCPA $10 | $15.00 | $227.65 | 51% |
| clientco_Website traffic-Performance | Adventure Co | PERFORMANCE_MAX | Max Conv. Value, tROAS 114.9% | $17.00 | $182.88 | 36% |
| clientco.com | clientco | SEARCH | Max Conversions | $5.00 | $150.25 | 100% |
| Outdoor Ed | Adventure Co | SEARCH | **Manual CPC** | $5.00 | $120.71 | 80% |
| clientco Adventur… | Adventure Co | VIDEO | Manual CPV | $50.00 | **$0.00** | 0% |

Three things about that table are the story of the account:

1. **It runs at roughly half its budget.** The nine campaigns carry **$153.00/day** of budget between them;
   actual burn is $82.88/day — **54%**. A $50/day Video campaign has not served a single impression in 30 days,
   or in all of 2026.
2. **Effort is lopsided across the brands.** Last 30 days: Adventure Co $1,370.87 (55.1%), Wine Tours $737.71
   (29.7%), clientco $227.65 (9.2%), clientco $150.25 (6.0%). clientco — the biggest
   online revenue brand in GA4 at $4.2M — has **one** live campaign.
3. **Two campaigns from 2007 and 2010 are still running manual-CPC search.** Activities and Tours (2007) and
   Outdoor Ed (2010). The newest structure (Performance Max, the clientco search campaign) dates from 2024.

**Channel mix.** SEARCH carries 66.8% of spend, SMART 25.8%, PERFORMANCE_MAX 7.4%, VIDEO 0%.

**Targeting.** Positive geo lives on each campaign: 19 distinct places in total (Los Angeles + LA County + LAX
airport, clientco city/county, Santa Monica, Carpinteria, Goleta, Isla Vista, Montecito, Thousand Oaks,
Ventura County, San Luis Obispo County, Kern/Orange/Riverside/San Bernardino counties, California, and the whole
US for the Performance Max campaign only). Bundled with that are **312 negative geo exclusions** on live
campaigns (156 on Activities and Tours, 156 on Wine Tours) — someone once imported a long exclusion list rather
than selecting geos by hand. Wine Tours also carries a 200-mile radius proximity target.

Device modifiers: Activities and Tours lifts Desktop +10% and cuts Tablet −20%; Outdoor Ed **halves** Mobile and
Tablet. Ad schedule: 40 slots on live campaigns, e.g. Activities and Tours 07:00–21:00 in three blocks with +10%
weekday midday and Sunday morning, −15% Saturday afternoon; Outdoor Ed weekdays only 06:00–18:00.

**Audiences: there are none on any live campaign.** Zero remarketing lists, zero customer-match lists, zero
combined audiences. The only audience criteria in the whole account are **7 in-market/affinity interests on the
Coastal campaign**. The two campaigns literally named `Remarketing` and `Sales-Retargeting` are PAUSED and have
been since before 2026 — retargeting is off, not running quietly (P02 §7.3).

**Bidding.** 28 bidding strategies exist, of which **23 are orphaned AdWords-Express leftovers** with zero
campaigns attached. Of the five live ones, the only shared/portfolio strategy is
`11012437878` "Portfolio Maximize Conversions Value…", attached to **Activities and Tours** *and* to the
**paused** clientco campaign, sharing one **$25/day** budget with `reference_count = 2`. That is
the only shared budget in the account: the flagship kayak campaign and a dormant one compete for the same pot.
55 budgets exist; live campaigns account for $153/day, and the single largest budget ($100/day) belongs to a
**paused** Display campaign (P02 §8).

**Conversion actions — 52, and this is where the numbers stop meaning money.** The account's "Conversions" column
is written by three unrelated systems at once:

1. **GA4 purchase events** — one `GOOGLE_ANALYTICS_4_PURCHASE` action per brand property. The Adventure Co one
   (`1012191808`) is PRIMARY and counted: 52.5 conversions / $26,631.23 in 30 days. The Wine Tours, Island
   Kayaking and Coastal versions are **HIDDEN and excluded from Conversions** — three of four brands' online
   bookings are invisible to bidding.
2. **Google-hosted "local actions"** from the Business Profile — directions, menu views, website visits, "other
   engagements", each valued at $1. These dominate the raw count: 617 + 118 + 45 + 5 = **785 of the 871.86
   all-conversions** in 30 days.
3. **Hard-coded dollar values on page actions** — $500 (`Teambuilding Profiles`), $250 (`Confirmed clientco
   purchase`), $40 (`Calls from website`).

The result: **871.86 "all conversions" vs 192.86 "conversions"** in 30 days, and a reported conversion value of
$26,759.23 which is **10.8× spend**. That ratio is not a return figure; 99.5% of it is one GA4 purchase action's
imported revenue (P02 §2.1, §6.2–6.3).

### 5.3 Meta — a small, seasonal, fully-paused channel

**Structure.** One live account (`act_REDACTED`), plus a legacy account `act_REDACTED` (active, $0, 19
campaigns / 19 ad sets / 19 ads from the boosted-post era), a closed empty account `act_REDACTED`
(created 2024-10-07, never spent), and Suzanne Cohen's personal disabled account which our token cannot read
(403). Business portfolio `897625827089532`, verified, with **exactly one human admin — Suzanne** (P03 §3).

**Nothing is delivering.** All **35 campaigns in the main account are PAUSED**, all 73 ad sets PAUSED, 160 of
161 ads PAUSED (the one exception is `WITH_ISSUES`, paused since 2025-11-20). Spend for 2026-10-01 → 2026-11-20
is **$0.00**; the API returns an empty result set for that window (P03 §4.1, §7.2).

**The 2026 season** was three campaigns, 11 ad sets, 39 ads, **$7,571.47**:

| Campaign | Ad sets | Daily budget capacity | Flight | Spend |
|---|---:|---|---|---:|
| clientco & clientco \| June 2026 (Sales) | 5 | $87.50 | 2026-06-04 → 09-30 | $4,274.95 |
| SBWCT \| May 2026 (Sales) | 5 | $35.00 | 2026-05-08 → 09-30 | $3,102.21 |
| SBWCT \| May 2026 (Engagement) | 1 | $50.00 (campaign) | 2026-04-30 → none | $194.31 |

**The convention is consistent and worth naming**, because it repeats every season since 2023:

- `"<Brand> | <Month> <Year> (Sales)"` — `OUTCOME_SALES`, budget at the **ad-set** level, flight ends
  `YYYY-09-30T22:00`, optimisation `LANDING_PAGE_VIEWS`, billing on impressions.
- `"<Brand> | <Month> <Year> (Engagement)"` — `OUTCOME_ENGAGEMENT`, budget at the campaign level ($15–$50/day),
  no end date, Instagram-only placements, `POST_ENGAGEMENT`.

**And the critical caveat: even the "Sales" campaigns are not optimised to sales.** All 10 sales-campaign ad sets
run `optimization_goal = LANDING_PAGE_VIEWS` with `billing_event = IMPRESSIONS`, and **every one of the 11 ad
sets has `promoted_object = null`** — no pixel event is attached to any ad set. Meta is being used as a traffic
channel with a sales label; there is no purchase value anywhere in the bidding loop (P03 §4.2).

**Targeting** is city-radius geo plus age band plus one Mailchimp custom audience per ad set:
kayaking sets 25 mi around clientco / Ventura / LA / Long Beach / Riverside / Santa Clarita / Thousand Oaks,
ages 18–65, FB+IG feed/story/reels, audience "Mailchimp Kayaking Subscribers (June 2026)"; wine sets 50 mi around
clientco / LA / Long Beach / Ojai / Oxnard / Temecula, ages 21–65, audience "Mailchimp-Wine-June-2026".
One `flexible_spec` interest block per set ("Wine", "Food & Wine", "Luxury Travel", "Vineyard"; "Adventure
travel", "Outdoors", "National park"). **No `excluded_custom_audiences` anywhere** — nobody is excluded, so paid
impressions go to people who have already booked. No lookalikes in use despite lookalikes existing in the
account (P03 §4.4).

**Spend history** is strictly summer, peaking each July: 2024-07 $3,528.82; 2025 Jul $1,622.19; 2026 Jun–Sep
$1,627.45 / $1,541.47 / $1,545.48 / $1,487.62. Winter months in 2024 and 2025 are $0 with the occasional
gift-certificate burst in November–December (2025-11 $219.23, 2025-12 $509.99). Three-year total **$22,693.55**
against Google's **$88,893.53** (P03 §7.1).

**Pixels: five exist, one is live.** `REDACTED` "clientco Pixel (NEW)" (created 2024-06-12) is the live one
and fired within 24 hours of capture — in the off-season, with $0 spend, i.e. website traffic. Three legacy
pixels still receive stray hits (`REDACTED`, `REDACTED`, `REDACTED`); one
(`917445122774647`) has never fired. The live pixel is installed in **all four** GTM containers, including
Coastal (P03 §6, §6.1).

### 5.4 GA4 and GTM — how the tracking is actually wired

**Four GA4 properties, in four separate GA4 accounts.** This is the single most consequential structural fact on
the office side: the four brands are not four views in one account, they are four accounts created between 2007
and 2023, each holding exactly one property and one web stream (P04 §2, §2.1):

| Brand | Property | Parent account | Stream |
|---|---|---|---|
| Adventure Co | `REDACTED` | `accounts/REDACTED` (2007) | `G-E63WX2LWL6` |
| clientco | `REDACTED` | `accounts/REDACTED` (2017) | `G-1MQ79JFDKC` |
| Wine Tours | `REDACTED` | `accounts/REDACTED` (2017) | `G-MTG2TFEFHY` |
| clientco | `REDACTED` | `accounts/REDACTED` (2023) | `G-3RQS7LGZ1H` |

All four: USD, `America/Los_Angeles`, `GOOGLE_ANALYTICS_STANDARD` (so 14-month retention is the ceiling, and all
four are now at 14 months). All four link to the **same Google Ads account `REDACTED`** — so on the Ads side the
brands are already fused while on the GA4 side they are four isolated reports. That asymmetry is exactly the seam
DARPA exists to bridge (prior art, GA4 audit; P04 §2).

**Four GTM containers, 54 tags.** One account per container, no second containers hiding anywhere (P08 §3):

| Account | Container | Brand | Live version | Tags | Triggers | Vars |
|---|---|---|---|---|---:|---:|
| SBAC Websites `6000561349` | `GTM-T6SX446` | clientco.com | v51 "up" | 37 | 36 | 6 |
| Wine Country Tours `6000810626` | `GTM-NCS24CC` | winetours-santabarbara.com | v22 | 10 | 7 | 3 |
| clientco `6071888000` | `GTM-T9L9TK3` | clientco.com | v5 "delete cookiescript" | 3 | 1 | 1 |
| clientco `6245510968` | `GTM-K7ZRXKMN` | www.islandkayaking.com | v9 | 4 | 3 | 0 |

**One container does the work of three brands.** `GTM-T6SX446` is a deliberate cross-brand router: it takes
clientco's `dataLayer` ecommerce events (`clientco_page_view`, `view_item`, `add_to_cart`, `view_cart`,
`begin_checkout`, `purchase`) and splits them into three separate GA4 streams using per-brand triggers plus
`blockingTriggerId`. Wine Tours' property is fed from **two** containers (the shared clientco tenant plus its own
marketing site), and so is clientco. Any edit made "for SBAC" in that container can change Wine Tours' and
clientco's data — 7 blocking relationships are all that hold the three brands apart (P08 §4.1, §8.7).

**The clientco seam.** The booking engine is clientco, and GTM is where a booking enters Google's world. What those
`purchase` events carry: `ecommerce.items`, `item_name`, `pageUrl`. What they do **not** carry: any customer
identifier or booking reference. That absence is the structural reason a clientco reconciliation is needed, and it
lives in this layer, not in Google's (P08 §9).

**Coastal is the exception.** Its GA4 (`G-3RQS7LGZ1H`) is hardcoded via WP Site Kit, its Meta/TikTok/OpenAI
conversions flow through the PixelYourSite Pro WordPress plugin (including server-side CAPI), and its GTM
container is a thin 3-tag prior-agency container. Its measurement cannot be managed through GTM without a
migration decision (P08 §9).

**Consent.** GTM itself is gated by the Complianz plugin (the container is injected inside a consent category),
but **no brand sends a Google Consent Mode v2 signal** — see §6.4.

---

## 6. Known drift and defects

Six defects, all verified against the live systems on 2026-11-20. They are listed in order of how much they
distort a decision, not in order of how hard they are to fix. **Nothing here has been changed** — this is the
as-is record.

### 6.1 Phantom conversion values: $500 / $300 in GA4, and a $500 action in Ads that *does* fire

This is the most-misunderstood finding in the system, because it is really two findings on two surfaces.

**On the GA4 side (the original claim, and it is true).** The Adventure Co property `REDACTED` has three key
events configured with default monetary values, all created 2023-08-30, and **all three produced zero events in
the last 365 days** — re-verified live while writing this document:

```
fill_out_rfp_form   default value $500   events last 365d: 0
booked_trip         default value $300   events last 365d: 0
email_sign_up       default value $0     events last 365d: 0
```

All three are `ONCE_PER_SESSION` and still exported to Google Ads as conversion actions. An automated bid
strategy reading them is told a $500 and a $300 conversion exist and simply never arrive. (P04; prior art GA4
audit §2.3; measured by SDD author via `keyEvents` + `runReport`.)

**On the Google Ads side (the correction).** The claim "three conversions priced $500/$300 that never fired" is
**not accurate for the Ads account**, and the reality is worse in a different direction:

| Value | Action | Did it fire? |
|---|---|---|
| **$500** | `Teambuilding Profiles` (`208385507`), WEBPAGE, always-use-default-value, PRIMARY | **Yes — 185 lifetime, 130 in 2026, $92,500 lifetime / $65,000 in 2026.** Last fired 2026-10-14 |
| **$300** | *no such action exists* | — |
| **$250** | `Confirmed clientco purchase` (`192131166`) — the one action designed to carry a real booking value | **Never. Zero conversions since 2023-11-01** |
| **$40** | `Calls from website` (`220194188`) | Once, ever |

So the account has booked **$65,000 of reportable conversion value in 2026 from a $500 page-load action**, against
$1,627 of clientco spend for the year — while the action that would have made the data honest
(`Confirmed clientco purchase`, $250) has never fired once (P02 §6.4).

**What this breaks:** any ROAS, CPA or "conversion value" figure quoted from the Ads UI. The metric is not
measuring money; it is measuring page loads at a fixed price.

### 6.2 Wine Tours counts page views as conversions — 4,177 of 4,502 (92.8%)

The Wine Tours GA4 property `REDACTED` has three "conversions" that are page views, all `ONCE_PER_SESSION` at
$0 value:

| Event | Last 365 days | What it actually is |
|---|---:|---|
| `wine_shuttle` | 3,392 | a page view on the shuttle page |
| `contact_us` | 443 | a page view on the contact page |
| `about_us` | 342 | a page view on the about page |
| *subtotal* | **4,177** | |
| `purchase` | 325 | the only real commercial event |

**4,177 of 4,502 conversions — 92.8% — are page-view noise** (measured by SDD author 2026-11-20; the 2026-11-16
audit recorded 4,197 in a slightly earlier window). On the Ads side the same defect appears in a smaller,
distorted form: the `about_us` action is category `PAGE_VIEW` and marked PRIMARY + included in Conversions, and
the `wine_shuttle` action has recorded **2,777 conversions lifetime at $0 value** (P02 §6.4).

**What this breaks:** Wine Tours' conversion rate and ROAS. Any figure quoted for this brand today is wrong by
an order of magnitude, and the tCPA of $110 the Wine Tours search campaign bids against is being chased against
a number that includes page views.

### 6.3 Meta purchase value: $29.6M of phantom revenue, from 159 events in two 2024 campaigns

Lifetime `action_values.purchase` in Meta is **$29,740,573.28** against 384 purchase events — **$77,449 per
purchase**, when real tours cost $50–$500. This is the "~$77k/purchase bug" the office has heard about, and the
per-campaign breakdown identifies it precisely:

| Campaign | purchase events | attributed value | value / purchase |
|---|---:|---:|---:|
| 2024 Summer Wine Tours (`120213215870060242`) | 90 | $19,594,815.94 | $217,720 |
| clientco & clientco 2024 End of Summer Ads (`120213866392670242`) | 69 | $10,032,355.30 | $145,396 |
| **the defect (159 events)** | | **$29,627,171.24 = 99.6% of all value** | |
| all other 17 campaigns | 225 | $113,402.04 | **$504** ← sane |

Everything outside those two campaigns averages $504 per purchase, which is exactly a tour price. Recent data
is clean: last 90 days = 2 purchases / $477.00. **The live pixel is not broken; the 2024 events are.**

Two related corrections belong with it:

- **The "attribution-window drift" the earlier audit reported is a reader bug, not a Meta bug.** `purchase` is
  stable at 384 across every field/attribution shape tested. The 3,076 figure was the **sum of eight
  `action_type` aliases containing the substring "purchase"** — alias double-counting in our own probe.
- **Billing and insight spend differ by $1,231.97** (`amount_spent` $25,420.43 vs lifetime insight $24,188.46).
  Use insight spend for media analysis; do not reconcile it against the invoice.

**What this breaks:** any ROAS or LTV model trained on lifetime Meta `action_values` — wrong by ~150×.

### 6.4 No Google Consent Mode v2 anywhere, on any brand

There is **no tag of any consent type** in any of the 54 tags, no `gtag('consent','default',…)` in any custom
HTML body, and no consent signal in any page. The smoking gun is a custom template named **"CookieScript CMP
(Consent Mode)"** imported into **all four** containers (SBAC 58, WT 11, CTB 9, IK 6) and **used by nothing** —
version names show it was added and deleted twice (`v4 "+ Cookiescript"` → `v5 "delete cookiescript"` on CTB and
IK).

What is used instead is a blunt on/off gate:

- **WT and IK** fire GA4 only on `cmplz_event_statistics` and Meta only on `cmplz_event_marketing`; GA4 tags
  carry `consentStatus = "needed"`.
- **SBAC** has no consent trigger and no Complianz template tag at all — all 37 tags are `consentStatus = "notSet"`,
  and its gating is site-side: the Complianz plugin injects the container inside the **"functional"** category,
  which is the wrong category for analytics.
- **CTB** — all 3 tags `notSet`, gated outside GTM.

**What this breaks:** Google receives no `ad_storage` / `analytics_storage` / `ad_user_data` /
`ad_personalization` signal on any brand, so nothing can be modelled. EEA and California ads personalisation are
impaired, and any conversion value DARPA later writes into Google Ads inherits the same gap (P08 §8.1).

### 6.5 Legacy and dead tracking debris in the containers

Four separate items, all still published:

| Item | Where | State |
|---|---|---|
| Paused Universal Analytics tag `UA-REDACTED-1` | SBAC tag 5 "GA - Pageview Tag - All Pages" | `paused: true`; UA stopped processing July 2023. The only paused tag in all four containers |
| 2012-era `pagead/conversion.js` | SBAC tag 14 "Google Team Building Conversion TrackingTag" | deprecated endpoint, still references `AW-1071254412` / label `F8FmCOPrrmMQjJfo_gM` |
| `_googWcmGet` call tracking | SBAC tag 7 "Callback Tag" | deprecated; rewrites the phone number in the DOM, depends on global `jQuery` |
| Dead form-submit tag | SBAC tag 24 + trigger 23 | waits for `gtm4wp.contactForm7Submitted`, a **plugin that is not installed on any site** — so the flagship brand's contact-form leads have never reached GA4 |

Plus: a production trigger referencing the `.local` dev hostname `https://sbadventure.local/faqs/`; six
click-text "interest" tags (31/33/35/37/39/45) that double-count tour interest now that `view_item` exists; a
duplicated GA4 config tag (17 literal stream id, 56 via variable); and three dead Classic-UA property ids on
three brands. Zero `notes` exist on any tag, trigger, variable or container in all four containers — version
names are the entire history (P08 §8.2–8.8).

**What this breaks:** nothing today, in the sense that these tags either never fire or fire harmlessly. They
break *silently* when Google retires an endpoint, and in the meantime they make "is this tracking working?" a
question nobody can answer from configuration alone.

### 6.6 Pipeline-adjacent defects worth knowing

| Item | Detail | Impact |
|---|---|---|
| $12,123.88 of Google Ads spend is unallocated | campaign `1001110748` "clientco Tour Center" → `brand_id = 0` | brand-level totals must not drop brand 0 |
| $8,496 of spend is LOW confidence | campaign `9222446295` "clientco Winery Tour" — name says Wine, performance leans Adventure Co | Wine Tours totals are slightly overstated |
| 3 of 4 brands' purchases excluded from Ads bidding | `GOOGLE_ANALYTICS_4_PURCHASE` actions for WT / IK / CTB are HIDDEN, not primary | the account optimises on Adventure Co bookings only |
| Meta website audience is ~20 people | `clientco - All Website Visitors 180` = 20, despite a firing pixel | no website retargeting is possible today |
| No Meta brand separation | one pixel across four domains, no custom parameter; 12 audiences with a duplicate name | Meta reporting cannot split brands |
| Coastal has $0 GA4 revenue and 221 sessions/28d | `LEAD_GEN` brand — quotes and calls, no on-site checkout | ROAS for CTB is structurally 0 or divide-by-zero; **not** a broken pixel |
| GA4 retention was 2 months on Coastal | raised to 14 months on 2026-11-20; event detail before that date is permanently gone | raw history for CTB starts 2026-11-17 regardless |
| GA4 loader runs `:latest` | the other two jobs are pinned by digest | a re-push changes production behaviour with no job-config change |
| Mixed scheduler timezones | Google Ads ticker on UTC, GA4 + Meta on `America/Los_Angeles` | identical hourly cadence today; would split a daily batch across local days |
| `darpa_ops.dq_results` writer is internal | hourly check rows appear at :00 alongside the loaders, but no 4th Cloud Run job exists | observability works; its exact execution path is not documented in any dump |

---

## 7. Open questions and gaps

These are things the current system cannot answer or does not hold. Some are technical, some are ownership
questions that only the office can settle.

### 7.1 The cross-channel join key is email, and nothing in the pipeline has it

This is the central gap. The three sources can only meet on `date` (and, for two of them, `brand_id`). To
connect an ad click to a booking — the actual question "which ad dollar produced this customer" — the only
identifier that exists across the whole estate is the **customer's email address**. And:

- **GA4 exposes no user-level identifier at all** — no user id, no email, no client id in the reporting surface.
  `user_pseudo_id` exists in the raw export (3 days of it), but it is a device-scoped cookie, not a person.
- Meta's audience lists are **email-based (Mailchimp uploads)**, and the pixel sees a browser, not a customer.
- The **clientco booking engine** knows the email, the booking number and the revenue — and none of it is in
  BigQuery. The GTM `purchase` events carry no customer id and no booking reference (P08 §9).
- The Google Ads account can return `gclid` on a click, but nothing captures it at booking time.

So today the join is **date-level**, and the honest name for it is "correlation at day grain", not attribution.
Closing it requires the booking system (clientco/clientco) and email as the key. That work is **not in this document's
scope** — it is recorded here as the gap the current model stops at.

### 7.2 clientco's GTM history and ownership

As of 2026-11-20 the container `GTM-T9L9TK3` (account `6071888000`, container `101960400`) **is readable** —
it was a 404 on 2026-11-16 and a 200 today. That closes the earlier "we cannot see Coastal" gap, and it is good
news: the Meta pixel is confirmed present on all four brands.

What it does not answer: **who owns that account, and what history it carries.** The account name is "Coastal
Team Building", the container has been live since 2023-02-07 with a fingerprint matching that date, and it
contains only 3 tags (a LinkedIn Insight tag pair and the Meta pixel). Everything else for Coastal lives
outside GTM — GA4 hardcoded via Site Kit, conversions via PixelYourSite Pro (including its own server-side
CAPI). Questions the office needs to answer:

- Is `6071888000` under clientco's ownership, or a previous agency's, and who can publish to it?
- Should Coastal's tracking be migrated into a container clientco controls, or left where it is?
- Coastal has only the 5 default built-in GTM variables enabled — it cannot observe clicks or forms at all. Any
  future "track the RFP button" request needs a variable added first, not just a tag.

### 7.3 Meta off-season behaviour

Meta spend is $0 from October to April, and the API returns **no rows at all** for zero-spend days — not rows
with `spend = 0`. Consequences to settle before any model consumes it:

- `darpa.daily_meta` stops at 2026-09-30 and will stay stopped until the 2027 season. Every consumer must
  `COALESCE(…, 0)` or it will read "missing" as "broken".
- The loader's `LOOKBACK_DAYS=3` window is running hourly against an account with nothing to report; the
  data-quality job records this as `INFO` (`freshness.meta`, `completeness.meta`), not `FAIL` — correct today,
  but the distinction has to survive into any alerting.
- Is the off-season pause **intentional** (it matches the office's stated "we don't spend on Meta in the
  winter") or an artefact of nobody turning campaigns back on? The 2025‑11/2025‑12 gift-certificate campaigns
  suggest the account is sometimes revived; the 2026 campaigns all end 09-30.

### 7.4 Other questions the dumps leave open

| # | Question | Why it matters |
|---|---|---|
| 1 | Which brand does campaign `1001110748` "clientco Tour Center" belong to? ($12,123.88 unallocated) | brand-level spend is understated for one brand and overstated for none |
| 2 | Is `9222446295` "clientco Winery Tour" Wine Tours or Adventure Co? (LOW confidence, ~$8,496) | Wine Tours' totals move by ~2% either way |
| 3 | Was `Confirmed clientco purchase` ($250) ever wired to anything? It has never fired | it is the only conversion action that could carry real booking value |
| 4 | Is the $500 `Teambuilding Profiles` action intended to fire on page load? 130 conversions in 2026 | it books $65k of reportable value against $1,627 of spend |
| 5 | Who owns consent? No Consent Mode v2 on any brand | blocks any EEA/California modelling claim |
| 6 | Which of the four GA4 accounts is "the" account for reporting? They are four separate accounts | per-account API enumeration is required; "the GA4 account" does not exist |
| 7 | Why is clientco's Ads purchase action HIDDEN while it is the biggest revenue brand ($4.2M)? | the account neither counts nor optimises toward its largest booking stream |
| 8 | Meta discovery requires the business node `897625827089532` (`me/adaccounts` is empty for a system user) | any future job that assumes `me` will silently see zero accounts |
| 9 | One human admin (Suzanne) on the Meta business portfolio | loss of her access breaks pixel and audience administration for everyone |
| 10 | `change_event` retention is only 30 days | config history older than a month does not exist anywhere |
| 11 | The raw GA4→Ads campaign bridge (`session_traffic_source_last_click`) is unused | 662 events on one day already carry matching campaign ids |
| 12 | No timezone reconciliation between the three sources | a "day" is three different 24-hour windows |

---

## 8. Glossary

Plain-English definitions for everyone in the room. Terms are grouped so the document reads top-down from
business to technical.

### 8.1 Business and advertising terms

| Term | What it means here |
|---|---|
| **Brand** | One of the four businesses: clientco (Adventure Co), clientco (clientco), clientco, clientco. Adventure Co is the parent of the other three. |
| **Ad account** | The container Google or Meta gives you to spend money in. clientco has one Google Ads account (`REDACTED`) and one Meta ad account (`act_REDACTED`); all four brands are campaigns inside them. |
| **Campaign** | A group of ads with one budget and one objective. Google Ads has 53 (9 live); Meta has 35 (0 live). |
| **Ad set / ad group** | The layer under a campaign that holds targeting and (on Meta) often the budget. 105 ad groups on Google; 73 ad sets on Meta. |
| **Daily budget** | The most a campaign may spend in a day. The 9 live Google campaigns total $153/day; actual spend is ~$83/day. |
| **Bidding strategy** | The rule the platform uses to set bids. "Maximise conversions" chases the most conversions; "target CPA $110" tries to keep cost-per-conversion at $110; "manual CPC" means a human sets the bid. |
| **tCPA / tROAS** | Target cost per acquisition / target return on ad spend. A number the office hands Google as a goal. |
| **Conversion** | Whatever you tell the platform counts as a success. The problem in §6 is that several "conversions" here are page views. |
| **Conversion action** | One defined conversion (a purchase, a call, a page view). Google Ads has 52 of them; 28 are enabled. |
| **Key event** | GA4's name for a conversion. Adventure Co has 7; three of them have never fired. |
| **CPA / ROAS** | Cost per acquisition (spend ÷ conversions) / return on ad spend (revenue ÷ spend). Both are only as good as the conversion definition behind them. |
| **Attribution** | Deciding which ad gets credit for a booking. Currently the system can only correlate at day level — see §7.1. |
| **Attribution window** | How long after a click a conversion still counts (Meta: 1-day click here). |
| **Pixel** | A small tracking script on the website that reports visits and events to Meta. clientco has one live pixel (`REDACTED`) on all four sites. |
| **Consent Mode** | Google's mechanism for telling it whether a visitor agreed to analytics/advertising cookies, so it can model what it cannot see. Not implemented anywhere here (§6.4). |
| **gclid / fbclid** | The click identifiers Google and Meta append to ad clicks. `gclid` is captured by GA4; `fbclid` is not captured at all. |

### 8.2 The data platform

| Term | What it means here |
|---|---|
| **GCP / project** | Google Cloud, and the container that holds everything DARPA runs. Project `darpa-pipeline`, number `REDACTED`, created 2026-11-16. |
| **BigQuery** | Google's data warehouse — where all the numbers are stored and where SQL runs. |
| **Dataset** | A folder inside BigQuery. Six exist: `darpa` (our tables), `darpa_ops` (health checks), and four `analytics_<number>` (GA4's own raw export). |
| **Table / view** | A table stores rows; a view is a saved query that looks like a table but computes on read. `vw_daily_performance` is a view. |
| **Schema** | The list of columns and their types in a table. |
| **Row count** | How many rows a table holds. `daily_ga4` has 26,997; `daily_meta` has 462. |
| **Dimension table** | A small lookup table that adds meaning — here, which campaign or property belongs to which brand (`dim_brand`, `dim_campaign`, `dim_ga4_property`). |
| **Fact table** | The big table of measured numbers — here, one per day per campaign/property/account (`daily_google_ads`, `daily_ga4`, `daily_meta`). |
| **Join key** | The column two tables share so they can be combined. `brand_id` links Ads and GA4; `date` links all three; Meta has no brand key (§4.5). |
| **Cloud Run job** | A container Google runs on demand and then stops. Three exist, one per data source; none is a website or a server. |
| **Cloud Scheduler** | The timer that fires the jobs. Three tickers, all hourly (`0 * * * *`). |
| **Secret Manager** | Google's vault for credentials. Two secrets: `darpa-google-ads-key`, `darpa-meta-token`. Values are never printed or copied into code. |
| **Service account** | A robot identity used by a program instead of a person. Three loader SAs, one per job, plus an unused Compute default. |
| **IAM / role** | Who is allowed to do what. Each loader SA has the minimum it needs; the secret grant is on the secret itself. |
| **API** | The programmatic interface to a platform. DARPA reads via the Google Ads API, the Meta Marketing API, and the GA4 Data/Admin API. |
| **Idempotent / dedupe** | Running the same load twice does not double the numbers. The hourly loaders re-read a 3-day window (`LOOKBACK_DAYS=3`) and the view de-duplicates before summing. |
| **Data quality (DQ) checks** | Automated tests on the data — freshness, uniqueness, completeness. Results land in `darpa_ops.dq_results` every hour. |
| **UNALLOCATED (`brand_id = 0`)** | The bucket for spend nobody can attribute to a brand. All Meta spend sits here, plus one $12k Google campaign. It is real money, not an error — never filter it out of a total. |
| **LEAD_GEN vs ECOMMERCE** | How a brand makes money. ECOMMERCE (the three tour brands) sells online, so GA4 revenue is meaningful. LEAD_GEN (Coastal) sells by quote and phone, so its GA4 revenue is structurally $0. |
| **Raw vs modelled layer** | Raw = every event, exactly as GA4 wrote it (3 days of history, `analytics_*`). Modelled = the tidy daily aggregates the loaders build (3 years, `darpa.*`). They are not interchangeable (§4.6). |

### 8.3 Tag management

| Term | What it means here |
|---|---|
| **GTM / container** | Google Tag Manager — the box that holds the tracking tags for a website. Four containers, one per brand. |
| **Tag** | One piece of tracking code (a GA4 pageview, a Meta pixel, an Ads conversion). 54 tags across the four containers. |
| **Trigger** | The condition that makes a tag fire ("on this page", "on this click"). 47 across the estate. |
| **Variable** | A reusable value a tag or trigger can reference (a stream id, a page URL). 10 across the estate. |
| **Version** | A published snapshot of a container. 87 versions exist across the four; version *names* are the only change history. |
| **Consent gate** | The mechanism that stops tags firing until a visitor agrees. Here it is the Complianz plugin switching the whole container on or off — blunter than Consent Mode. |
| **clientco** | clientco's booking engine. It pushes ecommerce events into GTM, and it is where a booking actually completes. |

---

*End of document. All figures measured 2026-11-20 unless attributed to prior art. Read-only snapshot: no
campaign, budget, tag, pixel, table or cloud resource was created, changed or deleted in producing it.*
