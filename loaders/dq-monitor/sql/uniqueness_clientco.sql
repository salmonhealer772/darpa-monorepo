-- uniqueness.clientco — duplicate rows on (date, activity_id, booking_number), which is both the grain
-- of the bookings ledger and the key the loader MERGEs on. A duplicate means the MERGE re-inserted
-- instead of updating, i.e. booking counts and balances would be double-counted downstream.
-- Expect 0. Any duplicate is WARN (reported, not failed) so the signal stays honest.
WITH d AS (
  SELECT COUNT(*) AS n_rows,
         COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(date, activity_id, booking_number))) AS dup_rows
  FROM `darpa-pipeline.darpa.daily_clientco`
)
SELECT
  CASE WHEN d.dup_rows = 0 THEN 'PASS' ELSE 'WARN' END AS status,
  CAST(d.dup_rows AS FLOAT64) AS value,
  FORMAT('duplicate rows on key(date,activity_id,booking_number)=%d of %d (%.2f%%)',
         d.dup_rows, d.n_rows, SAFE_DIVIDE(d.dup_rows, d.n_rows) * 100) AS detail
FROM d;
