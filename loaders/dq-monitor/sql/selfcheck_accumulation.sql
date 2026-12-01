-- selfcheck.accumulation — proves the monitor is actually accumulating runs, rather than being
-- alive once and silent afterwards. Compares distinct hours seen in the last 24h against the hours
-- that SHOULD have been seen since the monitor's first row (capped at 24), so a freshly installed
-- monitor is not punished for having no history yet, while a schedule that quietly stops drifts
-- below expectation and warns.
WITH first AS (
  SELECT MIN(run_ts) AS first_ts FROM `darpa-pipeline.darpa_ops.dq_results`
),
c AS (
  SELECT COUNT(*) AS n_rows,
         COUNT(DISTINCT run_id) AS n_runs,
         COUNT(DISTINCT TIMESTAMP_TRUNC(run_ts, HOUR)) AS n_hours
  FROM `darpa-pipeline.darpa_ops.dq_results`
  WHERE run_ts >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)
),
exp AS (
  SELECT LEAST(24, GREATEST(1, TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), first_ts, HOUR) + 1)) AS expected_hours
  FROM first
)
SELECT
  CASE WHEN c.n_runs = 0 THEN 'WARN'
       WHEN c.n_hours >= exp.expected_hours - 2 THEN 'PASS'
       ELSE 'WARN' END AS status,
  CAST(c.n_hours AS FLOAT64) AS value,
  FORMAT('dq_results last 24h: rows=%d runs=%d distinct_hours=%d expected_hours=%d (hourly schedule)',
         c.n_rows, c.n_runs, c.n_hours, exp.expected_hours) AS detail
FROM c CROSS JOIN exp;
