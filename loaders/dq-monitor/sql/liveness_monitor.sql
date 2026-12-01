-- liveness.monitor — the dead-man's switch. Runs FIRST, before this run's rows are written, so it
-- measures the gap since the previous monitor run. If the monitor itself dies, nobody would
-- otherwise notice: the last rows stay in the table and look healthy forever. The status endpoint
-- also computes staleness, so a dead monitor reports DOWN instead of silently staying "OK".
-- PASS <= 2h (hourly schedule + slack), WARN 2-4h, FAIL > 4h.
WITH prev AS (
  SELECT MAX(run_ts) AS prev_ts, COUNT(*) AS n_prev
  FROM `darpa-pipeline.darpa_ops.dq_results`
  WHERE run_id != @run_id
),
c AS (
  SELECT prev.prev_ts, prev.n_prev,
         TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), prev.prev_ts, MINUTE) / 60.0 AS age_hours
  FROM prev
)
SELECT
  CASE WHEN c.prev_ts IS NULL THEN 'PASS'
       WHEN c.age_hours <= 2 THEN 'PASS'
       WHEN c.age_hours <= 4 THEN 'WARN'
       ELSE 'FAIL' END AS status,
  CAST(ROUND(IFNULL(c.age_hours, 0), 2) AS FLOAT64) AS value,
  FORMAT('previous_monitor_run=%s age_hours=%.2f runs_before=%d (FAIL => the monitor itself stopped: dead-man switch)',
         IFNULL(CAST(c.prev_ts AS STRING), 'none (first run)'),
         IFNULL(c.age_hours, 0), c.n_prev) AS detail
FROM c;
