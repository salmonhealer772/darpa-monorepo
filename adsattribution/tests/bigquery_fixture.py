"""Print a BigQuery integration test script. Every object it writes is temporary."""
from pathlib import Path

publish = (Path(__file__).resolve().parents[1] / "job/publish.sql").read_text().format(
    evidence="evidence", coverage="coverage", target="target", stage="stage", ns="fixture", ads="fixture")
publish = (publish.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE IF NOT EXISTS")
           .replace("`fixture.campaign`", "campaign")
           .replace("`fixture.daily_clientco`", "bookings_input")
           .replace("CREATE TEMP TABLE windows", "CREATE OR REPLACE TEMP TABLE windows")
           .replace("CREATE TEMP TABLE attribution", "CREATE OR REPLACE TEMP TABLE attribution")
           .replace("@run_at", "run_at").replace("@today", "today").replace("@account", "account")
           .replace("@windows", "windows_json"))
print("""
DECLARE today DATE DEFAULT CURRENT_DATE();
DECLARE run_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP();
DECLARE account STRING DEFAULT 'test-account';
DECLARE windows_json STRING DEFAULT TO_JSON_STRING([STRUCT('test-property' AS pid,today AS start)]);
CREATE TEMP TABLE stage(property_id STRING,purchase_date DATE,transaction_id STRING,
 campaign_id STRING,source_medium STRING,revenue_usd NUMERIC,evidence_source STRING);
INSERT stage VALUES
 ('test-property',today,'late','a','google / cpc',10,'ga4_report'),
 ('test-property',today,'late','a','google / cpc',10,'ga4_report'),
 ('test-property',today,'late','a','google / cpc',10,'ga4_export'),
 ('test-property',today,'conflict','a','google / cpc',20,'ga4_report'),
 ('test-property',today,'conflict','b','google / cpc',20,'ga4_report'),
 ('test-property',today,'unknown','foreign','google / cpc',9,'ga4_report'),
 ('test-property',today,'organic','a','google / organic',100,'ga4_report');
CREATE TEMP TABLE evidence AS SELECT * FROM stage WHERE FALSE;
CREATE TEMP TABLE coverage(property_id STRING,first_checked DATE,through_date DATE,checked_at TIMESTAMP);
CREATE TEMP TABLE campaign AS SELECT id AS campaign_id,id AS campaign_name,
  account AS customer_id,today AS segments_date,run_at AS last_seen_at FROM UNNEST(['a','b']) id;
CREATE TEMP TABLE bookings_input(booking_number STRING,client_id STRING,activity_name STRING,
  date DATE,guest_first_name STRING,guest_last_name STRING);
""")
print(publish)
print("""
ASSERT (SELECT attribution_status='awaiting_clientco_booking' FROM target WHERE transaction_id='late');
ASSERT (SELECT COUNT(*)=3 FROM target);
ASSERT (SELECT attribution_status='conflicting_campaign_evidence' FROM target WHERE transaction_id='conflict');
ASSERT (SELECT attribution_status='campaign_unresolved' FROM target WHERE transaction_id='unknown');
INSERT bookings_input VALUES ('late','client','Kayaking',today,'Sample','Guest'),('late','client','Kayaking',today,'Sample','Guest');
SET run_at=TIMESTAMP_ADD(run_at,INTERVAL 1 SECOND);
""")
print(publish)
print("""
ASSERT (SELECT COUNT(*)=1 AND SUM(ga4_purchase_revenue_usd)=10 FROM target WHERE attribution_status='attributed');
CREATE TEMP TABLE snapshot AS SELECT TO_JSON_STRING(t) serialized FROM target t;
SET run_at=TIMESTAMP_ADD(run_at,INTERVAL 1 SECOND);
""")
print(publish)
print("""
ASSERT (SELECT COUNT(*)=3 FROM target);
ASSERT NOT EXISTS (SELECT TO_JSON_STRING(t) FROM target t EXCEPT DISTINCT SELECT serialized FROM snapshot);
SELECT 'PASS' AS fixture_result;
""")
