-- darpa_ops.v_current_status — the single "is the pipeline working" signal that the /status
-- endpoint and any script/human reads. Derived from the newest run in dq_results only.
--
--   DOWN      = no results yet, monitor stale (> 180 min since last run: dead-man switch),
--               a check errored, or a critical freshness/heartbeat check failed
--   DEGRADED  = warnings and/or non-critical failures (known issues land here, with a reason)
--   OK        = everything PASS/INFO
CREATE OR REPLACE VIEW `darpa-pipeline.darpa_ops.v_current_status` AS
WITH last_run AS (
  SELECT MAX(run_ts) AS run_ts
  FROM `darpa-pipeline.darpa_ops.dq_results`
),
cur AS (
  SELECT r.*
  FROM `darpa-pipeline.darpa_ops.dq_results` r
  JOIN last_run l ON r.run_ts = l.run_ts
),
agg AS (
  SELECT
    (SELECT run_ts FROM last_run) AS run_ts,
    TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), (SELECT run_ts FROM last_run), MINUTE) AS age_minutes,
    COUNTIF(status = 'FAIL') AS n_fail,
    COUNTIF(status = 'WARN') AS n_warn,
    COUNTIF(status = 'PASS') AS n_pass,
    COUNTIF(status = 'INFO') AS n_info,
    COUNTIF(status = 'ERROR') AS n_error,
    COUNTIF(status = 'FAIL' AND check_type IN ('freshness', 'heartbeat')) AS n_critical_fail,
    ARRAY_AGG(STRUCT(check_name, check_type, table_name, status, value, detail, known_issue)
              ORDER BY check_name) AS checks
  FROM cur
)
SELECT
  agg.run_ts,
  agg.age_minutes,
  agg.n_fail,
  agg.n_warn,
  agg.n_pass,
  agg.n_info,
  agg.n_error,
  agg.n_critical_fail,
  CASE
    WHEN agg.run_ts IS NULL THEN 'DOWN'
    WHEN agg.age_minutes > 180 THEN 'DOWN'
    WHEN agg.n_error > 0 THEN 'DOWN'
    WHEN agg.n_critical_fail > 0 THEN 'DOWN'
    WHEN agg.n_fail > 0 THEN 'DEGRADED'
    WHEN agg.n_warn > 0 THEN 'DEGRADED'
    ELSE 'OK'
  END AS status,
  CASE
    WHEN agg.run_ts IS NULL THEN 'no dq_results rows yet: the monitor has never run'
    WHEN agg.age_minutes > 180 THEN
      FORMAT('monitor stale: last run %d min ago (dead-man switch trips at 180 min)', agg.age_minutes)
    WHEN agg.n_error > 0 THEN 'a check raised an error, so this run is incomplete'
    WHEN agg.n_critical_fail > 0 THEN 'critical freshness/heartbeat check failed: the pipeline is not delivering data'
    WHEN agg.n_fail > 0 THEN 'a non-critical check failed (volume/dedup/schema)'
    WHEN agg.n_warn > 0 THEN 'warnings only (known issues included - see checks[].known_issue)'
    ELSE 'all checks pass'
  END AS reason,
  COALESCE(
    agg.checks,
    ARRAY<STRUCT<check_name STRING, check_type STRING, table_name STRING,
                 status STRING, value FLOAT64, detail STRING, known_issue STRING>>[]
  ) AS checks
FROM agg;
