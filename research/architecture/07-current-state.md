# 07 — Current state (live vs pending vs defects)

Last updated: 2026-11-20. This is the honest "where are we now" snapshot.

## ✅ Live (built and running)

| Layer | What's live |
|---|---|
| GA4 → BigQuery export | raw per-event tables in all four `analytics_*` datasets (forward-only, from ~2026-11-17) |
| Loaders | all three Cloud Run jobs running hourly (`ga4`, `google-ads`, `meta`) |
| Google Ads dedupe | 269 duplicate rows removed; loader re-keyed on `campaign_id` with a uniqueness assertion |
| Meta healing | 61 missing days / $3,992.23 recovered; loader gap-heals; 3 dups removed; image pinned to git |
| Meta history capture | `meta_history_raw` (full 37-month window, 462 rows / $24,266.63) frozen |
| GA4 retention | all four properties at `FOURTEEN_MONTHS` (CTB raised from `TWO_MONTHS`) |
| Warehouse | `dim_brand` / `dim_campaign` / `dim_ga4_property` / `vw_daily_performance` |
| Gap ledger | `_raw_export_ledger` (raw-vs-aggregate coverage per brand) |
| Monitoring | hourly `dq_results` + checkable `/status` endpoint |
| Auth | one SA for everything Google; DWD `drive.readonly` for Drive |
| Write access | Google Ads + Meta write both **verified live** (production read + write confirmed 2026-11-20) |

## ⏳ Pending / not built

| Item | Status |
|---|---|
| **Self-adjusting budget model** (online learning / bandit) | design in `../architecture.md`; not built |
| ~~**Google Ads production access**~~ | ✅ **Resolved 2026-11-20** — production read + write now live (Explorer access granted). No longer a blocker. |
| **Cross-channel identity / clientco join key** | the `purchase` event carries no booking reference / customer id. The one high-leverage prerequisite: instrument `purchase` with a clientco booking ref + register a custom dimension. |
| **Write-back to Google Ads + Meta** | surfaces verified (dry-run), but no production writes yet (blocked by the Ads access level, among other things). |
| **GUI the office can steer** | not started. |

## Known data-quality defects (costing money now)

These were found in the read-only audits and are **independent of the pipeline** — they corrupt any model built on the data until fixed.

| # | Defect | Severity | Source |
|---|---|---|---|
| 1 | Three dead key events on Adventure Co (`fill_out_rfp_form` $500, `booked_trip` $300, `email_sign_up` $0) with **zero events in 365 days**, still exported to Ads | High | GA4 |
| 2 | Wine Tours counts navigational page views as conversions (`wine_shuttle`/`about_us`/`contact_us` ≈ 92% of volume) | High | GA4 |
| 3 | clientco `adsPersonalizationEnabled: false` | Medium | GA4 |
| 4 | clientco $0 revenue / 0 purchases (lead-gen, expected — but needs the right conversion) | Medium | GA4 |
| 5 | Meta `purchase` value misconfigured (≈ $77k/purchase) | High | Meta |
| 6 | Meta attribution-window variance (counts shift with query shape) | High | Meta |
| 7 | No Consent Mode v2 on any site | Medium | GTM |
| 8 | Coastal's GTM container owned by a prior agency (inaccessible) | Medium | GTM |
| 9 | Form submits not tracked on main brand (dead `GTM4WP` trigger) | Medium | GTM |

## Open decisions for the Dec 3 review

- Is clientco an e-commerce or lead-gen brand, and what should its conversion be?
- Which brand does `clientco Tour Center` belong to (~$12k)?
- Re-check `clientco Winery Tour` (LOW confidence → Wine Tours).
- Per-keyword bid management (needs **Basic** access at 15k ops/day) or campaign-level only (**Explorer**, 2.8k/day) — decide before building the writer.

## Coverage summary (per brand)

| Brand | Aggregate history | Raw events from | Notes |
|---|---|---|---|
| Adventure Co | 2023-11-18 | 2026-11-17 | gapless |
| clientco | 2023-11-18 | 2026-11-18 | gapless |
| Wine Tours | 2023-11-18 | 2026-11-17 | 2 scattered missing days |
| clientco | 2023-11-19 | 2026-11-17 | 10 scattered missing days; lead-gen |
