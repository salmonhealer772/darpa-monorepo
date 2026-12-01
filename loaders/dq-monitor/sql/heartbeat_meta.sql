-- heartbeat.meta — write heartbeat for the daily-granularity Meta loader: did the newest date
-- actually receive rows? Winter window -> INFO (no spend by design). Freshness + uniqueness cover
-- the rest of the Meta story.
WITH latest AS (
  SELECT MAX(date) AS max_date
  FROM `darpa-pipeline.darpa.daily_meta`
),
s AS (
  SELECT l.max_date,
         COUNTIF(m.date = l.max_date) AS rows_latest
  FROM `darpa-pipeline.darpa.daily_meta` m
  CROSS JOIN latest l
  GROUP BY l.max_date
),
t AS (
  SELECT EXTRACT(MONTH FROM DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles')) AS mo
)
SELECT
  CASE WHEN t.mo IN (11, 12, 1, 2, 3) THEN 'INFO'
       WHEN s.rows_latest > 0 THEN 'PASS'
       ELSE 'FAIL' END AS status,
  CAST(IFNULL(s.rows_latest, 0) AS FLOAT64) AS value,
  FORMAT('rows_on_latest_date=%d max(date)=%s%s',
         IFNULL(s.rows_latest, 0), IFNULL(CAST(s.max_date AS STRING), 'none'),
         IF(t.mo IN (11, 12, 1, 2, 3), ' [winter window: $0 spend expected]', '')) AS detail
FROM t LEFT JOIN s ON TRUE;
