#!/usr/bin/env python3
"""darpa-attribution-recheck — a continuous attribution-reconciliation stream.

WHY THIS EXISTS
---------------
The upload half of this pipeline can only tell you that Google *accepted* a payload
(requestStatus / requestId / events_received). None of those mean an identity matched
a Google user or that the conversion was credited to a campaign. Those statuses are
ingest signals, not attribution signals.

The ONLY source of truth for attribution is the Google Ads campaign report:

    SELECT campaign.id, campaign.name, segments.date, segments.conversion_action,
           segments.conversion_action_name, metrics.conversions,
           metrics.conversions_value
    FROM campaign
    WHERE segments.date DURING LAST_30_DAYS

This job is the inbound leg of the attribution loop. It does two things every run:

  1. STREAM — writes the FULL report, every campaign x every conversion action x
     every day, into `darpa.attribution_report`, MERGE-idempotent on
     (report_date, campaign, conversion_action). There is deliberately no
     conversion-action filter anywhere in the query: any upload — the daily send,
     the backfill, or a future upload on another action — shows up here without a
     code change. The stream is the source of truth.
  2. SUMMARY — isolates OUR offline conversion action (7915528261 "Booking
     (offline, hashed)"), diffs it against the most recent baseline row in BigQuery,
     and writes exactly ONE row per check to `darpa.attribution_recheck`.

`attributed` is true if and only if `metrics.conversions` > 0 for our conversion
action. This job never reads, stores, or infers anything from ingest status —
there is deliberately no ingest-status column to misread.

STATE MOVED OFF DISK
--------------------
This replaces tests/recheck_campaign_report.py + tests/campaign-report-log.jsonl +
tests/campaign-report-baseline.json, which kept the baseline and log on a host disk
and were driven by a host crontab. Baseline now lives in
`darpa.attribution_baseline`, observations in `darpa.attribution_recheck`, and the
raw report stream in `darpa.attribution_report`.

IDEMPOTENCY
-----------
- Stream: MERGE on (report_date, campaign, conversion_action). A re-run or retry
  updates the same rows instead of appending duplicates; `first_seen_at` is
  preserved, `last_seen_at` advances, metrics are refreshed. Day-over-day
  attribution accrual is therefore visible without ever double-counting.
- Summary: `check_id` is the Cloud Run execution name (or an explicit --check-id /
  a timestamped manual id), and the write is a MERGE on `check_id`. One row per
  check, retries safe.

Usage
-----
    python main.py                     # stream full report + one summary row
    python main.py --dry-run           # query + print, no BigQuery access at all
    python main.py --baseline          # capture a new baseline row, write no check row
    python main.py --check-id my-run   # override the idempotency key
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import uuid

import requests
from google.auth.transport.requests import Request as AuthRequest
from google.oauth2 import service_account

CUSTOMER_ID = os.environ.get("CUSTOMER_ID", "REDACTED")
# OUR conversion action. Used ONLY to select the summary row (`attributed`,
# `our_conversions`, deltas) — never to filter the stream query, which must see
# every conversion action in the account.
CONVERSION_ACTION_ID = os.environ.get("CONVERSION_ACTION_ID", "7915528261")
ADS_API_VERSION = os.environ.get("ADS_API_VERSION", "v23")
ADS_SCOPE = "https://www.googleapis.com/auth/adwords"

BQ_PROJECT = os.environ.get("BQ_PROJECT", "darpa-pipeline")
BQ_DATASET = os.environ.get("BQ_DATASET", "darpa")
RECHECK_TABLE = f"{BQ_PROJECT}.{BQ_DATASET}.attribution_recheck"
BASELINE_TABLE = f"{BQ_PROJECT}.{BQ_DATASET}.attribution_baseline"
STREAM_TABLE = f"{BQ_PROJECT}.{BQ_DATASET}.attribution_report"

SA_KEY = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/secrets/ads-key.json")

DATE_RANGE = os.environ.get("DATE_RANGE", "LAST_30_DAYS")
ATTRIBUTION_SOURCE = "campaign_report.metrics.conversions"

# The FULL report. No conversion-action filter: every campaign x every conversion
# action x every day. `segments.date` is what makes the stream day-keyed instead of
# a 30-day rollup.
REPORT_QUERY = f"""SELECT campaign.id, campaign.name, segments.date,
       segments.conversion_action, segments.conversion_action_name,
       metrics.conversions, metrics.conversions_value
FROM campaign
WHERE segments.date DURING {DATE_RANGE}"""

# Natural key of the stream. Kept as a tuple so the in-memory merge (--dry-run,
# tests) and the BigQuery MERGE cannot drift apart.
STREAM_KEY = ("report_date", "campaign", "conversion_action")

# --- BigQuery schemas (created by ensure_tables(); kept here so the job is the
# --- single source of truth for its own shape).
RECHECK_SCHEMA = [
    ("check_id", "STRING", "REQUIRED", "Idempotency key: Cloud Run execution name."),
    ("checked_at", "TIMESTAMP", "REQUIRED", "UTC time the report was pulled."),
    ("execution_name", "STRING", "NULLABLE", "Cloud Run execution (or 'local')."),
    ("source", "STRING", "REQUIRED", "cloud-run | manual | local"),
    ("customer_id", "STRING", "REQUIRED", "Google Ads customer id."),
    ("conversion_action_id", "STRING", "REQUIRED", "Offline conversion action id."),
    ("conversion_action_name", "STRING", "NULLABLE", "Name as reported by Google Ads."),
    ("query", "STRING", "NULLABLE", "Exact GAQL executed."),
    ("date_range", "STRING", "NULLABLE", "GAQL date range literal (LAST_30_DAYS)."),
    ("attribution_source", "STRING", "REQUIRED",
     "Always campaign_report.metrics.conversions - never an ingest status."),
    ("attributed", "BOOL", "REQUIRED", "our_conversions > 0, from the campaign report."),
    ("our_conversions", "FLOAT64", "NULLABLE", "Conversions for our action, 30d."),
    ("our_value", "FLOAT64", "NULLABLE", "Conversions value for our action, 30d."),
    ("our_rows", "INT64", "NULLABLE", "Campaign-day rows carrying our action."),
    ("rows_total", "INT64", "NULLABLE", "All campaign-day rows in the report."),
    ("actions_in_report", "INT64", "NULLABLE", "Distinct conversion actions reported."),
    ("account_conversions", "FLOAT64", "NULLABLE", "Account-wide conversions, 30d."),
    ("account_value", "FLOAT64", "NULLABLE", "Account-wide conversions value, 30d."),
    ("our_campaigns", "JSON", "NULLABLE", "Per-campaign {name: {conversions, value}}."),
    ("baseline_id", "STRING", "NULLABLE", "Baseline row diffed against."),
    ("baseline_conversions", "FLOAT64", "NULLABLE", "Baseline our_conversions."),
    ("baseline_value", "FLOAT64", "NULLABLE", "Baseline our_value."),
    ("baseline_captured_at", "TIMESTAMP", "NULLABLE", "When that baseline was taken."),
    ("delta_conversions", "FLOAT64", "NULLABLE", "our_conversions - baseline."),
    ("delta_value", "FLOAT64", "NULLABLE", "our_value - baseline value."),
    ("api_version", "STRING", "NULLABLE", "Google Ads API version used."),
]

BASELINE_SCHEMA = [
    ("baseline_id", "STRING", "REQUIRED", "Idempotency key for the baseline."),
    ("captured_at", "TIMESTAMP", "REQUIRED", "UTC time the baseline was captured."),
    ("customer_id", "STRING", "REQUIRED", "Google Ads customer id."),
    ("conversion_action_id", "STRING", "REQUIRED", "Offline conversion action id."),
    ("our_conversions", "FLOAT64", "NULLABLE", "Conversions for our action at capture."),
    ("our_value", "FLOAT64", "NULLABLE", "Value for our action at capture."),
    ("our_rows", "INT64", "NULLABLE", "Campaign-day rows carrying our action at capture."),
    ("source", "STRING", "NULLABLE", "Where the baseline came from."),
    ("note", "STRING", "NULLABLE", "Free-text provenance."),
]

# The streaming table: one row per (day, campaign, conversion action). This is the
# raw report, not an interpretation of it.
STREAM_SCHEMA = [
    ("report_date", "DATE", "REQUIRED", "segments.date — the day the metrics belong to."),
    ("campaign", "STRING", "REQUIRED", "campaign.name as reported."),
    ("campaign_id", "STRING", "NULLABLE", "campaign.id as reported."),
    ("conversion_action", "STRING", "REQUIRED",
     "Conversion action id (last path segment of segments.conversionAction)."),
    ("conversion_action_name", "STRING", "NULLABLE", "segments.conversionActionName."),
    ("conversions", "FLOAT64", "NULLABLE", "metrics.conversions for this row."),
    ("conversions_value", "FLOAT64", "NULLABLE", "metrics.conversionsValue for this row."),
    ("customer_id", "STRING", "REQUIRED", "Google Ads customer id."),
    ("first_seen_at", "TIMESTAMP", "REQUIRED", "First time this key was observed."),
    ("last_seen_at", "TIMESTAMP", "REQUIRED", "Most recent time this key was refreshed."),
    ("date_range", "STRING", "NULLABLE", "GAQL date range used to pull the row."),
    ("source", "STRING", "NULLABLE", "cloud-run | manual | local"),
    ("api_version", "STRING", "NULLABLE", "Google Ads API version used."),
]


def log(msg: str = "") -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- Ads
def ads_token() -> str:
    creds = service_account.Credentials.from_service_account_file(
        SA_KEY, scopes=[ADS_SCOPE])
    creds.refresh(AuthRequest())
    return creds.token


def action_id(seg: str) -> str:
    """'customers/REDACTED/conversionActions/7915528261' -> '7915528261'."""
    return (seg or "").rstrip("/").rsplit("/", 1)[-1]


def search_stream(query: str) -> list[dict]:
    """Run GAQL via googleAds:searchStream and return every row, unfiltered."""
    url = (f"https://googleads.googleapis.com/{ADS_API_VERSION}/customers/"
           f"{CUSTOMER_ID}/googleAds:searchStream")
    try:
        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {ads_token()}",
                     "Content-Type": "application/json"},
            json={"query": query},
            timeout=180,
        )
    except Exception as e:  # network/transport failure -> loud
        log(f"[recheck] ERROR Google Ads request failed: {type(e).__name__}: {e}")
        raise
    if r.status_code != 200:
        log(f"[recheck] ERROR Google Ads API HTTP {r.status_code}: {r.text[:800]}")
        raise RuntimeError(f"Google Ads API HTTP {r.status_code}: {r.text[:800]}")
    rows: list[dict] = []
    for chunk in r.json():
        for res in chunk.get("results", []):
            seg = res.get("segments") or {}
            met = res.get("metrics") or {}
            camp = res.get("campaign") or {}
            rows.append({
                "report_date": seg.get("date", ""),
                "campaign": camp.get("name", "(none)"),
                "campaign_id": camp.get("id", ""),
                "conversion_action": action_id(seg.get("conversionAction", "")),
                "conversion_action_name": seg.get("conversionActionName", ""),
                "conversions": float(met.get("conversions", 0) or 0),
                "conversions_value": float(met.get("conversionsValue", 0) or 0),
            })
    return rows


def stream_rows(rows: list[dict], now: dt.datetime | None = None,
                source: str = "local") -> list[dict]:
    """Raw report rows -> rows shaped exactly like `darpa.attribution_report`."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = []
    for r in rows:
        out.append({
            "report_date": r.get("report_date") or "",
            "campaign": r.get("campaign") or "(none)",
            "campaign_id": r.get("campaign_id") or "",
            "conversion_action": r.get("conversion_action") or "",
            "conversion_action_name": r.get("conversion_action_name") or "",
            "conversions": round(float(r.get("conversions") or 0), 6),
            "conversions_value": round(float(r.get("conversions_value") or 0), 2),
            "customer_id": CUSTOMER_ID,
            "first_seen_at": now,
            "last_seen_at": now,
            "date_range": DATE_RANGE,
            "source": source,
            "api_version": ADS_API_VERSION,
        })
    return out


def stream_key(row: dict) -> tuple:
    return tuple(row.get(k, "") for k in STREAM_KEY)


def merge_rows(existing: list[dict], incoming: list[dict]) -> list[dict]:
    """The in-memory equivalent of the stream MERGE (used by --dry-run and tests).

    Keyed on (report_date, campaign, conversion_action): a matching row is refreshed
    (metrics replaced, first_seen_at preserved, last_seen_at advanced) rather than
    appended. Applying the same batch twice is a no-op on row count.
    """
    merged: dict[tuple, dict] = {stream_key(r): dict(r) for r in existing}
    for r in incoming:
        k = stream_key(r)
        prev = merged.get(k)
        if prev is None:
            merged[k] = dict(r)
            continue
        row = dict(r)
        row["first_seen_at"] = prev.get("first_seen_at") or r.get("first_seen_at")
        merged[k] = row
    return [merged[k] for k in sorted(merged)]


def load_payload(rows: list[dict]) -> list[dict]:
    """Rows as JSON-safe dicts for `load_table_from_json` (TIMESTAMP -> RFC3339).

    `load_table_from_json` serialises rows with `json.dumps`, so a raw datetime is a
    TypeError; BigQuery's load job wants an RFC3339 string for TIMESTAMP columns.
    """
    out = []
    for r in rows:
        row = dict(r)
        for f in ("first_seen_at", "last_seen_at"):
            v = row.get(f)
            if isinstance(v, dt.datetime):
                row[f] = v.isoformat()
        out.append(row)
    return out


def summarize(rows: list[dict]) -> dict:
    """Summary of OUR action within the full report (the `attributed` rule).

    The stream itself keeps every action; this function is only what feeds the
    one-row-per-check summary table.
    """
    ours = [r for r in rows if (r["conversion_action"] or "") == CONVERSION_ACTION_ID]
    by_campaign: dict[str, dict] = {}
    for r in ours:
        b = by_campaign.setdefault(r["campaign"], {"conversions": 0.0, "value": 0.0})
        b["conversions"] = round(b["conversions"] + r["conversions"], 6)
        b["value"] = round(b["value"] + r["conversions_value"], 2)
    return {
        "rows_total": len(rows),
        "actions_in_report": len({r["conversion_action"] for r in rows}),
        "our_rows": len(ours),
        "our_conversions": round(sum(r["conversions"] for r in ours), 6),
        "our_value": round(sum(r["conversions_value"] for r in ours), 2),
        "our_campaigns": by_campaign,
        "conversion_action_name": next(
            (r["conversion_action_name"] for r in ours if r["conversion_action_name"]), ""),
        "account_conversions": round(sum(r["conversions"] for r in rows), 6),
        "account_value": round(sum(r["conversions_value"] for r in rows), 2),
    }


def diff_against_baseline(s: dict, base: dict) -> dict:
    """The nice diff sets: current totals minus the most recent baseline."""
    base_conv = float(base.get("our_conversions") or 0.0)
    base_val = float(base.get("our_value") or 0.0)
    return {
        "baseline_id": base.get("baseline_id") or "",
        "baseline_conversions": base_conv,
        "baseline_value": base_val,
        "baseline_captured_at": base.get("captured_at"),
        "delta_conversions": round(s["our_conversions"] - base_conv, 6),
        "delta_value": round(s["our_value"] - base_val, 2),
    }


# ------------------------------------------------------------------- BigQuery
def bq_client():
    from google.cloud import bigquery  # imported lazily so --dry-run needs no BQ deps

    creds = service_account.Credentials.from_service_account_file(
        SA_KEY, scopes=["https://www.googleapis.com/auth/bigquery"])
    return bigquery.Client(project=BQ_PROJECT, credentials=creds)


def _fields(schema):
    from google.cloud import bigquery

    return [bigquery.SchemaField(n, t, mode=m, description=d) for n, t, m, d in schema]


def ensure_tables(client) -> None:
    from google.cloud import bigquery

    for fq, schema in ((RECHECK_TABLE, RECHECK_SCHEMA),
                       (BASELINE_TABLE, BASELINE_SCHEMA),
                       (STREAM_TABLE, STREAM_SCHEMA)):
        fields = _fields(schema)
        table = bigquery.Table(fq, schema=fields)
        if fq == RECHECK_TABLE:
            table.time_partitioning = bigquery.TimePartitioning(field="checked_at")
            table.clustering_fields = ["conversion_action_id"]
        elif fq == STREAM_TABLE:
            table.time_partitioning = bigquery.TimePartitioning(field="report_date")
            table.clustering_fields = ["conversion_action", "campaign"]
        table.description = {
            RECHECK_TABLE:
                "DARPA attribution re-check: one row per check. `attributed` comes from "
                "the Google Ads campaign report (metrics.conversions for conversion "
                f"action {CONVERSION_ACTION_ID}) and NEVER from an upload/ingest status.",
            BASELINE_TABLE:
                "DARPA attribution baselines: pre-upload conversion totals to diff against.",
            STREAM_TABLE:
                "DARPA attribution stream: the FULL Google Ads campaign report, one row "
                "per (day, campaign, conversion action), MERGE-idempotent. No action "
                "filter: every conversion action the account reports is visible here.",
        }[fq]
        try:
            client.create_table(table, exists_ok=True)
        except Exception as e:
            log(f"[recheck] ERROR ensure_tables failed for {fq}: {type(e).__name__}: {e}")
            raise


def latest_baseline(client) -> dict:
    sql = f"""
        SELECT baseline_id, captured_at, our_conversions, our_value, our_rows
        FROM `{BASELINE_TABLE}`
        WHERE conversion_action_id = @action
        ORDER BY captured_at DESC
        LIMIT 1
    """
    from google.cloud import bigquery

    try:
        job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("action", "STRING", CONVERSION_ACTION_ID)]))
        for row in job.result():
            return dict(row)
    except Exception as e:
        log(f"[recheck] ERROR reading latest baseline: {type(e).__name__}: {e}")
        raise
    return {}


def stream_readback_sql() -> str:
    """Post-merge verification query for the stream table.

    Aliases deliberately avoid BigQuery reserved words: `rows` is one, and
    `COUNT(*) AS rows` is a syntax error.
    """
    return f"""
        SELECT COUNT(*) AS row_count,
               COUNT(DISTINCT conversion_action) AS action_count,
               COUNT(DISTINCT campaign) AS campaign_count,
               COUNT(DISTINCT report_date) AS day_count,
               MIN(report_date) AS min_date,
               MAX(report_date) AS max_date,
               SUM(conversions) AS conversions
        FROM `{STREAM_TABLE}`
        WHERE report_date >= @since
    """


def stream_merge_sql(staging_table: str) -> str:
    """MERGE the staging rows into the stream on the natural key.

    `WHEN MATCHED` refreshes the metrics for that (day, campaign, action) and keeps
    `first_seen_at`; `WHEN NOT MATCHED` inserts. Running it twice with the same
    staging data is a no-op.
    """
    return f"""
        MERGE `{STREAM_TABLE}` T
        USING `{staging_table}` S
        ON  T.report_date = S.report_date
        AND T.campaign = S.campaign
        AND T.conversion_action = S.conversion_action
        WHEN MATCHED THEN UPDATE SET
          campaign_id = S.campaign_id,
          conversion_action_name = S.conversion_action_name,
          conversions = S.conversions,
          conversions_value = S.conversions_value,
          last_seen_at = S.last_seen_at,
          date_range = S.date_range,
          source = S.source,
          api_version = S.api_version
        WHEN NOT MATCHED THEN INSERT
          (report_date, campaign, campaign_id, conversion_action,
           conversion_action_name, conversions, conversions_value, customer_id,
           first_seen_at, last_seen_at, date_range, source, api_version)
        VALUES
          (S.report_date, S.campaign, S.campaign_id, S.conversion_action,
           S.conversion_action_name, S.conversions, S.conversions_value, S.customer_id,
           S.first_seen_at, S.last_seen_at, S.date_range, S.source, S.api_version)
    """


def write_stream(client, srows: list[dict], now: dt.datetime | None = None) -> dict:
    """Load a run's rows into a short-lived staging table, MERGE them into
    `darpa.attribution_report`, then verify by reading the table back."""
    from google.cloud import bigquery

    now = now or dt.datetime.now(dt.timezone.utc)
    srows = merge_rows([], srows)  # dedupe within the batch: MERGE needs one source row per key
    if not srows:
        log("[recheck] stream: report returned no rows; nothing merged")
        return {"rows_in": 0, "table_rows": 0, "table_actions": 0}

    staging = f"{BQ_PROJECT}.{BQ_DATASET}.attribution_report_stg_{uuid.uuid4().hex[:12]}"
    fields = _fields(STREAM_SCHEMA)
    payload = load_payload(srows)  # TIMESTAMP -> RFC3339 for the JSON load job
    try:
        stg_table = bigquery.Table(staging, schema=fields)
        stg_table.expires = now + dt.timedelta(hours=1)  # short-lived staging table
        job = client.load_table_from_json(
            payload, stg_table,
            job_config=bigquery.LoadJobConfig(
                schema=fields,
                write_disposition="WRITE_TRUNCATE",
                create_disposition="CREATE_IF_NEEDED"))
        job.result()
        log(f"[recheck] stream: staged {len(srows)} rows in {staging}")
        client.query(stream_merge_sql(staging)).result()
    except Exception as e:
        log(f"[recheck] ERROR stream MERGE failed: {type(e).__name__}: {e}")
        raise
    finally:
        try:
            client.delete_table(staging, not_found_ok=True)
        except Exception as e:  # cleanup must never swallow silently
            log(f"[recheck] WARN could not drop staging table {staging}: "
                f"{type(e).__name__}: {e}")

    since = (now.date() - dt.timedelta(days=30))
    try:
        rb = list(client.query(
            stream_readback_sql(),
            job_config=bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("since", "DATE", since)]),
        ).result())
    except Exception as e:
        log(f"[recheck] ERROR verifying stream table: {type(e).__name__}: {e}")
        raise
    got = dict(rb[0]) if rb else {}
    return {
        "rows_in": len(srows),
        "table_rows": int(got.get("row_count") or 0),
        "table_actions": int(got.get("action_count") or 0),
        "table_campaigns": int(got.get("campaign_count") or 0),
        "table_days": int(got.get("day_count") or 0),
        "min_date": str(got.get("min_date") or ""),
        "max_date": str(got.get("max_date") or ""),
        "table_conversions": float(got.get("conversions") or 0.0),
    }


def write_baseline(client, s: dict, baseline_id: str, source: str, note: str) -> dict:
    from google.cloud import bigquery

    now = dt.datetime.now(dt.timezone.utc)
    sql = f"""
        MERGE `{BASELINE_TABLE}` T
        USING (SELECT @baseline_id AS baseline_id) S
        ON T.baseline_id = S.baseline_id
        WHEN NOT MATCHED THEN INSERT
          (baseline_id, captured_at, customer_id, conversion_action_id,
           our_conversions, our_value, our_rows, source, note)
        VALUES (@baseline_id, @captured_at, @customer_id, @action,
                @our_conversions, @our_value, @our_rows, @source, @note)
    """
    params = [
        bigquery.ScalarQueryParameter("baseline_id", "STRING", baseline_id),
        bigquery.ScalarQueryParameter("captured_at", "TIMESTAMP", now),
        bigquery.ScalarQueryParameter("customer_id", "STRING", CUSTOMER_ID),
        bigquery.ScalarQueryParameter("action", "STRING", CONVERSION_ACTION_ID),
        bigquery.ScalarQueryParameter("our_conversions", "FLOAT64", s["our_conversions"]),
        bigquery.ScalarQueryParameter("our_value", "FLOAT64", s["our_value"]),
        bigquery.ScalarQueryParameter("our_rows", "INT64", s["our_rows"]),
        bigquery.ScalarQueryParameter("source", "STRING", source),
        bigquery.ScalarQueryParameter("note", "STRING", note),
    ]
    try:
        client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result()
    except Exception as e:
        log(f"[recheck] ERROR writing baseline {baseline_id}: {type(e).__name__}: {e}")
        raise
    return {"baseline_id": baseline_id, "captured_at": now.isoformat(),
            "our_conversions": s["our_conversions"], "our_value": s["our_value"]}


def write_check(client, row: dict) -> dict:
    """MERGE one observation keyed on check_id; then read it back."""
    from google.cloud import bigquery

    sql = f"""
        MERGE `{RECHECK_TABLE}` T
        USING (SELECT @check_id AS check_id) S
        ON T.check_id = S.check_id
        WHEN NOT MATCHED THEN INSERT
          (check_id, checked_at, execution_name, source, customer_id,
           conversion_action_id, conversion_action_name, query, date_range,
           attribution_source, attributed, our_conversions, our_value, our_rows,
           rows_total, actions_in_report, account_conversions, account_value,
           our_campaigns, baseline_id, baseline_conversions, baseline_value,
           baseline_captured_at, delta_conversions, delta_value, api_version)
        VALUES
          (@check_id, @checked_at, @execution_name, @source, @customer_id,
           @conversion_action_id, @conversion_action_name, @query, @date_range,
           @attribution_source, @attributed, @our_conversions, @our_value, @our_rows,
           @rows_total, @actions_in_report, @account_conversions, @account_value,
           PARSE_JSON(@our_campaigns), @baseline_id, @baseline_conversions,
           @baseline_value, @baseline_captured_at, @delta_conversions, @delta_value,
           @api_version)
    """
    params = [
        bigquery.ScalarQueryParameter("check_id", "STRING", row["check_id"]),
        bigquery.ScalarQueryParameter("checked_at", "TIMESTAMP", row["checked_at"]),
        bigquery.ScalarQueryParameter("execution_name", "STRING", row["execution_name"]),
        bigquery.ScalarQueryParameter("source", "STRING", row["source"]),
        bigquery.ScalarQueryParameter("customer_id", "STRING", row["customer_id"]),
        bigquery.ScalarQueryParameter("conversion_action_id", "STRING",
                                      row["conversion_action_id"]),
        bigquery.ScalarQueryParameter("conversion_action_name", "STRING",
                                      row["conversion_action_name"] or ""),
        bigquery.ScalarQueryParameter("query", "STRING", row["query"]),
        bigquery.ScalarQueryParameter("date_range", "STRING", row["date_range"]),
        bigquery.ScalarQueryParameter("attribution_source", "STRING",
                                      row["attribution_source"]),
        bigquery.ScalarQueryParameter("attributed", "BOOL", row["attributed"]),
        bigquery.ScalarQueryParameter("our_conversions", "FLOAT64", row["our_conversions"]),
        bigquery.ScalarQueryParameter("our_value", "FLOAT64", row["our_value"]),
        bigquery.ScalarQueryParameter("our_rows", "INT64", row["our_rows"]),
        bigquery.ScalarQueryParameter("rows_total", "INT64", row["rows_total"]),
        bigquery.ScalarQueryParameter("actions_in_report", "INT64",
                                      row["actions_in_report"]),
        bigquery.ScalarQueryParameter("account_conversions", "FLOAT64",
                                      row["account_conversions"]),
        bigquery.ScalarQueryParameter("account_value", "FLOAT64", row["account_value"]),
        bigquery.ScalarQueryParameter("our_campaigns", "STRING",
                                      json.dumps(row["our_campaigns"], sort_keys=True)),
        bigquery.ScalarQueryParameter("baseline_id", "STRING", row["baseline_id"] or ""),
        bigquery.ScalarQueryParameter("baseline_conversions", "FLOAT64",
                                      row["baseline_conversions"]),
        bigquery.ScalarQueryParameter("baseline_value", "FLOAT64", row["baseline_value"]),
        bigquery.ScalarQueryParameter("baseline_captured_at", "TIMESTAMP",
                                      row["baseline_captured_at"]),
        bigquery.ScalarQueryParameter("delta_conversions", "FLOAT64",
                                      row["delta_conversions"]),
        bigquery.ScalarQueryParameter("delta_value", "FLOAT64", row["delta_value"]),
        bigquery.ScalarQueryParameter("api_version", "STRING", ADS_API_VERSION),
    ]
    try:
        client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result()
        readback = client.query(
            f"SELECT * FROM `{RECHECK_TABLE}` WHERE check_id = @check_id",
            job_config=bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("check_id", "STRING", row["check_id"])]),
        ).result()
    except Exception as e:
        log(f"[recheck] ERROR writing check row {row['check_id']}: "
            f"{type(e).__name__}: {e}")
        raise
    rows = [dict(r) for r in readback]
    return rows[0] if rows else {}


def check_id_from_env() -> tuple[str, str]:
    execution = os.environ.get("CLOUD_RUN_EXECUTION") or ""
    if execution:
        return execution, "cloud-run"
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"local-{stamp}", "local"


def main() -> int:
    ap = argparse.ArgumentParser(description="Attribution stream + re-check -> BigQuery")
    ap.add_argument("--dry-run", action="store_true",
                    help="query and print only; never touches BigQuery")
    ap.add_argument("--baseline", action="store_true",
                    help="capture a new baseline row instead of a check row")
    ap.add_argument("--check-id", default="", help="override the idempotency key")
    ap.add_argument("--baseline-id", default="", help="id for --baseline writes")
    ap.add_argument("--import-baseline", default="",
                    help="path to a disk-era campaign-report-baseline.json to migrate "
                         "into darpa.attribution_baseline (used with --baseline)")
    ap.add_argument("--note", default="", help="provenance note for --baseline")
    a = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc)
    check_id, source = check_id_from_env()
    if a.check_id:
        check_id, source = a.check_id, "manual"

    log(f"[recheck] {now.isoformat()}  customer={CUSTOMER_ID} "
        f"our_action={CONVERSION_ACTION_ID} api={ADS_API_VERSION} check_id={check_id}")
    log(f"[recheck] query ({DATE_RANGE}, NO conversion-action filter):")
    log("    " + REPORT_QUERY.replace("\n", "\n    "))

    rows = search_stream(REPORT_QUERY)
    s = summarize(rows)
    srows = stream_rows(rows, now, source)
    stream_preview = merge_rows([], srows)  # same key semantics as the BQ MERGE

    action_counts: dict[str, dict] = {}
    for r in rows:
        b = action_counts.setdefault(r["conversion_action"], {
            "name": r["conversion_action_name"], "conversions": 0.0})
        b["conversions"] = round(b["conversions"] + r["conversions"], 6)

    log("")
    log(f"[recheck] report rows={s['rows_total']} "
        f"conversion_actions_in_report={s['actions_in_report']}")
    log(f"[recheck] stream preview: {len(stream_preview)} unique "
        f"(date, campaign, action) keys, "
        f"{len({r['report_date'] for r in stream_preview})} days")
    for aid, v in sorted(action_counts.items(), key=lambda kv: -kv[1]["conversions"]):
        mark = " <-- ours" if aid == CONVERSION_ACTION_ID else ""
        log(f"      action {aid or '(none)':<12} {v['name'][:34]:<34} "
            f"{v['conversions']:>9.2f}{mark}")
    log(f"[recheck] OUR action {CONVERSION_ACTION_ID} "
        f"({s['conversion_action_name'] or 'name not reported'}):")
    log(f"    conversions = {s['our_conversions']:.2f}   "
        f"value = ${s['our_value']:,.2f}   campaign-day rows = {s['our_rows']}")
    for camp, v in sorted(s["our_campaigns"].items(), key=lambda kv: -kv[1]["conversions"]):
        log(f"      {camp[:46]:<46} {v['conversions']:>8.2f}  ${v['value']:>12,.2f}")
    if not s["our_campaigns"]:
        log("      (no campaign rows for our conversion action — NOT attributed)")
    log(f"[recheck] account total: {s['account_conversions']:.2f} conv / "
        f"${s['account_value']:,.2f}")
    attributed = s["our_conversions"] > 0
    log(f"[recheck] attributed = {attributed}  "
        f"(source: {ATTRIBUTION_SOURCE}, not an ingest status)")

    if a.dry_run:
        log("[recheck] --dry-run: no BigQuery access performed")
        return 0

    if a.baseline:
        client = bq_client()
        ensure_tables(client)
        if a.import_baseline:
            # One-time migration of the disk-era baseline (tests/campaign-report-baseline.json)
            # so deltas keep the same meaning they had before state moved into BigQuery.
            try:
                raw = json.load(open(a.import_baseline))
            except Exception as e:
                log(f"[recheck] ERROR reading {a.import_baseline}: "
                    f"{type(e).__name__}: {e}")
                raise
            baseline_id = a.baseline_id or f"disk-baseline-{raw.get('captured_at', '')[:10]}"
            captured = dt.datetime.fromisoformat(raw["captured_at"])
            s = {"our_conversions": float(raw.get("our_conversions") or 0.0),
                 "our_value": float(raw.get("our_value") or 0.0),
                 "our_rows": int(raw.get("our_rows") or 0)}
            written = write_baseline(client, s, baseline_id, "disk-migration",
                                     a.note or f"imported from {a.import_baseline} "
                                               f"(captured_at preserved)")
            # preserve the original capture time rather than "now"
            from google.cloud import bigquery
            try:
                client.query(
                    f"UPDATE `{BASELINE_TABLE}` SET captured_at = @captured "
                    f"WHERE baseline_id = @baseline_id",
                    job_config=bigquery.QueryJobConfig(query_parameters=[
                        bigquery.ScalarQueryParameter("captured", "TIMESTAMP", captured),
                        bigquery.ScalarQueryParameter("baseline_id", "STRING",
                                                      baseline_id)]),
                ).result()
            except Exception as e:
                log(f"[recheck] ERROR preserving captured_at for {baseline_id}: "
                    f"{type(e).__name__}: {e}")
                raise
            log(f"[recheck] baseline imported: {json.dumps(written, default=str)} "
                f"captured_at={captured.isoformat()}")
            return 0
        baseline_id = a.baseline_id or f"baseline-{now.strftime('%Y%m%dT%H%M%SZ')}"
        written = write_baseline(client, s, baseline_id, source,
                                 a.note or "captured by darpa-attribution-recheck")
        log(f"[recheck] baseline written: {json.dumps(written, default=str)}")
        return 0

    client = bq_client()
    ensure_tables(client)

    # 1) the stream: full report, every action, MERGE-idempotent
    stream = write_stream(client, srows, now)
    log(f"[recheck] stream <- {STREAM_TABLE}: {json.dumps(stream, default=str, sort_keys=True)}")

    # 2) the summary: our action vs the most recent baseline
    base = latest_baseline(client)
    d = diff_against_baseline(s, base)
    log(f"[recheck] baseline: {d['baseline_id'] or '(none)'} "
        f"conv={d['baseline_conversions']:.2f} value=${d['baseline_value']:,.2f} "
        f"captured={d['baseline_captured_at'] or '-'}")
    log(f"[recheck] delta vs baseline: {d['delta_conversions']:+.2f} conv / "
        f"{d['delta_value']:+,.2f} USD")

    row = {
        "check_id": check_id,
        "checked_at": now,
        "execution_name": os.environ.get("CLOUD_RUN_EXECUTION") or "local",
        "source": source,
        "customer_id": CUSTOMER_ID,
        "conversion_action_id": CONVERSION_ACTION_ID,
        "conversion_action_name": s["conversion_action_name"],
        "query": REPORT_QUERY,
        "date_range": DATE_RANGE,
        "attribution_source": ATTRIBUTION_SOURCE,
        "attributed": attributed,
        "our_conversions": s["our_conversions"],
        "our_value": s["our_value"],
        "our_rows": s["our_rows"],
        "rows_total": s["rows_total"],
        "actions_in_report": s["actions_in_report"],
        "account_conversions": s["account_conversions"],
        "account_value": s["account_value"],
        "our_campaigns": s["our_campaigns"],
        **d,
    }
    written = write_check(client, row)
    log("")
    log(f"[recheck] wrote 1 row to {RECHECK_TABLE} (MERGE on check_id={check_id})")
    log("[recheck] readback: " + json.dumps(written, default=str, sort_keys=True))

    # 3) every other queryable Google Ads resource -> google_ads.*
    #    Guarded: the attribution_* tables above are the non-negotiable part of this
    #    job, so a broken/missing stream module must be loud but must not undo them.
    stream_counts: dict[str, int] = {}
    streams_error = ""
    try:
        from streams import (click_view, account, structure, granular,
                            demographics, shopping)
        from streams.framework import run_streams
    except Exception as e:  # import-time failure only -> report, keep attribution
        streams_error = f"import {type(e).__name__}: {e}"
        log(f"[streams] ERROR importing stream modules: {streams_error}")
    if not streams_error:
        all_streams = (click_view.STREAMS + account.STREAMS + structure.STREAMS
                       + granular.STREAMS + demographics.STREAMS + shopping.STREAMS)
        log("")
        log(f"[streams] {len(all_streams)} streams -> {BQ_PROJECT}.google_ads")
        try:
            stream_counts = run_streams(all_streams, project=BQ_PROJECT)
            log("[streams] rows per resource: "
                + json.dumps(stream_counts, default=str, sort_keys=True))
            for name in sorted(stream_counts):
                log(f"      {name:<34} {stream_counts[name]:>8}")
            empty = [nm for nm, n in stream_counts.items() if not n]
            log(f"[streams] populated={len(stream_counts) - len(empty)} "
                f"empty={len(empty)}"
                + (f" ({', '.join(sorted(empty))})" if empty else ""))
        except Exception as e:  # run_streams logs-and-continues per stream; a raise is fatal
            streams_error = f"run {type(e).__name__}: {e}"
            log(f"[streams] ERROR running streams: {streams_error}")

    # machine-readable last line, same habit as the disk-era script
    print(json.dumps({"check_id": check_id, "attributed": attributed,
                      "our_conversions": s["our_conversions"],
                      "our_value": s["our_value"],
                      "actions_in_report": s["actions_in_report"],
                      "stream_rows": stream.get("table_rows", 0),
                      "stream_actions": stream.get("table_actions", 0),
                      "delta_conversions": d["delta_conversions"],
                      "delta_value": d["delta_value"],
                      "google_ads_streams": stream_counts,
                      "streams_error": streams_error},
                     sort_keys=True))
    return 1 if streams_error else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as e:  # Ads API / BQ query failure -> loud, non-zero
        log(f"[recheck] FAILED: {e}")
        raise SystemExit(1)
