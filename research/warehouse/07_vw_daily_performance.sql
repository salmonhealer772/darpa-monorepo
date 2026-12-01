CREATE OR REPLACE VIEW `darpa-pipeline.darpa.vw_daily_performance`
OPTIONS(
  description="DARPA unified daily performance view. One row per (date, brand_id) for every calendar day from the earliest date held in any source through today (or the latest source date, whichever is later), across all 5 dim_brand members, so a channel-day with no data appears as an explicit zero with a *_reported flag set FALSE rather than vanishing. COLUMNS: ga4_* = web outcomes (sessions, active users, revenue, key events) from daily_ga4 rolled up from (property, channel) to brand via dim_ga4_property; google_ads_* = paid search spend/impressions/clicks from daily_google_ads mapped campaign_id -> brand_id via dim_campaign; meta_* = Meta spend/impressions/clicks, which sits ENTIRELY at brand_id 0 (UNALLOCATED) because the Meta loader is account-level and cannot be brand-attributed - no split is fabricated; paid_spend_total = google_ads_spend + meta_spend. DEDUPE: daily_google_ads and daily_meta have carried duplicate (date, campaign) and (date, account_id) rows in the past, so both are SELECT DISTINCT-ed on their full row before aggregation; the view is correct whether or not those source dupes exist. Fixing the source dupes is brief B3/B4, not this view. CAVEATS: (1) ga4_active_users is a DAILY UNIQUE, not additive - it is the largest single-channel active-user count for the brand-day (a floor, since a true cross-channel dedupe is not recoverable from aggregate data). Do not SUM it across channels, brands or days. (2) Meta spend stopped landing 2026-09-30, so meta_* is 0 after that date and meta_reported is FALSE - that is a real pipeline gap, not a view bug. (3) brand_id 0 UNALLOCATED is not a brand: filter dim_brand.is_allocated if you want brand-only totals, but do NOT hide it when reporting spend, or unassigned money disappears."
)
AS
WITH bounds AS (
  SELECT
    COALESCE(LEAST(
      (SELECT MIN(date) FROM `darpa-pipeline.darpa.daily_ga4`),
      (SELECT MIN(date) FROM `darpa-pipeline.darpa.daily_google_ads`),
      (SELECT MIN(date) FROM `darpa-pipeline.darpa.daily_meta`)
    ), CURRENT_DATE()) AS start_date,
    COALESCE(GREATEST(
      (SELECT MAX(date) FROM `darpa-pipeline.darpa.daily_ga4`),
      (SELECT MAX(date) FROM `darpa-pipeline.darpa.daily_google_ads`),
      (SELECT MAX(date) FROM `darpa-pipeline.darpa.daily_meta`)
    ), CURRENT_DATE()) AS end_date
),

-- calendar x brand spine: every date x every brand member, so gaps become explicit zeros
spine AS (
  SELECT d AS date, b.brand_id
  FROM bounds
  CROSS JOIN UNNEST(GENERATE_DATE_ARRAY(bounds.start_date, GREATEST(bounds.end_date, CURRENT_DATE()))) AS d
  CROSS JOIN `darpa-pipeline.darpa.dim_brand` AS b
),

-- GA4: dedupe on the full row, then roll (date, property, channel) up to (date, brand)
ga4_dedup AS (
  SELECT DISTINCT date, property_id, channel, sessions, active_users, revenue, key_events
  FROM `darpa-pipeline.darpa.daily_ga4`
),
ga4_daily AS (
  SELECT
    g.date,
    p.brand_id,
    CAST(SUM(g.sessions) AS INT64) AS sessions,
    -- active_users is per-channel and NOT additive; MAX is the largest single-channel
    -- unique for the day, i.e. a floor for the true brand-day unique. Never summed.
    CAST(MAX(g.active_users) AS INT64) AS active_users,
    SUM(g.revenue) AS revenue,
    CAST(SUM(g.key_events) AS INT64) AS key_events
  FROM ga4_dedup AS g
  JOIN `darpa-pipeline.darpa.dim_ga4_property` AS p USING (property_id)
  GROUP BY g.date, p.brand_id
),

-- Google Ads: dedupe on the full row first (source carries historical dupes),
-- then map campaign_id -> brand_id. Unmapped campaign -> brand_id 0, never dropped.
ads_dedup AS (
  SELECT DISTINCT date, campaign_id, campaign, spend, impressions, clicks
  FROM `darpa-pipeline.darpa.daily_google_ads`
),
ads_daily AS (
  SELECT
    a.date,
    COALESCE(m.brand_id, 0) AS brand_id,
    SUM(a.spend) AS spend,
    CAST(SUM(a.impressions) AS INT64) AS impressions,
    CAST(SUM(a.clicks) AS INT64) AS clicks
  FROM ads_dedup AS a
  LEFT JOIN `darpa-pipeline.darpa.dim_campaign` AS m USING (campaign_id)
  GROUP BY a.date, brand_id
),

-- Meta: account-level loader, so it can only ever be UNALLOCATED (brand_id 0).
meta_dedup AS (
  SELECT DISTINCT date, account_id, spend, impressions, clicks
  FROM `darpa-pipeline.darpa.daily_meta`
),
meta_daily AS (
  SELECT
    date,
    0 AS brand_id,
    SUM(spend) AS spend,
    CAST(SUM(impressions) AS INT64) AS impressions,
    CAST(SUM(clicks) AS INT64) AS clicks
  FROM meta_dedup
  GROUP BY date
)

SELECT
  s.date,
  s.brand_id,
  b.brand_name,
  b.parent_brand_id,
  b.business_model,
  COALESCE(g.sessions, 0)                       AS ga4_sessions,
  COALESCE(g.active_users, 0)                   AS ga4_active_users,
  COALESCE(g.revenue, 0)                        AS ga4_revenue,
  COALESCE(g.key_events, 0)                     AS ga4_key_events,
  g.date IS NOT NULL                            AS ga4_reported,
  COALESCE(a.spend, 0)                          AS google_ads_spend,
  COALESCE(a.impressions, 0)                    AS google_ads_impressions,
  COALESCE(a.clicks, 0)                         AS google_ads_clicks,
  a.date IS NOT NULL                            AS google_ads_reported,
  COALESCE(mt.spend, 0)                         AS meta_spend,
  COALESCE(mt.impressions, 0)                   AS meta_impressions,
  COALESCE(mt.clicks, 0)                        AS meta_clicks,
  mt.date IS NOT NULL                           AS meta_reported,
  COALESCE(a.spend, 0) + COALESCE(mt.spend, 0)  AS paid_spend_total
FROM spine AS s
JOIN `darpa-pipeline.darpa.dim_brand` AS b
  ON b.brand_id = s.brand_id
LEFT JOIN ga4_daily AS g
  ON g.date = s.date AND g.brand_id = s.brand_id
LEFT JOIN ads_daily AS a
  ON a.date = s.date AND a.brand_id = s.brand_id
LEFT JOIN meta_daily AS mt
  ON mt.date = s.date AND mt.brand_id = s.brand_id;
