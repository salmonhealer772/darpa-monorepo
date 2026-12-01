-- uniqueness.ga4 — duplicate rows on the natural key (date, property_id, brand, channel).
-- Expect 0. Any duplicate is WARN (reported, not failed) so the signal stays honest without
-- masking a real problem.
WITH d AS (
  SELECT COUNT(*) AS n_rows,
         COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(date, property_id, brand, channel))) AS dup_rows
  FROM `darpa-pipeline.darpa.daily_ga4`
)
SELECT
  CASE WHEN d.dup_rows = 0 THEN 'PASS' ELSE 'WARN' END AS status,
  CAST(d.dup_rows AS FLOAT64) AS value,
  FORMAT('duplicate rows on key(date,property_id,brand,channel)=%d of %d (%.2f%%)',
         d.dup_rows, d.n_rows, SAFE_DIVIDE(d.dup_rows, d.n_rows) * 100) AS detail
FROM d;
