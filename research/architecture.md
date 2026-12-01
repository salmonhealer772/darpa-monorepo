# DARPA Architecture v2 — data layer + a self-adjusting decision system

This captures the architecture change: DARPA now reads GA4, Google Ads, GTM, Meta and clientco (bookings + margin), writes Google Ads and Meta, and is moving from a *static* model to one that **updates itself as new data arrives**.

The four inputs are loaded hourly by Cloud Run jobs into BigQuery: `darpa-ga4-loader`, `darpa-google-ads-loader`, `darpa-meta-loader`, and (new) `darpa-clientco-loader` — the clientco booking manifest (`clientcoGetManifestEntireDayByDate`) landing in `darpa.daily_clientco`.

## The full picture

```
READ                                              PROCESS                    WRITE
GA4 ──→ BigQuery  (event-level, effectively free) ┐
Google Ads API ──────────────────────────────────┤   budget-allocation     Google Ads
Meta Marketing API ──────────────────────────────┤──→ model (self-adjusting) ──→ Meta Ads
clientco (bookings + margin) ──→ BigQuery ────────────├
GTM (config audit) ──────────────────────────────┘
```

---

## ⚠️ FINAL-SALE TRACKING = clientco, NOT GA4 — verified 2026-11-21

**GA4 does not see sales. It never fires a `purchase` event.** Measured live: on 2026-11-20 clientco recorded 3 real bookings, but GA4 fired **0 `purchase` events** across all four properties — the funnel runs page_view → view_cart → add_to_cart → `begin_checkout` (8 people started checkout) and then **stops**. The booking completes on clientco's domain (`clientco.net/booking/web/...`), so GA4 is configured to look for `purchase` but it is never emitted.

**Therefore: ALL final-sale / booking / revenue truth comes from clientco (clientco).** GA4 is a TRAFFIC + FUNNEL factor only — useful for attribution, useless for "what actually sold."

Sources of truth:
- **What sold + revenue** → clientco: `clientcoGetManifestEntireDayByDate` (bookings) + `clientcoBookings_GetTicketDataByBookingId` (`totalCost`).
- **Traffic / funnel / attribution** → GA4 (sessions, active_users, source/medium, campaign, cart/checkout events).
- **Spend** → Google Ads + Meta.

## 1. Scale of operations (why this matters)

The four brands — **clientco**, **clientco** (clientco), **clientco**, and **clientco** — are a **small-to-mid** operation, not an enterprise:

| Metric | Value |
|---|---|
| Tracked revenue (12 mo, GA4) | ~**$4.1M** |
| 28-day revenue (all 4 brands) | ~$183k |
| Sessions / year | ~**350k** (~88k / 90 days) |
| Ad spend, 3 years | Google **$88,893** + Meta **$22,694** = **~$112k** (~$37k/yr) |

Every data-layer and modeling decision below is made against **this** scale, not a Fortune-500 budget.

---

## 2. Data layer — BigQuery (yes, and it is effectively free at our size)

**Research verdict: adopt BigQuery. Skip Oracle.**

| Option | Verdict | Why |
|---|---|---|
| **Google BigQuery** | ✅ **Adopt** | Native GA4 export, **free tier** (1 TiB query + 10 GiB storage / month), unsampled event-level data, **unlimited retention** (vs GA4's 14-month cap). At ~350k events/yr we sit inside the free tier — cost is measured in cents. |
| **Oracle** (ADW / Analytics) | ❌ Overkill | Enterprise data warehouse; priced and sized for companies orders of magnitude larger. No native GA4 path. |
| Snowflake | ❌ Overkill | Same enterprise tier as Oracle; no free tier that covers us; no GA4-native export. |
| Postgres / DuckDB / ClickHouse (self-hosted) | ⚠️ Viable alternative | Open-source, free, but *we* run the server, backups, and the GA4→warehouse loader. More moving parts, no Google-managed export. |

**What BigQuery unlocks that the GA4 API cannot:**
1. **Event-level data** (every event, with `user_pseudo_id`) — the GA4 API only returns aggregates.
2. **Unlimited history** — GA4's API caps user/event detail at 14 months; BigQuery holds it forever.
3. **One join surface** — GA4 events + Google Ads spend + Meta spend + clientco bookings, all queryable in one place with SQL.
4. **The prerequisite for the self-adjusting layer** — the model needs clean daily time-series, and BigQuery is where that lives.

Enabling it is a **write action on the GA4 properties** (turn on BigQuery export) + a BigQuery dataset — both outside a read-only audit, both trivial, both effectively $0/month at our volume.

---

## 3. The self-adjusting system — it has a name: **online learning**

The user asked what to call "a system that, instead of being set up once and returning a fixed answer, adjusts itself over time as new data arrives." The name is:

> **Online learning** (a.k.a. *online machine learning*, *incremental* or *continual* learning).

The contrast:

| | Batch / offline learning | **Online learning** |
|---|---|---|
| How it trains | Fit once on the full historical dataset, then **freeze** | **Update the model each time new data arrives** (daily/weekly) |
| What it returns | A fixed function → fixed recommendations | A function that **drifts toward the truth** as reality changes |
| Rebuild cost | Re-run the whole training job | One incremental update step |

For the specific job DARPA does — *take an action (set budgets), observe the result (revenue), update, repeat* — the online-learning family used is:

> **Multi-armed bandits** (specifically **contextual bandits**), and more broadly **reinforcement learning**.

A bandit is literally "try each channel, watch what returns, shift budget toward what wins, keep exploring a little." That is the exact loop DARPA wants, and it is *inherently* self-adjusting — no separate "retraining" step.

**Why this fits clientco's size better than a big batch model:** classic marketing-mix modeling (MMM) wants 1–3 years of clean data and enough spend variation to separate signal from noise — and ~$37k/yr of ad spend across 4 brands is *thin* for that. Bandits/online learning, by contrast, learn from **ongoing experiments** (explore → observe → update), which is exactly right when historical data is scarce but new data arrives every week. The user's instinct is the correct architecture for the size of the business.

---

## 4. Open-source software — options and setup difficulty (researched Oct 2026)

### Batch MMM libraries (train-once models)

| Library | Language | Style | Setup | Notes |
|---|---|---|---|---|
| **PyMC-Marketing** (PyMC Labs) | Python | Bayesian, most flexible | `pip install` — easiest | Also does CLV. Most robust channel estimates, fastest, scales. Best general pick. |
| **Meridian** (Google) | Python | Bayesian, geo-level | Moderate; wants BigQuery + Cloud | Heavier active development; geo-level suits multi-region, not 4 brands. |
| **Robyn** (Meta) | R | Ridge regression + auto model search | Heavier (R ecosystem) | Last release July 2025; R-only. |
| **LightweightMMM** (Google) | Python | Bayesian | — | **Archived** — superseded by Meridian. Don't use. |

### Online / bandit libraries (self-adjusting models)

| Library | Language | Notes |
|---|---|---|
| **Vowpal Wabbit** (Microsoft) | C++ / Python bindings | The canonical open-source contextual-bandit engine; but C++ install is fiddly and maintenance is thin. |
| **Custom Bayesian bandit** | Python | ~50–100 lines with PyMC/NumPy. For 4 brands and a handful of channels this is often the pragmatic answer — no heavyweight dependency. |

**Setup-difficulty verdict:** for *this* scale, the pragmatic path is **PyMC-Marketing (or a hand-rolled Bayesian bandit) in Python**, running on the existing VM. Meridian/Robyn add Google- or R-specific friction for no benefit at 4 brands; Vowpal Wabbit adds a C++ dependency for a problem small enough to model in a Python script.

---

## 5. Recommendation

1. **Adopt BigQuery** as the data layer (free at our scale, unlocks event-level + unlimited-retention + one join surface). Enable the GA4→BigQuery export.
2. **Run a self-adjusting (online-learning) budget model**, not a static one: a **Bayesian bandit** (or online-updated MMM) that reads daily spend + revenue from BigQuery and adjusts Google Ads + Meta budgets each cycle.
3. **Start simple**: a hand-rolled Bayesian bandit in Python, seeded with a lightweight PyMC-Marketing prior. Graduate to Meridian/pymc-marketing + proper MMM only if/when spend grows enough that the channel-level signal is worth the modeling cost.
4. **Keep both write surfaces** (Google Ads + Meta) — already verified working — as the model's output.

*This document supersedes the earlier "v1 = Google Ads only, Meta is v2" framing: both platforms are now read **and** written, and the model is self-adjusting rather than static.*
