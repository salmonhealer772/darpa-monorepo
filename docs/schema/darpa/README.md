# darpa-pipeline:darpa

## Tables

| Name | Columns | Description | Type |
| ---- | ------- | ------- | ---- |
| [_raw_export_ledger](_raw_export_ledger.md) | 9 | B5c GA4 gap ledger: raw (analytics_*) vs aggregate (daily_ga4) coverage per brand | TABLE |
| [attribution_baseline](attribution_baseline.md) | 9 | DARPA attribution baselines: pre-upload conversion totals to diff against. | TABLE |
| [attribution_recheck](attribution_recheck.md) | 26 | DARPA attribution re-check: one row per check. `attributed` comes from the Google Ads campaign report (metrics.conversions for conversion action 7915528261) and NEVER from an upload/ingest status. | TABLE |
| [attribution_report](attribution_report.md) | 13 | DARPA attribution stream: the FULL Google Ads campaign report, one row per (day, campaign, conversion action), MERGE-idempotent. No action filter: every conversion action the account reports is visible here. | TABLE |
| [budget_history](budget_history.md) | 13 |  | TABLE |
| [control_flags](control_flags.md) | 5 |  | TABLE |
| [daily_close_activity](daily_close_activity.md) | 87 |  | TABLE |
| [daily_close_contact](daily_close_contact.md) | 18 |  | TABLE |
| [daily_close_event](daily_close_event.md) | 17 |  | TABLE |
| [daily_close_form_submission](daily_close_form_submission.md) | 18 |  | TABLE |
| [daily_close_lead](daily_close_lead.md) | 31 |  | TABLE |
| [daily_close_opportunity](daily_close_opportunity.md) | 43 |  | TABLE |
| [daily_close_sequence](daily_close_sequence.md) | 14 |  | TABLE |
| [daily_close_sequence_subscription](daily_close_sequence_subscription.md) | 21 |  | TABLE |
| [daily_contribution_margin](daily_contribution_margin.md) | 20 |  | TABLE |
| [daily_ga4](daily_ga4.md) | 9 |  | TABLE |
| [daily_google_ads](daily_google_ads.md) | 8 |  | TABLE |
| [daily_google_ads_snapshot_20261120T0059Z](daily_google_ads_snapshot_20261120T0059Z.md) | 6 |  | TABLE |
| [daily_meta](daily_meta.md) | 6 |  | TABLE |
| [daily_meta_dedup_20261120T0100Z](daily_meta_dedup_20261120T0100Z.md) | 5 |  | TABLE |
| [daily_meta_snapshot_20261120T0100Z](daily_meta_snapshot_20261120T0100Z.md) | 5 |  | TABLE |
| [daily_clientco](daily_clientco.md) | 44 |  | TABLE |
| [decisions](decisions.md) | 16 |  | TABLE |
| [dim_brand](dim_brand.md) | 7 | DARPA shared brand dimension. One row per brand plus a brand_id 0 UNALLOCATED member that exists so unattributable spend (currently all of Meta, plus the un-mappable 'clientco Tour Center' Google Ads campaign) is EXPOSED rather than dropped or smeared across real brands. Adventure Co (1) is the parent of clientco (2), Wine Tours (3) and clientco (4). Source of truth for brand_id used by dim_ga4_property, dim_campaign and vw_daily_performance. | TABLE |
| [dim_campaign](dim_campaign.md) | 6 | Google Ads campaign_id -> brand_id map for the 10 campaigns that actually carry spend in darpa.daily_google_ads. Keyed on the stable campaign_id (added by B3), not the campaign name. Conventions: (1) 'clientco Tour Center' is deliberately left at brand_id 0 - a $12k storefront nobody can identify, so it is exposed as unallocated instead of guessed. (2) 'clientco Winery Tour' is LOW confidence: the name says wine, but the historical data leans Adventure Co. (3) Paused legacy campaigns that exist in dim_google_ads_campaign but have no spend rows in daily_google_ads are intentionally NOT mapped here - mapping them would be a guess, and vw_daily_performance routes any unmapped campaign_id to brand_id 0 so it stays visible. Re-run this file after adding a campaign; vw_daily_performance picks it up with no other change. | TABLE |
| [dim_close_group](dim_close_group.md) | 8 |  | TABLE |
| [dim_close_outcome](dim_close_outcome.md) | 10 |  | TABLE |
| [dim_close_user](dim_close_user.md) | 11 |  | TABLE |
| [dim_ga4_property](dim_ga4_property.md) | 5 | GA4 property -> brand map. darpa.daily_ga4 already carries a brand column that is 1:1 with property_id; this table makes that relationship explicit and keyed on property_id so GA4 can be joined to the shared dim_brand.brand_id. All four properties are HIGH confidence: the brand value is emitted by the GA4 export itself. | TABLE |
| [dim_google_ads_campaign](dim_google_ads_campaign.md) | 4 |  | TABLE |
| [meta_history_raw](meta_history_raw.md) | 6 |  | TABLE |
| [clientco_booking_attribution_v1](clientco_booking_attribution_v1.md) | 11 |  | VIEW |
| [upload_ledger](upload_ledger.md) | 8 |  | TABLE |
| [upload_runs](upload_runs.md) | 12 |  | TABLE |
| [vw_daily_performance](vw_daily_performance.md) | 19 | DARPA unified daily performance view. One row per (date, brand_id) for every calendar day from the earliest date held in any source through today (or the latest source date, whichever is later), across all 5 dim_brand members, so a channel-day with no data appears as an explicit zero with a *_reported flag set FALSE rather than vanishing. COLUMNS: ga4_* = web outcomes (sessions, active users, revenue, key events) from daily_ga4 rolled up from (property, channel) to brand via dim_ga4_property; google_ads_* = paid search spend/impressions/clicks from daily_google_ads mapped campaign_id -> brand_id via dim_campaign; meta_* = Meta spend/impressions/clicks, which sits ENTIRELY at brand_id 0 (UNALLOCATED) because the Meta loader is account-level and cannot be brand-attributed - no split is fabricated; paid_spend_total = google_ads_spend + meta_spend. DEDUPE: daily_google_ads and daily_meta have carried duplicate (date, campaign) and (date, account_id) rows in the past, so both are SELECT DISTINCT-ed on their full row before aggregation; the view is correct whether or not those source dupes exist. Fixing the source dupes is brief B3/B4, not this view. CAVEATS: (1) ga4_active_users is a DAILY UNIQUE, not additive - it is the largest single-channel active-user count for the brand-day (a floor, since a true cross-channel dedupe is not recoverable from aggregate data). Do not SUM it across channels, brands or days. (2) Meta spend stopped landing 2026-09-30, so meta_* is 0 after that date and meta_reported is FALSE - that is a real pipeline gap, not a view bug. (3) brand_id 0 UNALLOCATED is not a brand: filter dim_brand.is_allocated if you want brand-only totals, but do NOT hide it when reporting spend, or unassigned money disappears. | VIEW |
| [vw_spend_inputs](vw_spend_inputs.md) | 5 |  | VIEW |
| [clientco_ts_probe](clientco_ts_probe.md) | 9 |  | TABLE |
| [clientco_ts_probe2](clientco_ts_probe2.md) | 16 |  | TABLE |
| [clientco_booking_google_ads_attribution](clientco_booking_google_ads_attribution.md) | 14 | Direct Google Ads attribution: one row per GA4 transaction ID with evidence of a Google paid visit, matched to its Google Ads campaign and clientco booking. Filter attribution_status=attributed for clean campaign-to-booking-to-margin attribution. GA4 revenue here is web-user data (not a revenue source); join to daily_contribution_margin on booking_number for real margin. | TABLE |
| [clientco_booking_google_ads_attribution_coverage](clientco_booking_google_ads_attribution_coverage.md) | 4 |  | TABLE |
| [clientco_booking_google_ads_attribution_purchase_evidence](clientco_booking_google_ads_attribution_purchase_evidence.md) | 7 |  | TABLE |

## Relations

![er](schema.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
