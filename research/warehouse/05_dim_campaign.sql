CREATE OR REPLACE TABLE `darpa-pipeline.darpa.dim_campaign` (
  campaign_id STRING
    OPTIONS(description="Google Ads campaign id, as carried in darpa.daily_google_ads.campaign_id (STRING there). This is the join key - NOT the campaign name, which is not stable across renames."),
  campaign_name STRING
    OPTIONS(description="Campaign name as of mapping time, for human readability only. darpa.dim_google_ads_campaign (owned by B3) is the authoritative live name/status source."),
  brand_id INT64
    OPTIONS(description="FK to darpa.dim_brand.brand_id. 0 = UNALLOCATED: the campaign's spend is real but nobody can say which brand it belongs to, so it is exposed as unallocated rather than guessed."),
  confidence STRING
    OPTIONS(description="HIGH = name and historical data both agree. MEDIUM = name is generic/ambiguous but the brand is well supported. LOW = the name points one way and the data leans another; treat as provisional and revisit with the owner."),
  allocation_pct FLOAT64
    OPTIONS(description="Share of the campaign's spend attributed to brand_id, 0..1. Currently 1.0 for every campaign (whole-campaign allocation). Exists so a campaign that genuinely serves two brands can later be split without changing the view grain."),
  mapping_basis STRING
    OPTIONS(description="Why this campaign was assigned to this brand, including the deduplicated 3-year spend evidence used to decide.")
)
OPTIONS(
  description="Google Ads campaign_id -> brand_id map for the 10 campaigns that actually carry spend in darpa.daily_google_ads. Keyed on the stable campaign_id (added by B3), not the campaign name. Conventions: (1) 'clientco Tour Center' is deliberately left at brand_id 0 - a $12k storefront nobody can identify, so it is exposed as unallocated instead of guessed. (2) 'clientco Winery Tour' is LOW confidence: the name says wine, but the historical data leans Adventure Co. (3) Paused legacy campaigns that exist in dim_google_ads_campaign but have no spend rows in daily_google_ads are intentionally NOT mapped here - mapping them would be a guess, and vw_daily_performance routes any unmapped campaign_id to brand_id 0 so it stays visible. Re-run this file after adding a campaign; vw_daily_performance picks it up with no other change."
);
