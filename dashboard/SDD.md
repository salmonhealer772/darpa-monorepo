# DARPA Dashboard — System Design Document (SDD)

**Date: 2026-11-30** · v2 — verified against the live system (not the stale Nov-20/21 research docs)

A read-only visibility dashboard for the DARPA pipeline. It replaces Matthew's deleted marketing-funnel dashboard and shows the three things that actually matter.

---

## 1. What this dashboard shows (three views)

1. **The current Google Ads + Meta spending configuration** — what is live right now, with budgets, bidding, and targets.
2. **The state of the database and the streaming data that drives spend** — spend, bookings, and **actual per-booking contribution margin**.
3. **The ads-attribution tables** — which bookings have been matched to a specific ad campaign, and which are still unresolved.

It is **read-only**. It never writes to Google Ads or Meta. The budget-decision engine is a separate build (see §4).

---

## 2. View A — "How we are spending right now"

Live from the Google Ads API (`customers/REDACTED`, v26) and the Meta Marketing API (`act_REDACTED`).

**Google Ads — 9 ENABLED campaigns, $153/day total budget:**

| Campaign | Channel | Bidding strategy | Daily budget | Target |
|---|---|---|---|---|
| Activities and Tours | Search | Maximize conversion value | $25 | portfolio `11012437878` |
| clientco Adventur… | Video | Manual CPV | $50 | — |
| clientco Website traffic – Performance | Performance Max | Maximize conversion value | $17 | tROAS 114.9% |
| Website traffic – Search (clientco) | Search | Maximize conversions | $15 | tCPA $10 / booking |
| Wine Tours | Search | Maximize conversions | $15 | tCPA $110 / booking |
| clientco Tour Center | Smart | Target spend | $11 | — |
| clientco Winery Tour | Smart | Target spend | $10 | — |
| clientco.com | Search | Maximize conversions | $5 | none |
| Outdoor Ed | Search | Manual CPC | $5 | none |

Readouts the dashboard must surface:
- **Budget vs actual** — budgeted $153/day; actual spend is well under (the gap is the headline).
- **Cost per booking** — which campaigns are bargains and which are burns (two spend with zero tracked bookings).
- **Six different bidding strategies live in one account** — the dashboard *shows* this; it does not write it.

**Meta — paused** (off-season). No spend since Sept 30. Shown as "paused," not $0-by-accident.

*(Full account: 53 campaigns — 9 ENABLED, 35 PAUSED, 9 REMOVED. The dashboard's live view is the 9 ENABLED above.)*

---

## 3. View B — "What the database says" (streaming data)

The live system runs **10 Cloud Run jobs** in `darpa-pipeline`:

| Job | What it lands |
|---|---|
| `darpa-ga4-loader` | GA4 traffic/funnel → `darpa.daily_ga4` |
| `darpa-google-ads-loader` | Google Ads spend → `darpa.daily_google_ads` |
| `darpa-meta-loader` | Meta spend → `darpa.daily_meta` |
| `darpa-clientco-loader` | clientco manifest (headcounts/availability) → `darpa.daily_clientco` |
| `darpa-close-loader` | Close.com leads/opps → `darpa.daily_close_*` |
| `darpa-dq-monitor` | data-quality checks (not a loader) |
| `darpa-attribution-upload` | offline conversion upload (decommissioned, kept) |
| `darpa-attribution-recheck` | attribution verification (decommissioned, kept) |
| `clientco-booking-google-ads-attribution` | first-party attribution (CK's job) |
| `clientco-ts-probe` | booking-timestamp probe |

**The critical fact about revenue and margin:**

- `darpa.daily_clientco` holds **headcount, availability, capacity, and outstanding balance — NOT revenue.** There is no revenue column.
- **Revenue and margin are computed**, not stored raw, through three tables:
  1. `darpa_margin_proof.dim_activity_margin` — **54 activities**, each with `price_adult` (and child/senior/student), `fixed_cost`, `per_guest_cost`, and `has_cost_source` (15 measured from the office cost sheet + 39 imputed from a sibling tour).
  2. `darpa_margin_proof.daily_margin` — **one row per booking**: `revenue` (= headcount × price), `cost` (= fixed_cost + per_guest_cost × headcount), `margin` (= revenue − cost). Split into `margin_clientco` and `margin_close`.
  3. `darpa.daily_contribution_margin` — **23,240 rows**, the aggregated daily margin that feeds the engine (the model's target `y`).

**Margin is per-booking and headcount-dependent — it is not a fixed % per tour.** A small group can run *negative* (e.g. a 2-person harbor trip: $118 revenue vs $121.34 cost = −$3.34). The dashboard must show **actual margin per booking/date/brand**, not a static "this tour is 56%" list.

```python
revenue = headcount * price_adult          # from daily_margin
cost    = fixed_cost + per_guest_cost * headcount
margin  = revenue - cost
margin_pct = (revenue - cost) / revenue    # contribution margin, per booking
```

The dashboard's money readouts: **spend** (Google + Meta), **bookings** (clientco), **revenue + margin** (from `daily_margin` / `daily_contribution_margin`), broken down by brand and date.

---

## 4. View C — Ads attribution (front and center)

This is the view that answers "which ad campaign actually produced this booking?" — the most important question for shifting budget.

Source: `darpa.clientco_booking_google_ads_attribution` (CK's first-party job) — it matches a GA4 `transaction_id` to a clientco `booking_number` inside BigQuery, then attributes that booking to a Google Ads `campaign_id`/`campaign_name`.

**Live totals (2,489 bookings, $1.30M):**

| `attribution_status` | Bookings | Revenue | Meaning |
|---|---|---|---|
| `attributed` | **1,852** | **$962,187** | matched to a specific campaign ✅ |
| `campaign_unresolved` | 355 | $192,439 | GA4 saw a purchase, no campaign resolved |
| `awaiting_clientco_booking` | 270 | $139,476 | GA4 purchase, no clientco booking match yet |
| `conflicting_campaign_evidence` | 12 | $2,130 | two campaigns claim the same booking |

The dashboard must show this breakdown **clearly and up top** — attributed vs unresolved vs awaiting, and the attributed bookings grouped by campaign so the office can see, per campaign, real bookings and revenue (not Google's self-reported conversion count).

Support tables (shown as context, not the headline):
- `clientco_booking_google_ads_attribution_purchase_evidence` — per-purchase `source_medium` / `campaign_id` / `revenue_usd` evidence.
- `clientco_booking_google_ads_attribution_coverage` — which GA4 property has been checked through which date.

---

## 5. Data sources (exact tables)

All in BigQuery project `darpa-pipeline`:

- `darpa.daily_google_ads` — date, campaign, status, spend, impressions, clicks, campaign_id
- `darpa.daily_meta` — date, spend, impressions, clicks, account_id
- `darpa.daily_ga4` — date, property_id, brand, channel, sessions, revenue, key_events
- `darpa.daily_clientco` — date, activity, booking, headcount, availability, balance (NO revenue)
- `darpa.daily_close_lead` / `darpa.daily_close_opportunity` — quote-only revenue
- `darpa_margin_proof.dim_activity_margin` — per-activity price + fixed_cost + per_guest_cost
- `darpa_margin_proof.daily_margin` — per-booking revenue / cost / margin
- `darpa.daily_contribution_margin` — daily margin (the engine's target `y`)
- `darpa.clientco_booking_google_ads_attribution` (+ `_purchase_evidence`, `_coverage`) — first-party attribution
- `darpa.dim_campaign` / `darpa.dim_google_ads_campaign` / `darpa.dim_brand` — campaign → brand mapping

---

## 6. Architecture

- **Read-only.** No Google Ads / Meta write credentials, no mutate path.
- **BigQuery-backed.** One query per view. v1 = nightly JSON rebuild (reuse the loader pattern); upgrade = live query on open.
- **Serves JSON** to a thin frontend. Reuse the `darpa-dashboard` VM (nginx + Let's Encrypt already there) or a Cloud Run service.
- **Auth.** Real login from Secret Manager (not the deleted `admin`/`admin`).
- **The engine it feeds is a PyMC-Marketing Marketing Mix Model (MMM)** — adstock + saturation + seasonality — **not** a bandit. The dashboard visualizes its inputs (spend, margin, attribution) and its decisions; the engine itself lives in `engine/` and is a separate build.

---

## 7. Out of scope (explicitly not this build)

- The MMM engine + budget write (separate repo/`engine/`; not yet deployed).
- Booking reconciliation / identity resolution (the threading project).
- Meta write (paused anyway; the dashboard only reads).

---

## 8. Open questions for Aidan

1. Freshness — today's numbers (live) or yesterday's (nightly)?
2. Audience — you, Suzanne, Will, Brian? (decides label plainness)
3. Login — one shared password or per-person?

*(Non-blocking; v1 defaults: nightly snapshot, plain labels, one shared login.)*
