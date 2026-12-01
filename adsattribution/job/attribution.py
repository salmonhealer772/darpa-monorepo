"""Load GA4 purchase evidence and publish clientco booking attribution atomically."""
import argparse
import calendar
import json
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.cloud import bigquery
from google.oauth2 import service_account
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

NAME = "clientco_booking_google_ads_attribution"
FIELDS = "property_id:STRING,purchase_date:DATE,transaction_id:STRING,campaign_id:STRING,source_medium:STRING,revenue_usd:NUMERIC,evidence_source:STRING"
SCHEMA = [bigquery.SchemaField(*field.split(":")) for field in FIELDS.split(",")]
# Earliest date accepted by the Analytics reporting service. Discovery determines
# the actual first purchase date separately for each registered GA4 property.
REPORTING_FLOOR = "2015-08-14"
DIMS = ["date", "transactionId", "sessionCampaignId", "sessionSourceMedium"]


def month_ranges(start, end):
    while start <= end:
        stop = min(end, start.replace(day=calendar.monthrange(start.year, start.month)[1]))
        yield start, stop
        start = stop + timedelta(days=1)


def report(session, pid, payload):
    response = session.post(
        f"https://analyticsdata.googleapis.com/v1beta/properties/{pid}:runReport",
        json=payload, timeout=120,
    )
    if not response.ok:
        raise RuntimeError(f"GA4 property {pid}: {response.status_code} {response.text[:900]}")
    data = response.json()
    metadata = data.get("metadata", {})
    if metadata.get("dataLossFromOtherRow") or metadata.get("samplingMetadatas"):
        raise RuntimeError(f"Incomplete GA4 report for {pid}. Reduce the requested report interval.")
    return data


def first_purchase(session, pid, end):
    data = report(session, pid, {
        "dateRanges": [{"startDate": REPORTING_FLOOR, "endDate": str(end)}],
        "dimensions": [{"name": "date"}], "metrics": [{"name": "ecommercePurchases"}],
        "orderBys": [{"dimension": {"dimensionName": "date"}}], "limit": 1,
    })
    rows = data.get("rows", [])
    return date.fromisoformat(rows[0]["dimensionValues"][0]["value"]) if rows else end


def report_rows(session, pid, start, end):
    payload = {
        "dateRanges": [{"startDate": str(start), "endDate": str(end)}],
        "currencyCode": "USD",
        "dimensions": [{"name": dim} for dim in DIMS],
        "metrics": [{"name": "purchaseRevenue"}, {"name": "ecommercePurchases"}],
        "orderBys": [{"dimension": {"dimensionName": dim}} for dim in DIMS],
        "limit": 10000,
    }
    offset = 0
    expected = None
    while True:
        data = report(session, pid, dict(payload, offset=offset))
        total = data.get("rowCount", 0)
        if expected is not None and total != expected:
            raise RuntimeError(f"GA4 changed during pagination for {pid}")
        expected = total
        rows = data.get("rows", [])
        for row in rows:
            day, tx, cid, source = [d["value"] for d in row["dimensionValues"]]
            revenue, purchases = [m["value"] for m in row["metricValues"]]
            if int(purchases) and tx.strip() not in ("", "(not set)", "(other)"):
                yield dict(property_id=pid, purchase_date=str(date.fromisoformat(day)),
                           transaction_id=tx.strip(), campaign_id=cid, source_medium=source,
                           revenue_usd=revenue, evidence_source="ga4_report")
        offset += len(rows)
        if offset == total:
            return
        if not rows or offset > total:
            raise RuntimeError(f"Incomplete GA4 pagination for {pid}")


def clientco_booking_google_ads_attribution(backfill=False):
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    dataset = os.environ["BQ_DATASET"]
    ads_dataset = os.environ["ADS_DATASET"]
    account = os.environ["ADS_CUSTOMER_ID"]
    if not re.fullmatch(r"[a-z0-9-]+", project) or not all(
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) for value in (dataset, ads_dataset)
    ) or not account.isdigit():
        raise ValueError("Invalid project, dataset or Ads account configuration")
    ns = f"{project}.{dataset}"
    bq = bigquery.Client(project=project, location=os.environ["BQ_LOCATION"])
    run_at = datetime.now(timezone.utc)
    today = run_at.astimezone(ZoneInfo(os.environ["REPORT_TIMEZONE"])).date()
    overlap = int(os.environ.get("LOOKBACK_DAYS", "7"))
    if overlap < 1:
        raise ValueError("LOOKBACK_DAYS must be positive")
    def sql(statement, params=()):
        cfg = bigquery.QueryJobConfig(query_parameters=list(params))
        return list(bq.query(statement, job_config=cfg).result())

    checkpoint = f"{ns}.{NAME}_coverage"
    evidence = f"{ns}.{NAME}_purchase_evidence"
    schema_sql = ", ".join(f"{f.name} {f.field_type}" for f in SCHEMA)
    sql(f"CREATE TABLE IF NOT EXISTS `{evidence}` ({schema_sql}) PARTITION BY purchase_date CLUSTER BY transaction_id")
    sql(f"CREATE TABLE IF NOT EXISTS `{checkpoint}` (property_id STRING, first_checked DATE, through_date DATE, checked_at TIMESTAMP)")
    props = sql(f"""SELECT DISTINCT CAST(p.property_id AS STRING) property_id, c.through_date
                    FROM `{ns}.dim_ga4_property` p LEFT JOIN `{checkpoint}` c
                    ON CAST(p.property_id AS STRING)=c.property_id""")
    if not props:
        raise ValueError("No configured GA4 properties")
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GA4_CREDENTIAL_FILE"], scopes=["https://www.googleapis.com/auth/analytics.readonly"])
    session = AuthorizedSession(creds)
    session.mount("https://", HTTPAdapter(max_retries=Retry(
        total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504), allowed_methods={"POST"})))
    stage = f"{ns}.{NAME}_stage_{uuid.uuid4().hex}"
    table = bigquery.Table(stage, schema=SCHEMA)
    table.expires = run_at + timedelta(days=2)
    bq.create_table(table)
    windows = []
    raw_selects = []
    try:
        for prop in props:
            pid = prop.property_id
            if not pid or not pid.isdigit():
                raise ValueError("Invalid property ID in dim_ga4_property")
            full = backfill or prop.through_date is None
            start = first_purchase(session, pid, today) if full else min(today, prop.through_date) - timedelta(days=overlap)
            # Inspect actual raw coverage, including dates earlier than the reporting API.
            tables = sql(f"""SELECT table_name FROM `{project}.region-{bq.location.lower()}.INFORMATION_SCHEMA.TABLES`
                             WHERE table_schema='analytics_{pid}' AND REGEXP_CONTAINS(table_name,r'^events_(intraday_)?[0-9]{{8}}$')""")
            available = {r.table_name for r in tables}
            if full and available:
                start = min(start, min(date.fromisoformat(t[-8:]) for t in available))
            windows.append(dict(pid=pid, start=str(start)))
            print(f"property={pid} checking={start}..{today}", flush=True)
            for lo, hi in month_ranges(start, today):
                rows = list(report_rows(session, pid, lo, hi))
                if rows:
                    bq.load_table_from_json(rows, stage, job_config=bigquery.LoadJobConfig(schema=SCHEMA)).result()
            # Prefer finalized daily shards. Intraday supplies provisional dates.
            for prefix in ("events_", "events_intraday_"):
                days = sorted({t[-8:] for t in available if t == prefix+t[-8:]
                               and start <= date.fromisoformat(t[-8:]) <= today
                               and (prefix == "events_" or "events_"+t[-8:] not in available)})
                if not days:
                    continue
                # Numeric suffix makes the daily wildcard exclude intraday tables.
                for year in sorted({d[:4] for d in days}):
                    tail = ",".join(repr(d[4:]) for d in days if d.startswith(year))
                    raw_selects.append(f"""SELECT '{pid}' property_id,PARSE_DATE('%Y%m%d',event_date) purchase_date,
                      TRIM(ecommerce.transaction_id) transaction_id,
                      session_traffic_source_last_click.google_ads_campaign.campaign_id campaign_id,
                      IF(session_traffic_source_last_click.google_ads_campaign.customer_id=@account,
                        'google / cpc','') source_medium,
                      SAFE_CAST(ecommerce.purchase_revenue_in_usd AS NUMERIC) revenue_usd,
                      'ga4_export' evidence_source
                      FROM `{project}.analytics_{pid}.{prefix}{year}*` WHERE _TABLE_SUFFIX IN ({tail})
                      AND event_name='purchase' AND TRIM(ecommerce.transaction_id) NOT IN ('','(not set)','(other)')""")
        params = [bigquery.ScalarQueryParameter("account", "STRING", account),
                  bigquery.ScalarQueryParameter("run_at", "TIMESTAMP", run_at),
                  bigquery.ScalarQueryParameter("today", "DATE", today),
                  bigquery.ScalarQueryParameter("windows", "STRING", json.dumps(windows))]
        if raw_selects:
            sql(f"INSERT INTO `{stage}` SELECT DISTINCT * FROM ("+" UNION ALL ".join(raw_selects)+")", params[:1])
        statement = Path(__file__).with_name("publish.sql").read_text().format(
            target=f"{ns}.{NAME}", evidence=evidence, coverage=checkpoint,
            stage=stage, ns=ns, ads=f"{project}.{ads_dataset}")
        result = sql(statement, params)
        print("Published", [dict(r) for r in result], flush=True)
    finally:
        session.close()
        bq.delete_table(stage, not_found_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", action="store_true")
    clientco_booking_google_ads_attribution(parser.parse_args().backfill)
