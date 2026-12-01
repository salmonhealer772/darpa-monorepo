CREATE TABLE IF NOT EXISTS `{target}` (
  transaction_id STRING, purchase_date DATE, ga4_property_ids ARRAY<STRING>,
  ga4_sources ARRAY<STRING>, campaign_id STRING, campaign_name STRING,
  ga4_purchase_revenue_usd NUMERIC, booking_number STRING, client_ids ARRAY<STRING>,
  guest_names ARRAY<STRING>, activities ARRAY<STRING>, tour_dates ARRAY<DATE>,
  attribution_status STRING, revenue_conflict BOOL
) PARTITION BY purchase_date CLUSTER BY attribution_status, campaign_id, transaction_id;

BEGIN TRANSACTION;
ASSERT NOT EXISTS (SELECT 1 FROM `{coverage}` WHERE checked_at >= @run_at)
  AS 'A newer execution already published. Retry with fresh inputs.';

CREATE TEMP TABLE windows AS
SELECT JSON_VALUE(w,'$.pid') pid, DATE(JSON_VALUE(w,'$.start')) start_date
FROM UNNEST(JSON_QUERY_ARRAY(@windows)) w;

DELETE FROM `{evidence}` e WHERE EXISTS (
  SELECT 1 FROM windows WHERE pid=e.property_id AND e.purchase_date BETWEEN start_date AND @today
);
INSERT INTO `{evidence}` SELECT DISTINCT * FROM `{stage}`;

CREATE TEMP TABLE attribution AS
WITH purchases AS (
  SELECT DISTINCT * FROM `{evidence}`
  QUALIFY evidence_source='ga4_report' OR COUNTIF(evidence_source='ga4_report')
    OVER(PARTITION BY property_id, transaction_id, purchase_date)=0
), campaign AS (
  SELECT CAST(campaign_id AS STRING) campaign_id,
    ARRAY_AGG(campaign_name IGNORE NULLS ORDER BY segments_date DESC,last_seen_at DESC,campaign_name LIMIT 1)[SAFE_OFFSET(0)] campaign_name
  FROM `{ads}.campaign` WHERE CAST(customer_id AS STRING)=@account GROUP BY 1
), matched AS (
  SELECT p.*,IF(LOWER(TRIM(source_medium))='google / cpc',c.campaign_id,NULL) verified_id
  FROM purchases p LEFT JOIN campaign c USING(campaign_id)
), transactions AS (
  SELECT transaction_id,MIN(purchase_date) purchase_date,
    ARRAY_AGG(DISTINCT property_id ORDER BY property_id) ga4_property_ids,
    ARRAY_AGG(DISTINCT evidence_source ORDER BY evidence_source) ga4_sources,
    IF(COUNT(DISTINCT verified_id)=1 AND COUNTIF(verified_id IS NULL)=0,MIN(verified_id),NULL) campaign_id,
    COUNT(DISTINCT verified_id)>1 OR (COUNT(verified_id)>0 AND COUNTIF(verified_id IS NULL)>0) conflict,
    IF(COUNT(DISTINCT revenue_usd)=1,MAX(revenue_usd),NULL) ga4_purchase_revenue_usd,
    COUNT(DISTINCT revenue_usd)>1 revenue_conflict
  FROM matched GROUP BY transaction_id
  HAVING COUNTIF(LOWER(TRIM(source_medium))='google / cpc')>0
), bookings AS (
  SELECT TRIM(CAST(booking_number AS STRING)) booking_number,
    ARRAY_AGG(DISTINCT CAST(client_id AS STRING) IGNORE NULLS ORDER BY CAST(client_id AS STRING)) client_ids,
    ARRAY_AGG(DISTINCT guest IGNORE NULLS ORDER BY guest) guest_names,
    ARRAY_AGG(DISTINCT activity_name IGNORE NULLS ORDER BY activity_name) activities,
    ARRAY_AGG(DISTINCT date IGNORE NULLS ORDER BY date) tour_dates
  FROM (SELECT booking_number,client_id,activity_name,date,
          NULLIF(TRIM(CONCAT(IFNULL(guest_first_name,''),' ',IFNULL(guest_last_name,''))),'') guest
        FROM `{ns}.daily_clientco`)
  GROUP BY booking_number
)
SELECT t.transaction_id,t.purchase_date,t.ga4_property_ids,t.ga4_sources,t.campaign_id,
       c.campaign_name,t.ga4_purchase_revenue_usd,b.booking_number,b.client_ids,b.guest_names,
       b.activities,b.tour_dates,
       CASE WHEN conflict THEN 'conflicting_campaign_evidence'
            WHEN t.campaign_id IS NULL THEN 'campaign_unresolved'
            WHEN b.booking_number IS NULL THEN 'awaiting_clientco_booking'
            ELSE 'attributed' END attribution_status, t.revenue_conflict
FROM transactions t LEFT JOIN campaign c USING(campaign_id)
LEFT JOIN bookings b ON t.transaction_id=b.booking_number;

ASSERT (SELECT COUNT(*)=COUNT(DISTINCT transaction_id) FROM attribution)
  AS 'Duplicate booking attribution would be published';
-- One transaction publishes a complete read snapshot, including late clientco matches.
DELETE FROM `{target}` WHERE TRUE;
INSERT INTO `{target}` SELECT * FROM attribution;

MERGE `{coverage}` c USING windows w ON w.pid=c.property_id
WHEN MATCHED THEN UPDATE SET first_checked=LEAST(c.first_checked,w.start_date),
  through_date=@today,checked_at=@run_at
WHEN NOT MATCHED THEN INSERT(property_id,first_checked,through_date,checked_at)
  VALUES(w.pid,w.start_date,@today,@run_at);
COMMIT TRANSACTION;
SELECT attribution_status, COUNT(*) transactions, SUM(ga4_purchase_revenue_usd) purchase_usd
FROM attribution GROUP BY attribution_status;
