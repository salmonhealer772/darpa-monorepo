-- completeness.ga4 — daily volume drop detection using a SAME-WEEKDAY 4-week median baseline.
-- A 3-sigma threshold is useless here (daily GA4 sessions have ~38% CoV; the 3-sigma lower bound
-- is negative), so compare the most recent COMPLETED day (today in PT is partial and excluded)
-- against the median of the same day-of-week over the previous 4 weeks.
-- PASS = ratio >= 0.50, FAIL = ratio < 0.50 (day collapsed), WARN = no usable baseline yet.
WITH daily AS (
  SELECT date, SUM(sessions) AS v
  FROM `darpa-pipeline.darpa.daily_ga4`
  GROUP BY date
),
t AS (
  SELECT DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles') AS today
),
done AS (
  SELECT d.date, d.v FROM daily d CROSS JOIN t WHERE d.date < t.today
),
target AS (
  SELECT date AS d_date, v AS d_val FROM done ORDER BY date DESC LIMIT 1
),
ref AS (
  SELECT dn.v
  FROM done dn CROSS JOIN target tg
  WHERE EXTRACT(DAYOFWEEK FROM dn.date) = EXTRACT(DAYOFWEEK FROM tg.d_date)
    AND dn.date < tg.d_date
    AND dn.date >= DATE_SUB(tg.d_date, INTERVAL 28 DAY)
),
med AS (
  SELECT APPROX_QUANTILES(v, 2)[OFFSET(1)] AS m, COUNT(*) AS n FROM ref
)
SELECT
  CASE WHEN med.m IS NULL OR med.m = 0 THEN 'WARN'
       WHEN SAFE_DIVIDE(target.d_val, med.m) >= 0.5 THEN 'PASS'
       ELSE 'FAIL' END AS status,
  CAST(SAFE_DIVIDE(target.d_val, med.m) AS FLOAT64) AS value,
  FORMAT('day=%s sessions=%d vs same-weekday 4wk median=%d (n=%d) ratio=%.2f',
         CAST(target.d_date AS STRING), target.d_val,
         CAST(IFNULL(med.m, 0) AS INT64), med.n,
         SAFE_DIVIDE(target.d_val, med.m)) AS detail
FROM target CROSS JOIN med;
