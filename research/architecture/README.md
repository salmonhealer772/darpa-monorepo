# DARPA — Architecture

This directory is the **canonical record of the system as it actually runs today** — the implemented data layer, the ingestion jobs, the warehouse model, auth, monitoring, and current state. It complements (not replaces) the read-only *research* audits in `../ga4/`, `../gtm/`, `../google-ads/`, `../meta/`, and the design decisions in `../architecture.md`.

If you want to know **what DARPA can read and control** on each platform, read the `../<platform>/README.md` audits. If you want to know **what we have actually built and stood up**, read this directory.

## Files

| File | What it covers |
|---|---|
| `00-what-we-are-doing.md` | **Start here.** The functional "what are we doing" — plain, no implementation detail. |
| `01-overview.md` | The whole system in one picture: data flow, components, goals, current status. |
| `02-data-layer.md` | BigQuery — datasets, tables, schemas, and what each table holds. |
| `03-ingestion.md` | The three Cloud Run loaders + the GA4→BigQuery export + Cloud Scheduler. |
| `04-warehouse.md` | The shared brand dimension, campaign mapping, and the unified daily view. |
| `05-auth-iam.md` | Service accounts, domain-wide delegation, secrets, and who-can-do-what. |
| `06-monitoring.md` | The data-quality watchman and the checkable status endpoint. |
| `07-current-state.md` | What is live, what is pending, and the known data-quality defects. |
| `08-write-surface.md` | The output leg — Google Ads + Meta APIs, and what we can control on each. |

## The one-line version

DARPA reads **GA4** (aggregate via the Data API + raw events via the native BigQuery export), **Google Ads** (campaign/day spend), and **Meta** (account/day spend) into **BigQuery** (`darpa-pipeline`), keys it all to a shared **brand dimension**, exposes a **unified daily view** (`vw_daily_performance`), and watches it with an **hourly data-quality check** that reports through a **checkable status endpoint** — as the foundation for a self-adjusting budget model (not yet built).
