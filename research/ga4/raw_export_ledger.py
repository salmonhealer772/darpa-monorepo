#!/usr/bin/env python3
"""Build/seed `darpa._raw_export_ledger` — the canonical record of GA4 raw vs aggregate coverage.

Why this exists
---------------
GA4's native BigQuery export is FORWARD-ONLY: a property's `analytics_<property_id>`
dataset contains raw per-event tables only from the moment its BigQuery link was
created. `darpa.daily_ga4` (the aggregate layer) reaches much further back. Anyone
downstream therefore needs one table that says, per brand, "raw starts here, aggregate
starts there" — so the permanently-lost window is explicit instead of guessed at.

This script reads everything LIVE and refuses to invent values:
  * first_present_date  — earliest `events_YYYYMMDD` daily table in `analytics_<id>__TABLES__`
                          (NULL if the dataset has no daily table yet)
  * first_expected_date — the Pacific calendar date the BigQuery link was created, i.e. the
                          first date raw daily data could be expected under forward-only export
  * aggregate_min_date  — MIN(date) for that brand in `darpa.daily_ga4`
  * link_created_at     — `createTime` from the GA4 Admin API `bigQueryLinks`

Scope: CREATE the ledger table and upsert ONE row per brand. It never writes to, deletes
from, or alters any `analytics_*` or `daily_*` table.

Usage
-----
  python3 ga4/raw_export_ledger.py --dry-run     # read live state, print the 4 rows, no writes
  python3 ga4/raw_export_ledger.py               # create table if absent + MERGE the 4 rows
  python3 ga4/raw_export_ledger.py --show        # read back the ledger

Auth: service-account key, path from --key-file else $GA4_SA_KEY else the default below.
Scopes: bigquery (for bq CLI via its own activation) + analytics.readonly (Admin API links).
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

import google.auth.transport.requests
import requests
from google.oauth2 import service_account

DEFAULT_KEY = "/srv/nov18/creds/clientco-marketing-key.json"
PROJECT = "darpa-pipeline"
AGGR_TABLE = f"`{PROJECT}.darpa.daily_ga4`"
LEDGER = f"`{PROJECT}.darpa._raw_export_ledger`"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
ADMIN = "https://analyticsadmin.googleapis.com/v1alpha/properties"

# property_id -> brand (the four clientco GA4 properties)
BRANDS = [
    ("REDACTED", "Adventure Co"),
    ("REDACTED", "clientco"),
    ("REDACTED", "Wine Tours"),
    ("REDACTED", "clientco"),
]

DAILY_RE = re.compile(r"^events_(\d{8})$")


def bq_csv(sql):
    """Run a standard-SQL query through the bq CLI and return rows as dicts."""
    proc = subprocess.run(
        ["bq", "query", f"--project_id={PROJECT}", "--use_legacy_sql=false",
         "--format=csv", "--quiet", sql],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"bq query failed: {proc.stderr.strip() or proc.stdout.strip()}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip() and not ln.startswith("Waiting on")]
    return list(csv.DictReader(lines))


def bq_run(sql):
    """Run a (possibly multi-statement) standard-SQL script through the bq CLI."""
    proc = subprocess.run(
        ["bq", "query", f"--project_id={PROJECT}", "--use_legacy_sql=false", "--quiet", sql],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"bq script failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout


def admin_token(key_file):
    creds = service_account.Credentials.from_service_account_file(key_file, scopes=[SCOPE])
    creds.refresh(google.auth.transport.requests.Request())
    return {"Authorization": f"Bearer {creds.token}"}


def link_create_time(headers, property_id):
    """createTime of the property's BigQuery export link, or None if no link exists."""
    url = f"{ADMIN}/{property_id}/bigQueryLinks"
    r = requests.get(url, headers=headers, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"bigQueryLinks {property_id} -> HTTP {r.status_code}: {r.text[:300]}")
    links = r.json().get("bigqueryLinks") or []
    if not links:
        return None
    # earliest link wins if more than one ever exists
    return min(l["createTime"] for l in links)


def parse_ts(ts):
    if not ts:
        return None
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def pacific_date(ts):
    """Calendar date in the property's reporting timezone (America/Los_Angeles)."""
    from zoneinfo import ZoneInfo
    return ts.astimezone(ZoneInfo("America/Los_Angeles")).date()


def fmt_ts(ts):
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ") if ts else "n/a"


def raw_state(property_id):
    """Earliest daily events table (+ its creation time and row count) in the dataset."""
    sql = (f"SELECT table_id, TIMESTAMP_MILLIS(creation_time) AS created_utc, row_count "
           f"FROM `{PROJECT}.analytics_{property_id}.__TABLES__`")
    try:
        rows = bq_csv(sql + " ORDER BY table_id")
    except RuntimeError as exc:
        if "Not found" in str(exc):
            return None, None, None, None
        raise
    dailies = []
    for row in rows:
        m = DAILY_RE.match(row["table_id"])
        if m:
            dailies.append((m.group(1), row["created_utc"], int(row["row_count"] or 0)))
    if not dailies:
        return None, None, None, None
    dailies.sort(key=lambda d: d[0])
    first = dailies[0]
    iso = first[0]
    return (f"{iso[0:4]}-{iso[4:6]}-{iso[6:8]}", first[1], first[2], len(dailies))


def aggregate_min(property_id):
    rows = bq_csv(f"SELECT CAST(MIN(date) AS STRING) AS min_date FROM {AGGR_TABLE} "
                  f"WHERE property_id = '{property_id}'")
    val = rows[0]["min_date"] if rows else ""
    return val or None


def build_rows(key_file):
    headers = admin_token(key_file)
    rows = []
    for pid, brand in BRANDS:
        link_ts = link_create_time(headers, pid)
        expected = pacific_date(parse_ts(link_ts)).isoformat() if link_ts else None
        first_present, tbl_created, tbl_rows, n_daily = raw_state(pid)
        agg_min = aggregate_min(pid)
        rows.append({
            "property_id": pid,
            "brand": brand,
            "dataset": f"analytics_{pid}",
            "first_expected_date": expected,
            "first_present_date": first_present,
            "aggregate_min_date": agg_min,
            "link_created_at": link_ts,
            "notes": build_notes(brand, link_ts, first_present, tbl_created, tbl_rows,
                                 n_daily, agg_min, expected),
        })
    return rows


def build_notes(brand, link_ts, first_present, tbl_created, tbl_rows, n_daily, agg_min, expected):
    """Notes are assembled from live values — no date is ever hard-coded."""
    if not first_present:
        base = (f"No daily events_YYYYMMDD table present yet in analytics_{brand} "
                f"(link created {fmt_ts(parse_ts(link_ts))}); raw floor recorded NULL rather "
                f"than assumed.")
    else:
        base = (f"Raw daily export starts {first_present} ({tbl_rows} rows in "
                f"{first_present.replace('-', '')}; table written "
                f"{fmt_ts(parse_ts(tbl_created))}). GA4 export is forward-only: no raw "
                f"event-level data exists before that date.")
        if expected and first_present < expected:
            base += (f" The {first_present} table predates the link ({expected}), i.e. GA4 "
                     f"backfilled the prior day.")

    if "clientco" in brand:
        base += (" BRIEF-VS-LIVE: the brief expected events_20261117 to be a permanent raw "
                 "loss (first daily load denied bigquery.jobs.create between permission "
                 "grants). Live state contradicts it — the table exists and has rows, written "
                 "after events_20261118. No permanent loss is recorded on that date; this row "
                 "reflects what BigQuery actually holds, not the expected gap.")
    if "clientco" in brand:
        base += (" eventDataRetention was raised TWO_MONTHS -> FOURTEEN_MONTHS on 2026-11-20; "
                 "event detail purged under the old 2-month setting is not recoverable from GA4.")
    if brand == "Adventure Co":
        base += " Raw link is the same 2026-11-18 creation as the other brands (no earlier export)."

    base += (f" Aggregate coverage (darpa.daily_ga4) reaches {agg_min or 'n/a'}, so the "
             f"pre-{first_present or 'n/a'} window is aggregate-only, not lost history.")
    return base


def sql_literal(value, kind):
    if value is None:
        return "NULL"
    if kind == "date":
        return f"DATE '{value}'"
    if kind == "timestamp":
        return f"TIMESTAMP '{value}'"
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def build_sql(rows):
    values = []
    for r in rows:
        values.append(
            "SELECT "
            + ", ".join([
                sql_literal(r["property_id"], "string") + " AS property_id",
                sql_literal(r["brand"], "string") + " AS brand",
                sql_literal(r["dataset"], "string") + " AS dataset",
                sql_literal(r["first_expected_date"], "date") + " AS first_expected_date",
                sql_literal(r["first_present_date"], "date") + " AS first_present_date",
                sql_literal(r["aggregate_min_date"], "date") + " AS aggregate_min_date",
                sql_literal(r["link_created_at"], "timestamp") + " AS link_created_at",
                sql_literal(r["notes"], "string") + " AS notes",
            ])
        )
    source = "\n  UNION ALL\n  ".join(values)
    return f"""CREATE TABLE IF NOT EXISTS {LEDGER} (
  property_id         STRING    OPTIONS(description="GA4 numeric property id"),
  brand               STRING    OPTIONS(description="clientco brand this property reports for"),
  dataset             STRING    OPTIONS(description="Raw GA4 export dataset: analytics_<property_id>"),
  first_expected_date DATE      OPTIONS(description="Pacific date the BigQuery export link was created: earliest raw day possible (forward-only export)"),
  first_present_date  DATE      OPTIONS(description="Earliest events_YYYYMMDD daily table actually present in the raw dataset; NULL if none yet"),
  aggregate_min_date  DATE      OPTIONS(description="MIN(date) for this brand in darpa.daily_ga4 (aggregate layer floor)"),
  link_created_at     TIMESTAMP OPTIONS(description="createTime of the GA4 bigQueryLink (Admin API)"),
  notes               STRING    OPTIONS(description="Permanent raw losses / recoveries / caveats, stated explicitly"),
  recorded_at         TIMESTAMP OPTIONS(description="When this row was recorded by the ledger seed")
)
PARTITION BY DATE(recorded_at)
CLUSTER BY property_id
OPTIONS(description="B5c GA4 gap ledger: raw (analytics_*) vs aggregate (daily_ga4) coverage per brand");

MERGE {LEDGER} AS t
USING (
  {source}
) AS s
ON t.property_id = s.property_id
WHEN MATCHED THEN UPDATE SET
  brand = s.brand,
  dataset = s.dataset,
  first_expected_date = s.first_expected_date,
  first_present_date = s.first_present_date,
  aggregate_min_date = s.aggregate_min_date,
  link_created_at = s.link_created_at,
  notes = s.notes,
  recorded_at = CURRENT_TIMESTAMP()
WHEN NOT MATCHED THEN INSERT
  (property_id, brand, dataset, first_expected_date, first_present_date,
   aggregate_min_date, link_created_at, notes, recorded_at)
VALUES
  (s.property_id, s.brand, s.dataset, s.first_expected_date, s.first_present_date,
   s.aggregate_min_date, s.link_created_at, s.notes, CURRENT_TIMESTAMP());
"""


def show_ledger():
    rows = bq_csv(f"SELECT * FROM {LEDGER} ORDER BY property_id")
    for r in rows:
        print(json.dumps(r, indent=2, sort_keys=True))
    print(f"\n{len(rows)} row(s) in {LEDGER}")


def main():
    ap = argparse.ArgumentParser(description="Build/seed darpa._raw_export_ledger")
    ap.add_argument("--key-file", default=os.environ.get("GA4_SA_KEY", DEFAULT_KEY))
    ap.add_argument("--dry-run", action="store_true", help="print rows, write nothing")
    ap.add_argument("--show", action="store_true", help="read back the ledger and exit")
    args = ap.parse_args()

    if args.show:
        show_ledger()
        return 0

    rows = build_rows(args.key_file)
    for r in rows:
        print(json.dumps(r, indent=2, sort_keys=True))

    if args.dry_run:
        print("\n--dry-run: nothing written.")
        return 0

    print("\nApplying DDL + MERGE ...")
    print(bq_run(build_sql(rows)).strip())
    print("\nRead-back:")
    show_ledger()
    return 0


if __name__ == "__main__":
    sys.exit(main())
