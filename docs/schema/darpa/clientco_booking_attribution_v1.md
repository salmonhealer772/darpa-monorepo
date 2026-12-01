# clientco_booking_attribution_v1

## Description

<details>
<summary><strong>Table Definition</strong></summary>

```sql
WITH purchases AS (
SELECT 'REDACTED' property, event_date, ecommerce.transaction_id tx, ecommerce.purchase_revenue_in_usd revenue, session_traffic_source_last_click.google_ads_campaign.customer_id acct,session_traffic_source_last_click.google_ads_campaign.campaign_id campaign,session_traffic_source_last_click.google_ads_campaign.campaign_name name,collected_traffic_source.gclid gclid,session_traffic_source_last_click.cross_channel_campaign.source src,session_traffic_source_last_click.cross_channel_campaign.medium med FROM `darpa-pipeline.analytics_REDACTED.events_*` WHERE _TABLE_SUFFIX BETWEEN '20261117' AND FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE('America/Los_Angeles'), INTERVAL 1 DAY)) AND event_name='purchase'
UNION ALL
SELECT 'REDACTED' property, event_date, ecommerce.transaction_id tx, ecommerce.purchase_revenue_in_usd revenue, session_traffic_source_last_click.google_ads_campaign.customer_id acct,session_traffic_source_last_click.google_ads_campaign.campaign_id campaign,session_traffic_source_last_click.google_ads_campaign.campaign_name name,collected_traffic_source.gclid gclid,session_traffic_source_last_click.cross_channel_campaign.source src,session_traffic_source_last_click.cross_channel_campaign.medium med FROM `darpa-pipeline.analytics_REDACTED.events_*` WHERE _TABLE_SUFFIX BETWEEN '20261117' AND FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE('America/Los_Angeles'), INTERVAL 1 DAY)) AND event_name='purchase'
UNION ALL
SELECT 'REDACTED' property, event_date, ecommerce.transaction_id tx, ecommerce.purchase_revenue_in_usd revenue, session_traffic_source_last_click.google_ads_campaign.customer_id acct,session_traffic_source_last_click.google_ads_campaign.campaign_id campaign,session_traffic_source_last_click.google_ads_campaign.campaign_name name,collected_traffic_source.gclid gclid,session_traffic_source_last_click.cross_channel_campaign.source src,session_traffic_source_last_click.cross_channel_campaign.medium med FROM `darpa-pipeline.analytics_REDACTED.events_*` WHERE _TABLE_SUFFIX BETWEEN '20261117' AND FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE('America/Los_Angeles'), INTERVAL 1 DAY)) AND event_name='purchase'
UNION ALL
SELECT 'REDACTED' property, event_date, ecommerce.transaction_id tx, ecommerce.purchase_revenue_in_usd revenue, session_traffic_source_last_click.google_ads_campaign.customer_id acct,session_traffic_source_last_click.google_ads_campaign.campaign_id campaign,session_traffic_source_last_click.google_ads_campaign.campaign_name name,collected_traffic_source.gclid gclid,session_traffic_source_last_click.cross_channel_campaign.source src,session_traffic_source_last_click.cross_channel_campaign.medium med FROM `darpa-pipeline.analytics_REDACTED.events_*` WHERE _TABLE_SUFFIX BETWEEN '20261117' AND FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE('America/Los_Angeles'), INTERVAL 1 DAY)) AND event_name='purchase'
), booking_rows AS (
 SELECT TRIM(CAST(booking_number AS STRING)) booking_number,email,mobile FROM `darpa-pipeline.darpa.daily_clientco` WHERE NULLIF(TRIM(CAST(booking_number AS STRING)), '') IS NOT NULL
), booking AS (SELECT DISTINCT booking_number FROM booking_rows), booking_keys AS (
 SELECT DISTINCT booking_number,k FROM booking_rows CROSS JOIN UNNEST([IF(REGEXP_CONTAINS(TRIM(email),r'^[^@\s]+@[^@\s]+\.[^@\s]+$'), CONCAT('mail:',LOWER(TRIM(email))), NULL),CASE WHEN REGEXP_CONTAINS(REGEXP_REPLACE(mobile,r'[^0-9]',''),r'^1?[2-9][0-9]{9}$') THEN CONCAT('tel:1',RIGHT(REGEXP_REPLACE(mobile,r'[^0-9]',''),10)) WHEN REGEXP_CONTAINS(TRIM(mobile),r'^\+[2-9][0-9]{7,14}$') THEN CONCAT('tel:',SUBSTR(TRIM(mobile),2)) END]) k WHERE k IS NOT NULL
), leads AS (
 SELECT * FROM `darpa-pipeline.darpa.daily_close_lead` WHERE lead_id IS NOT NULL QUALIFY ROW_NUMBER() OVER(PARTITION BY lead_id ORDER BY date_updated DESC,ingested_at DESC)=1
), opportunities AS (
 SELECT * FROM `darpa-pipeline.darpa.daily_close_opportunity` WHERE opportunity_id IS NOT NULL QUALIFY ROW_NUMBER() OVER(PARTITION BY opportunity_id ORDER BY date_updated DESC,ingested_at DESC)=1
), contact_values AS (
 SELECT lead_id, primary_email email, primary_phone phone FROM leads
 UNION ALL SELECT lead_id,contact_email,contact_phone FROM opportunities
 UNION ALL SELECT lead_id,JSON_VALUE(e,'$.email'),NULL FROM leads CROSS JOIN UNNEST(JSON_QUERY_ARRAY(contacts_json)) c CROSS JOIN UNNEST(JSON_QUERY_ARRAY(c,'$.emails')) e
 UNION ALL SELECT lead_id,NULL,JSON_VALUE(p,'$.phone') FROM leads CROSS JOIN UNNEST(JSON_QUERY_ARRAY(contacts_json)) c CROSS JOIN UNNEST(JSON_QUERY_ARRAY(c,'$.phones')) p
), contact_keys AS (
 SELECT DISTINCT lead_id,k FROM contact_values CROSS JOIN UNNEST([IF(REGEXP_CONTAINS(TRIM(email),r'^[^@\s]+@[^@\s]+\.[^@\s]+$'), CONCAT('mail:',LOWER(TRIM(email))), NULL),CASE WHEN REGEXP_CONTAINS(REGEXP_REPLACE(phone,r'[^0-9]',''),r'^1?[2-9][0-9]{9}$') THEN CONCAT('tel:1',RIGHT(REGEXP_REPLACE(phone,r'[^0-9]',''),10)) WHEN REGEXP_CONTAINS(TRIM(phone),r'^\+[2-9][0-9]{7,14}$') THEN CONCAT('tel:',SUBSTR(TRIM(phone),2)) END]) k WHERE k IS NOT NULL AND lead_id IS NOT NULL
), crm AS (
 SELECT booking_number, COUNT(DISTINCT lead_id) lead_candidates, IF(COUNT(DISTINCT lead_id)=1, MIN(lead_id),NULL) close_lead_id, IF(COUNT(DISTINCT lead_id)=1, MIN(lead_source_channel),NULL) close_source
 FROM booking_keys JOIN contact_keys USING(k) LEFT JOIN leads USING(lead_id) GROUP BY 1
), ads AS (
 SELECT DISTINCT CAST(campaign_id AS STRING) AS campaign_id FROM `darpa-pipeline.google_ads.campaign` WHERE CAST(customer_id AS STRING)='REDACTED'
), evidence AS (
 SELECT tx,MIN(PARSE_DATE('%Y%m%d',event_date)) AS purchase_date,STRING_AGG(DISTINCT property,',' ORDER BY property) AS ga4_properties,
 COUNT(*) AS purchase_events,COUNT(DISTINCT IF(acct='REDACTED',campaign,NULL)) AS candidate_campaigns,
 MIN(IF(acct='REDACTED',campaign,NULL)) AS candidate_id,MIN(IF(acct='REDACTED',name,NULL)) AS campaign_name,
 COUNTIF(acct='REDACTED' AND campaign IS NOT NULL) AS account_campaign_events,
 COUNTIF(acct='REDACTED' OR (LOWER(src)='google' AND LOWER(med) IN ('cpc','ppc','paidsearch'))) AS paid_events,
 IF(COUNT(DISTINCT revenue)=1,MAX(revenue),NULL) AS purchase_revenue_usd
 FROM purchases WHERE NULLIF(TRIM(tx),'') IS NOT NULL AND tx!='(not set)' GROUP BY tx
), classified AS (
 SELECT b.booking_number,e.purchase_date,e.ga4_properties,e.purchase_events,e.purchase_revenue_usd,
 c.close_lead_id,c.close_source,COALESCE(c.lead_candidates,0) AS close_lead_candidates,
 CASE WHEN e.tx IS NULL THEN 'no_matching_purchase' WHEN candidate_campaigns>1 OR (account_campaign_events>0 AND account_campaign_events<purchase_events) THEN 'conflicting_purchase_evidence'
 WHEN a.campaign_id IS NOT NULL THEN 'google_ads_campaign' WHEN paid_events>0 THEN 'google_paid_campaign_unresolved' ELSE 'purchase_without_google_paid_evidence' END AS attribution_status,
 a.campaign_id,e.campaign_name FROM booking b LEFT JOIN evidence e ON b.booking_number=e.tx LEFT JOIN ads a ON e.candidate_id=a.campaign_id LEFT JOIN crm c USING(booking_number)
)
SELECT * EXCEPT(campaign_id,campaign_name), IF(attribution_status='google_ads_campaign',campaign_id,NULL) AS campaign_id, IF(attribution_status='google_ads_campaign',campaign_name,NULL) AS campaign_name FROM classified
```

</details>

## Columns

| Name | Type | Default | Nullable | Children | Parents | Description |
| ---- | ---- | ------- | -------- | -------- | ------- | ----------- |
| booking_number | STRING |  | true |  |  |  |
| purchase_date | DATE |  | true |  |  |  |
| ga4_properties | STRING |  | true |  |  |  |
| purchase_events | INTEGER |  | true |  |  |  |
| purchase_revenue_usd | FLOAT |  | true |  |  |  |
| close_lead_id | STRING |  | true |  |  |  |
| close_source | STRING |  | true |  |  |  |
| close_lead_candidates | INTEGER |  | true |  |  |  |
| attribution_status | STRING |  | true |  |  |  |
| campaign_id | STRING |  | true |  |  |  |
| campaign_name | STRING |  | true |  |  |  |

## Referenced Tables

| Name | Columns | Description | Type |
| ---- | ------- | ------- | ---- |
| [darpa-pipeline.analytics_REDACTED.events_*](darpa-pipeline.analytics_REDACTED.events_*.md) | 0 |  |  |
| [darpa-pipeline.analytics_REDACTED.events_*](darpa-pipeline.analytics_REDACTED.events_*.md) | 0 |  |  |
| [darpa-pipeline.analytics_REDACTED.events_*](darpa-pipeline.analytics_REDACTED.events_*.md) | 0 |  |  |
| [darpa-pipeline.analytics_REDACTED.events_*](darpa-pipeline.analytics_REDACTED.events_*.md) | 0 |  |  |
| [daily_clientco](daily_clientco.md) | 44 |  | TABLE |
| [booking_rows](booking_rows.md) | 0 |  |  |
| [UNNEST](UNNEST.md) | 0 |  |  |
| [daily_close_lead](daily_close_lead.md) | 31 |  | TABLE |
| [daily_close_opportunity](daily_close_opportunity.md) | 43 |  | TABLE |
| [leads](leads.md) | 0 |  |  |
| [opportunities](opportunities.md) | 0 |  |  |
| [contact_values](contact_values.md) | 0 |  |  |
| [booking_keys](booking_keys.md) | 0 |  |  |
| [contact_keys](contact_keys.md) | 0 |  |  |
| [darpa-pipeline.google_ads.campaign](darpa-pipeline.google_ads.campaign.md) | 0 |  |  |
| [booking](booking.md) | 0 |  |  |
| [evidence](evidence.md) | 0 |  |  |
| [ads](ads.md) | 0 |  |  |
| [crm](crm.md) | 0 |  |  |
| [classified](classified.md) | 0 |  |  |

## Relations

![er](clientco_booking_attribution_v1.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
