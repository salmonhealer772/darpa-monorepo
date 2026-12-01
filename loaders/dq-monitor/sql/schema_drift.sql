-- schema.drift — column-set drift on the four warehouse tables the monitor reads.
-- FAIL if any expected column disappeared or an unexpected column appeared (a loader change that
-- silently renamed a column is a break, not a nuance).
WITH expected AS (
  SELECT 'daily_ga4' AS tbl,
         ['date','property_id','brand','channel','sessions','active_users','revenue','key_events',
          'data_quality'] AS cols
  -- campaign_id added by B3 (Ads MERGE now keys on it instead of campaign.name)
  UNION ALL SELECT 'daily_google_ads',
         ['date','campaign','status','spend','impressions','clicks','campaign_id','data_quality']
  UNION ALL SELECT 'daily_meta',
         ['date','spend','impressions','clicks','account_id','data_quality']
  -- bookings ledger (clientco), 42 columns in physical order; data_quality added 2026-11-21
  UNION ALL SELECT 'daily_clientco',
         ['date','activity_id','booking_number','activity_name','availability','capacity',
          'guide_count','guides_json','booking_attribute_id','group_name',
          'supplier_confirmation_number','voucher_id','has_signed_waiver','activity_time',
          'activity_type_id','notes','client_id','guest_first_name','guest_last_name','mobile',
          'email','outstanding_balance','has_outstanding_balance','balance','balance_formatted',
          'seniors','adults','students','children','infants','passenger_count',
          'passengers_as_string','checked_in_status','pickup_location','pickup_time',
          'pickup_location_time','dropoff_location','dropoff_time','dropoff_location_time',
          'airlines','ingested_at','data_quality']
),
actual AS (
  SELECT table_name AS tbl, ARRAY_AGG(column_name ORDER BY ordinal_position) AS cols
  FROM `darpa-pipeline.darpa.INFORMATION_SCHEMA.COLUMNS`
  WHERE table_name IN ('daily_ga4','daily_google_ads','daily_meta','daily_clientco')
  GROUP BY table_name
),
cmp AS (
  SELECT
    e.tbl,
    (SELECT COUNT(*) FROM UNNEST(e.cols) c
      WHERE c NOT IN (SELECT x FROM UNNEST(IFNULL(a.cols, ARRAY<STRING>[])) x)) AS missing,
    (SELECT COUNT(*) FROM UNNEST(IFNULL(a.cols, ARRAY<STRING>[])) c
      WHERE c NOT IN (SELECT x FROM UNNEST(e.cols) x)) AS extra
  FROM expected e
  LEFT JOIN actual a USING (tbl)
)
SELECT
  CASE WHEN SUM(missing) + SUM(extra) = 0 THEN 'PASS' ELSE 'FAIL' END AS status,
  CAST(SUM(missing) + SUM(extra) AS FLOAT64) AS value,
  STRING_AGG(FORMAT('%s(missing=%d,extra=%d)', tbl, missing, extra), '; ' ORDER BY tbl) AS detail
FROM cmp;
