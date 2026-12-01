-- Verification queries for the B2 warehouse objects.
-- Every number here must hold. Run as:
--   bq query --project_id=darpa-pipeline --use_legacy_sql=false --format=csv < verify.sql
-- (one statement per bq call; split on the blank lines)

-- 1. Brand dimension: 5 rows, ids 0-4, Adventure Co the only parent.
SELECT brand_id, brand_name, parent_brand_id, is_parent, is_allocated, business_model
FROM `darpa-pipeline.darpa.dim_brand` ORDER BY brand_id;

-- 2. Shape: rows must equal days x 5 (calendar x brand spine, no gaps).
SELECT COUNT(*) AS n_rows, COUNT(DISTINCT date) AS n_days, COUNT(DISTINCT brand_id) AS n_brands,
       MIN(date) AS min_d, MAX(date) AS max_d
FROM `darpa-pipeline.darpa.vw_daily_performance`;

-- 3. Ads: the view total must equal the deduped source total exactly,
--    and the raw (possibly duplicated) source total must not be bigger.
SELECT ROUND((SELECT SUM(google_ads_spend) FROM `darpa-pipeline.darpa.vw_daily_performance`),2) AS view_ads_total,
       ROUND((SELECT SUM(spend) FROM (SELECT DISTINCT * FROM `darpa-pipeline.darpa.daily_google_ads`)),2) AS src_dedup_ads_total,
       ROUND((SELECT SUM(spend) FROM `darpa-pipeline.darpa.daily_google_ads`),2) AS src_raw_ads_total;

-- 4. Meta: the view total must equal the deduped source total and sit ENTIRELY
--    at brand_id 0. meta_spend_outside_brand0 must be 0.00.
SELECT ROUND(SUM(meta_spend),2) AS view_meta_total,
       ROUND(SUM(IF(brand_id != 0, meta_spend, 0)),2) AS meta_spend_outside_brand0,
       COUNTIF(brand_id != 0 AND meta_reported) AS nonbrand0_meta_rows
FROM `darpa-pipeline.darpa.vw_daily_performance`;

-- 5. GA4: revenue and sessions roll up exactly (channels summed, no loss).
SELECT ROUND((SELECT SUM(ga4_revenue) FROM `darpa-pipeline.darpa.vw_daily_performance`),2) AS view_ga4_rev,
       ROUND((SELECT SUM(revenue) FROM `darpa-pipeline.darpa.daily_ga4`),2) AS src_ga4_rev,
       (SELECT SUM(ga4_sessions) FROM `darpa-pipeline.darpa.vw_daily_performance`) AS view_sessions,
       (SELECT SUM(sessions) FROM `darpa-pipeline.darpa.daily_ga4`) AS src_sessions;

-- 6. Unallocated Ads spend must be exactly the deliberately unmapped campaign,
--    and no campaign_id in the source may be missing from dim_campaign.
SELECT ROUND((SELECT SUM(google_ads_spend) FROM `darpa-pipeline.darpa.vw_daily_performance` WHERE brand_id = 0),2) AS view_brand0_ads,
       (SELECT COUNT(DISTINCT campaign_id) FROM `darpa-pipeline.darpa.daily_google_ads` a
          LEFT JOIN `darpa-pipeline.darpa.dim_campaign` c USING (campaign_id)
        WHERE c.campaign_id IS NULL) AS unmapped_campaigns;

-- 7. Per-brand month, the read the whole exercise exists for.
SELECT brand_id, brand_name, ROUND(SUM(google_ads_spend),2) AS google_ads_spend,
       ROUND(SUM(ga4_revenue),2) AS ga4_revenue, SUM(ga4_sessions) AS ga4_sessions,
       ROUND(SUM(google_ads_spend) / NULLIF(SUM(ga4_sessions),0), 4) AS cost_per_session
FROM `darpa-pipeline.darpa.vw_daily_performance`
WHERE date BETWEEN DATE '2026-10-01' AND DATE '2026-10-31'
GROUP BY brand_id, brand_name ORDER BY google_ads_spend DESC;
