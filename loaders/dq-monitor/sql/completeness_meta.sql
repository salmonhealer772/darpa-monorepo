-- completeness.meta — daily spend-volume drop detection, same-weekday 4-week median baseline.
-- Winter (Nov-Mar) has $0 spend by design, so the check is INFO in that window (known-issue
-- WINTER_META_ZERO) rather than FAIL; in-season it behaves like the other volume checks.
WITH daily AS (
  SELECT date, SUM(spend) AS v
  FROM `darpa-pipeline.darpa.daily_meta`
  GROUP BY date
),
t AS (
  SELECT DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles') AS today,
         EXTRACT(MONTH FROM DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles')) AS mo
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
  CASE WHEN t.mo IN (11, 12, 1, 2, 3) THEN 'INFO'
       WHEN med.m IS NULL OR med.m = 0 THEN 'WARN'
       WHEN SAFE_DIVIDE(target.d_val, med.m) >= 0.5 THEN 'PASS'
       ELSE 'FAIL' END AS status,
  CAST(SAFE_DIVIDE(target.d_val, med.m) AS FLOAT64) AS value,
  FORMAT('day=%s spend=%.2f vs same-weekday 4wk median=%.2f (n=%d) ratio=%.2f%s',
         CAST(target.d_date AS STRING), target.d_val, IFNULL(med.m, 0), med.n,
         SAFE_DIVIDE(target.d_val, med.m),
         IF(t.mo IN (11, 12, 1, 2, 3), ' [winter window: $0 spend expected]', '')) AS detail
FROM target CROSS JOIN med CROSS JOIN t;
