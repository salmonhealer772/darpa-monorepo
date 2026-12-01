# DARPA

The pipeline that reads clientco's ad data and writes Google Ads + Meta budgets, using a **self-adjusting** model.

## Architecture

```
READ                        PROCESS                        WRITE
GA4 → BigQuery  ─┐
Google Ads ──────┤──→  self-adjusting budget model  ──→  Google Ads + Meta
Meta ────────────┘     (online learning / bandit)
```

- **Read:** GA4 (event-level via BigQuery export), Google Ads API, Meta Marketing API.
- **Process:** a **self-adjusting (online-learning)** budget model — it updates as new spend + revenue arrive, instead of a fixed model trained once and frozen.
- **Write:** Google Ads + Meta budgets (both write surfaces verified working).

## What "self-adjusting" means

The model is **online learning** (not batch learning): rather than being fit once on history and returning a fixed allocation, it updates its beliefs each cycle as new results come in — the *multi-armed bandit / reinforcement-learning* pattern of "try a channel, observe the return, shift budget toward what wins, keep exploring."

## Documentation

Full research lives in **[clientco/darpa-research](https://github.com/clientco/darpa-research)**:
- Read-only audits of every source — `ga4/`, `gtm/`, `google-ads/`, `meta/`.
- The data-layer decision (BigQuery vs Oracle, and why BigQuery is effectively free at our scale) — `architecture.md`.
- The open-source tool comparison (PyMC-Marketing, Meridian, Robyn, bandits) — `architecture.md`.

## Status

| Layer | State |
|---|---|
| Read — GA4, Google Ads, GTM, Meta | ✅ verified |
| Write — Google Ads + Meta | ✅ verified (dry-run / scope) |
| Data layer — GA4 → BigQuery export | ⏳ next step (not yet enabled) |
| Self-adjusting budget model | ⏳ to be built here |
