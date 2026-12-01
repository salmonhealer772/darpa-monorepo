-- completeness.zero_days — "a day vanished": inside the 14-day range each table actually covers
-- (ending at that table's own MAX(date)), every day must have at least one row. A zero-row day
-- inside the covered range is a hole in the series, not a slow day.
-- Self-relative on purpose: a table that is legitimately stale (Meta in winter) is judged only
-- within its own coverage, so winter $0 does not masquerade as a missing day here - freshness owns
-- that question. The spine is clamped to each table's own MIN(date) too: a table younger than 14
-- days (daily_clientco starts 2026-11-13) must not be charged for days before it existed.
WITH src AS (
  SELECT 'darpa.daily_ga4' AS tbl, date FROM `darpa-pipeline.darpa.daily_ga4`
  UNION ALL SELECT 'darpa.daily_google_ads', date FROM `darpa-pipeline.darpa.daily_google_ads`
  UNION ALL SELECT 'darpa.daily_meta', date FROM `darpa-pipeline.darpa.daily_meta`
  UNION ALL SELECT 'darpa.daily_clientco', date FROM `darpa-pipeline.darpa.daily_clientco`
),
cnt AS (
  SELECT tbl, date, COUNT(*) AS n FROM src GROUP BY tbl, date
),
mx AS (
  SELECT tbl, MAX(date) AS max_date, MIN(date) AS min_date FROM cnt GROUP BY tbl
),
spine AS (
  SELECT mx.tbl, d
  FROM mx
  CROSS JOIN UNNEST(GENERATE_DATE_ARRAY(
    GREATEST(DATE_SUB(mx.max_date, INTERVAL 13 DAY), mx.min_date), mx.max_date)) AS d
),
z AS (
  SELECT sp.tbl, sp.d, IFNULL(c.n, 0) AS n
  FROM spine sp
  LEFT JOIN cnt c ON c.tbl = sp.tbl AND c.date = sp.d
),
agg AS (
  SELECT tbl, COUNTIF(n = 0) AS zero_days, MIN(n) AS min_rows FROM z GROUP BY tbl
)
SELECT
  CASE WHEN SUM(zero_days) = 0 THEN 'PASS' ELSE 'FAIL' END AS status,
  CAST(SUM(zero_days) AS FLOAT64) AS value,
  STRING_AGG(FORMAT('%s(zero_days_in_14d=%d,min_rows_per_day=%d)', tbl, zero_days, min_rows),
             '; ' ORDER BY tbl) AS detail
FROM agg;
