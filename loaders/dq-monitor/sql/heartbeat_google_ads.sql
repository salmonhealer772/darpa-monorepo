-- heartbeat.google_ads — same data-based write heartbeat for the hourly Ads loader.
WITH t AS (
  SELECT DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles') AS today,
         EXTRACT(HOUR FROM CURRENT_DATETIME('America/Los_Angeles')) AS hour_pt
),
s AS (
  SELECT COUNTIF(g.date = t.today) AS rows_today,
         MAX(g.date) AS max_date
  FROM `darpa-pipeline.darpa.daily_google_ads` g CROSS JOIN t
)
SELECT
  CASE WHEN s.rows_today > 0 THEN 'PASS'
       WHEN t.hour_pt < 6 THEN 'WARN'
       ELSE 'FAIL' END AS status,
  CAST(s.rows_today AS FLOAT64) AS value,
  FORMAT('rows_written_for_today=%d hour_pt=%d max(date)=%s',
         s.rows_today, t.hour_pt, CAST(s.max_date AS STRING)) AS detail
FROM s CROSS JOIN t;
