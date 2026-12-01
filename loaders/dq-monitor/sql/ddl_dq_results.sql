-- DARPA DQ monitor: results table (one row per check per run)
CREATE TABLE IF NOT EXISTS `darpa-pipeline.darpa_ops.dq_results` (
  run_id      STRING    NOT NULL,
  run_ts      TIMESTAMP NOT NULL,
  check_name  STRING    NOT NULL,
  check_type  STRING,              -- freshness | uniqueness | completeness | heartbeat | schema | liveness
  table_name  STRING,
  status      STRING,              -- PASS | WARN | FAIL | INFO | ERROR
  value       FLOAT64,
  detail      STRING,
  known_issue STRING               -- non-empty when a known, already-owned defect explains the status
)
PARTITION BY DATE(run_ts)
CLUSTER BY check_name;
