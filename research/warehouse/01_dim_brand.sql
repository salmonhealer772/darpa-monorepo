CREATE OR REPLACE TABLE `darpa-pipeline.darpa.dim_brand` (
  brand_id INT64
    OPTIONS(description="Surrogate key for the brand. 0 = UNALLOCATED (money/outcome that cannot be attributed to a brand). 1-4 = the four real clientco brands."),
  brand_name STRING
    OPTIONS(description="Canonical brand name. Matches darpa.daily_ga4.brand for the four GA4 properties, and dim_campaign/dim_ga4_property resolve to this name."),
  parent_brand_id INT64
    OPTIONS(description="Parent brand_id. Adventure Co (1) is the parent company of the other three brands. NULL = no parent (UNALLOCATED, and Adventure Co itself)."),
  is_parent BOOL
    OPTIONS(description="TRUE only for Adventure Co (1), the parent company of the other three brands. FALSE for everything else."),
  is_allocated BOOL
    OPTIONS(description="TRUE for the four real brands. FALSE for brand_id 0 (UNALLOCATED). Readers that want brand-level performance should filter is_allocated."),
  business_model STRING
    OPTIONS(description="ECOMMERCE = sells online, so GA4 revenue is meaningful. LEAD_GEN = sells by phone/quote, so GA4 revenue is NOT revenue (clientco). UNALLOCATED = not a brand."),
  brand_description STRING
    OPTIONS(description="One-line plain-English description of the brand.")
)
OPTIONS(
  description="DARPA shared brand dimension. One row per brand plus a brand_id 0 UNALLOCATED member that exists so unattributable spend (currently all of Meta, plus the un-mappable 'clientco Tour Center' Google Ads campaign) is EXPOSED rather than dropped or smeared across real brands. Adventure Co (1) is the parent of clientco (2), Wine Tours (3) and clientco (4). Source of truth for brand_id used by dim_ga4_property, dim_campaign and vw_daily_performance."
);
