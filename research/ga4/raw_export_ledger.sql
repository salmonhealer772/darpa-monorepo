-- B5c — GA4 gap ledger DDL: raw (analytics_*) vs aggregate (darpa.daily_ga4) coverage per brand.
--
-- Canonical record of WHERE RAW EVENT DATA STARTS vs WHERE AGGREGATE DATA STARTS, so the
-- permanently-lost raw window is explicit instead of guessed at. GA4's native BigQuery export
-- is forward-only: a property's analytics_<id> dataset only holds events from the moment its
-- bigQueryLink was created, while darpa.daily_ga4 reaches back years.
--
-- Seed is performed by ga4/raw_export_ledger.py, which reads every value LIVE
-- (analytics_<id>.__TABLES__, darpa.daily_ga4 MIN(date), Admin API bigQueryLinks createTime)
-- and MERGEs one row per brand. This file is the DDL of record; run the script to seed.
--
-- Scope: creates/updates this ledger only. Never writes to analytics_* or daily_* data.

CREATE TABLE IF NOT EXISTS `darpa-pipeline.darpa._raw_export_ledger` (
  property_id         STRING    OPTIONS(description="GA4 numeric property id"),
  brand               STRING    OPTIONS(description="clientco brand this property reports for"),
  dataset             STRING    OPTIONS(description="Raw GA4 export dataset: analytics_<property_id>"),
  first_expected_date DATE      OPTIONS(description="Pacific date the BigQuery export link was created: earliest raw day possible (forward-only export)"),
  first_present_date  DATE      OPTIONS(description="Earliest events_YYYYMMDD daily table actually present in the raw dataset; NULL if none yet"),
  aggregate_min_date  DATE      OPTIONS(description="MIN(date) for this brand in darpa.daily_ga4 (aggregate layer floor)"),
  link_created_at     TIMESTAMP OPTIONS(description="createTime of the GA4 bigQueryLink (Admin API)"),
  notes               STRING    OPTIONS(description="Permanent raw losses / recoveries / caveats, stated explicitly"),
  recorded_at         TIMESTAMP OPTIONS(description="When this row was recorded by the ledger seed")
)
PARTITION BY DATE(recorded_at)
CLUSTER BY property_id
OPTIONS(description="B5c GA4 gap ledger: raw (analytics_*) vs aggregate (daily_ga4) coverage per brand");

-- Read-back / proof:
-- SELECT * FROM `darpa-pipeline.darpa._raw_export_ledger` ORDER BY property_id;
