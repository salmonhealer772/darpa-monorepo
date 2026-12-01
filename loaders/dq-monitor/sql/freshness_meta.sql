-- freshness.meta — data age of darpa.daily_meta.
-- SEASONALITY: Meta spend is $0 for clientco Nov-Mar (winter). A stale Meta table in that window is
-- EXPECTED, so the check reports INFO (not FAIL) and the runner tags it with known-issue
-- WINTER_META_ZERO. In-season (Apr-Oct) expect <= 1 day, tolerate 3, FAIL beyond that.
WITH m AS (
  SELECT MAX(date) AS max_date, COUNT(*) AS n_rows
  FROM `darpa-pipeline.darpa.daily_meta`
),
t AS (
  SELECT DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles') AS today
),
c AS (
  SELECT m.max_date, m.n_rows,
         DATE_DIFF(t.today, m.max_date, DAY) AS age_days,
         EXTRACT(MONTH FROM t.today) AS mo
  FROM m CROSS JOIN t
)
SELECT
  CASE WHEN c.mo IN (11, 12, 1, 2, 3) THEN 'INFO'
       WHEN c.age_days <= 1 THEN 'PASS'
       WHEN c.age_days <= 3 THEN 'WARN'
       ELSE 'FAIL' END AS status,
  CAST(c.age_days AS FLOAT64) AS value,
  FORMAT('max(date)=%s age=%d day(s) rows=%d; %s',
         CAST(c.max_date AS STRING), c.age_days, c.n_rows,
         CASE WHEN c.mo IN (11, 12, 1, 2, 3)
              THEN 'winter window (Nov-Mar): stale Meta spend is expected, NOT a failure'
              ELSE 'in-season (Apr-Oct): expect <= 1 day' END) AS detail
FROM c;
