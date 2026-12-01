-- heartbeat.clientco — "the loader exited 0 but wrote nothing" detector for the bookings ledger,
-- measured on the DATA, not on the job: rows the clientco loader has actually landed for today's PT
-- date. Zero rows after 06:00 PT is the exact silent failure that ran 49 days unnoticed on the
-- Meta pipe (FAIL is critical); before 06:00 PT a missing row is only WARN (too early to expect it).
WITH t AS (
  SELECT DATE(CURRENT_TIMESTAMP(), 'America/Los_Angeles') AS today,
         EXTRACT(HOUR FROM CURRENT_DATETIME('America/Los_Angeles')) AS hour_pt
),
s AS (
  SELECT COUNTIF(z.date = t.today) AS rows_today,
         MAX(z.date) AS max_date
  FROM `darpa-pipeline.darpa.daily_clientco` z CROSS JOIN t
)
SELECT
  CASE WHEN s.rows_today > 0 THEN 'PASS'
       WHEN t.hour_pt < 6 THEN 'WARN'
       ELSE 'FAIL' END AS status,
  CAST(s.rows_today AS FLOAT64) AS value,
  FORMAT('rows_written_for_today=%d hour_pt=%d max(date)=%s',
         s.rows_today, t.hour_pt, CAST(s.max_date AS STRING)) AS detail
FROM s CROSS JOIN t;
