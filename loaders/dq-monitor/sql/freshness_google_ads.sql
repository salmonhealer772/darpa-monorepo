-- freshness.google_ads — data age of darpa.daily_google_ads. Hourly loader; expect today.
WITH m AS (
  SELECT MAX(date) AS max_date, COUNT(*) AS n_rows
  FROM `darpa-pipeline.darpa.daily_google_ads`
),
t AS (
  SELECT DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles') AS today
),
c AS (
  SELECT m.max_date, m.n_rows,
         DATE_DIFF(t.today, m.max_date, DAY) AS age_days,
         t.today
  FROM m CROSS JOIN t
)
SELECT
  CASE WHEN c.age_days <= 0 THEN 'PASS'
       WHEN c.age_days = 1 THEN 'WARN'
       ELSE 'FAIL' END AS status,
  CAST(c.age_days AS FLOAT64) AS value,
  FORMAT('max(date)=%s age=%d day(s) rows=%d sla=0d today_pt=%s',
         CAST(c.max_date AS STRING), c.age_days, c.n_rows, CAST(c.today AS STRING)) AS detail
FROM c;
