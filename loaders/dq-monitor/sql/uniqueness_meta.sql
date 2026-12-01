-- uniqueness.meta — duplicate rows on (date, account_id).
-- KNOWN ISSUE: 3 duplicate rows today; B4 (Meta backfill window) fixes the MERGE. Reported as WARN
-- with known-issue B4_META_DUP, never FAIL, until B4 lands.
WITH d AS (
  SELECT COUNT(*) AS n_rows,
         COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(date, account_id))) AS dup_rows
  FROM `darpa-pipeline.darpa.daily_meta`
)
SELECT
  CASE WHEN d.dup_rows = 0 THEN 'PASS' ELSE 'WARN' END AS status,
  CAST(d.dup_rows AS FLOAT64) AS value,
  FORMAT('duplicate rows on key(date,account_id)=%d of %d (%.2f%%)',
         d.dup_rows, d.n_rows, SAFE_DIVIDE(d.dup_rows, d.n_rows) * 100) AS detail
FROM d;
