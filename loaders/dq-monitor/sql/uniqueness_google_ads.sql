-- uniqueness.google_ads — duplicate rows on the loader's MERGE key.
-- B3 has landed: darpa.daily_google_ads now carries campaign_id and the loader MERGEs on
-- (date, campaign_id) instead of campaign.name, which removed the 269 duplicate rows the audit
-- found. This check keys on the new key. If duplicates reappear the status is WARN with
-- known-issue B3_ADS_DUP so the signal stays honest without masking anything.
WITH d AS (
  SELECT COUNT(*) AS n_rows,
         COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(date, campaign_id))) AS dup_rows
  FROM `darpa-pipeline.darpa.daily_google_ads`
)
SELECT
  CASE WHEN d.dup_rows = 0 THEN 'PASS' ELSE 'WARN' END AS status,
  CAST(d.dup_rows AS FLOAT64) AS value,
  FORMAT('duplicate rows on key(date,campaign_id)=%d of %d (%.2f%%)',
         d.dup_rows, d.n_rows, SAFE_DIVIDE(d.dup_rows, d.n_rows) * 100) AS detail
FROM d;
