# 01 — System overview

## What DARPA is

clientco (clientco) runs four brands out of one office, one team, one Google Ads account:

| brand_id | Brand | GA4 property | Site |
|---|---|---|---|
| 1 | clientco (parent) | `REDACTED` | clientco.com |
| 2 | clientco ("clientco") | `REDACTED` | islandkayaking.com |
| 3 | clientco | `REDACTED` | winetours-santabarbara.com |
| 4 | clientco | `REDACTED` | clientco.com |

The office calls the whole project **DARPA**. The goal: synthesize website (GA4), Google Ads, and Meta data and shift budget across the four brands so each ad dollar does the most **lifetime** work — not just first-booking revenue.

## The pipeline today (what is actually running)

```
GA4  ──(Data API, hourly)──────────────┐
GA4  ──(native BigQuery export)────────┤
Google Ads ──(GAQL, hourly)────────────┤──►  BigQuery  (darpa-pipeline / us-west1)
Meta ──(Graph API, hourly + gap-heal)──┘          │
                                                  ├─ dim_* (brand/campaign mapping)
                                                  ├─ vw_daily_performance (unified view)
                                                  └─ darpa_ops.dq_results + /status endpoint

                        (self-adjusting budget model)  ← NOT BUILT YET
```

Three stages exist today; a fourth is planned:

1. **Ingestion** — three hourly Cloud Run loaders pull GA4 aggregate, Google Ads, and Meta into BigQuery. A native GA4→BigQuery export streams raw per-event data into `analytics_<property_id>` datasets.
2. **Warehouse** — a shared brand dimension + campaign/property mapping + a wide daily view join the three sources.
3. **Monitoring** — an hourly data-quality check writes results to `darpa_ops.dq_results` and serves a checkable `OK / DEGRADED / DOWN` status endpoint.
4. **Decision (planned, not built)** — a self-adjusting (online-learning / bandit) budget model that writes Google Ads + Meta. See `../architecture.md` for the design.

## Key facts at a glance

| Thing | Value |
|---|---|
| GCP project | `darpa-pipeline` (number `REDACTED`) |
| Region | `us-west1` |
| BigQuery datasets | `darpa` (aggregate + warehouse), `darpa_ops` (monitoring), `analytics_*` (4 × raw GA4 export) |
| Loaders | `darpa-ga4-loader`, `darpa-google-ads-loader`, `darpa-meta-loader` — hourly |
| Google Ads account | `REDACTED` |
| Meta ad account | `act_REDACTED` |
| Scale | ~$37k/yr combined ad spend; ~$4.1M/yr tracked GA4 revenue; ~350k sessions/yr |

## Where the full story lives

- Design rationale (BigQuery vs Oracle, online-learning vs batch): `../architecture.md`
- Platform audits (what we can read/control, with API proof): `../ga4/`, `../gtm/`, `../google-ads/`, `../meta/`
- This directory: the implemented system.
