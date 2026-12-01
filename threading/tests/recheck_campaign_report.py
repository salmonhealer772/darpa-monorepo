#!/usr/bin/env python3
"""recheck_campaign_report.py — the attribution evidence, ~3h after upload.

The upload scripts can only tell you "accepted". They cannot tell you whether the
hashed identity actually MATCHED a Google user and ATTRIBUTED to a campaign. The
only source of truth for that is the Google Ads campaign report:

    SELECT campaign.name, segments.conversion_action,
           metrics.conversions, metrics.conversions_value
    FROM campaign WHERE segments.date DURING LAST_30_DAYS

This script runs that query against customer REDACTED, isolates the conversion
action we uploaded to (7915528261 — "Booking (offline, hashed)"), diffs it against
the pre-upload baseline, and APPENDS the observation to:

    tests/campaign-report-log.jsonl          (machine-readable, one line per check)
    tests/FINDINGS-batch-attribution.md      (a markdown table row, under the log)

It is meant to be run by cron every ~20 minutes. It self-gates: it exits 0 with no
work until `recheck_after` in the state file (upload time + 3h) has passed, and it
stops acting 24h later so a forgotten crontab cannot run forever. `--force` runs a
check immediately regardless of the gate.

Usage:
    python3 recheck_campaign_report.py                 # cron: gated
    python3 recheck_campaign_report.py --baseline      # record pre-upload state
    python3 recheck_campaign_report.py --force         # check now
    python3 recheck_campaign_report.py --force --print # ...and print the table
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import requests
from google.auth.transport.requests import Request as AuthRequest
from google.oauth2 import service_account

CUSTOMER_ID = "REDACTED"
CONVERSION_ACTION_ID = "7915528261"        # "Booking (offline, hashed)"
ADS_VERSION = os.environ.get("ADS_API_VERSION", "v23")
SA_KEY = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/root/marketing-key.json")

TESTS_DIR = Path(__file__).resolve().parent
STATE_FILE = Path(os.environ.get("BATCH_STATE", "/root/.darpa_batch_state.json"))
LOG_JSONL = TESTS_DIR / "campaign-report-log.jsonl"
BASELINE_FILE = TESTS_DIR / "campaign-report-baseline.json"
FINDINGS = TESTS_DIR / "FINDINGS-batch-attribution.md"

REPORT_QUERY = """
    SELECT campaign.name, segments.conversion_action,
           metrics.conversions, metrics.conversions_value
    FROM campaign
    WHERE segments.date DURING LAST_30_DAYS
"""


def log(msg: str = "") -> None:
    print(msg, flush=True)


def ads_token() -> str:
    creds = service_account.Credentials.from_service_account_file(
        SA_KEY, scopes=["https://www.googleapis.com/auth/adwords"])
    creds.refresh(AuthRequest())
    return creds.token


def google_async_states(state: dict) -> dict:
    """One-shot read of each ingest request's async status.

    This is the intermediate signal, NOT the answer: a request going SUCCESS means
    Google finished *processing* the payload — it still says nothing about whether
    the identity matched a user or attributed to a campaign. Only the campaign
    report answers that, so both get recorded side by side.
    """
    reqs = ((state.get("google") or {}).get("requests") or [])
    rids = [r.get("requestId") for r in reqs if r.get("requestId")]
    if not rids:
        return {}
    creds = service_account.Credentials.from_service_account_file(
        SA_KEY, scopes=["https://www.googleapis.com/auth/datamanager"])
    creds.refresh(AuthRequest())
    out = {}
    for rid in rids:
        try:
            r = requests.get(
                "https://datamanager.googleapis.com/v1/requestStatus:retrieve",
                headers={"Authorization": f"Bearer {creds.token}"},
                params={"requestId": rid}, timeout=60)
            per = (r.json() or {}).get("requestStatusPerDestination", [])
            out[rid] = per[0].get("requestStatus") if per else f"HTTP_{r.status_code}"
        except Exception as e:                                   # never block the check
            out[rid] = f"ERR:{str(e)[:60]}"
    return out


def search_stream(query: str, token: str) -> list[dict]:
    url = (f"https://googleads.googleapis.com/{ADS_VERSION}/customers/"
           f"{CUSTOMER_ID}/googleAds:searchStream")
    r = requests.post(url,
                      headers={"Authorization": f"Bearer {token}",
                               "Content-Type": "application/json"},
                      json={"query": query}, timeout=180)
    if r.status_code != 200:
        raise SystemExit(f"Ads API HTTP {r.status_code}: {r.text[:600]}")
    rows: list[dict] = []
    for chunk in r.json():
        for res in chunk.get("results", []):
            rows.append({
                "campaign": (res.get("campaign") or {}).get("name", "(none)"),
                "conversion_action": (res.get("segments") or {}).get("conversionAction", ""),
                "conversions": float((res.get("metrics") or {}).get("conversions", 0) or 0),
                "conversions_value": float(
                    (res.get("metrics") or {}).get("conversionsValue", 0) or 0),
            })
    return rows


def action_id(seg: str) -> str:
    """'customers/REDACTED/conversionActions/7915528261' -> '7915528261'."""
    return (seg or "").rstrip("/").rsplit("/", 1)[-1]


def summarize(rows: list[dict]) -> dict:
    ours = [r for r in rows if action_id(r["conversion_action"]) == CONVERSION_ACTION_ID]
    by_campaign = {}
    for r in ours:
        b = by_campaign.setdefault(r["campaign"], {"conversions": 0.0, "value": 0.0})
        b["conversions"] += r["conversions"]
        b["value"] += r["conversions_value"]
    return {
        "rows": len(rows),
        "actions_in_report": len({action_id(r["conversion_action"]) for r in rows}),
        "our_rows": len(ours),
        "our_conversions": round(sum(r["conversions"] for r in ours), 6),
        "our_value": round(sum(r["conversions_value"] for r in ours), 2),
        "our_campaigns": by_campaign,
        "account_conversions": round(sum(r["conversions"] for r in rows), 6),
        "account_value": round(sum(r["conversions_value"] for r in rows), 2),
    }


def read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def read_baseline() -> dict:
    try:
        return json.loads(BASELINE_FILE.read_text())
    except Exception:
        return {"our_conversions": 0.0, "our_value": 0.0, "our_campaigns": {}}


def append_findings_row(row: dict) -> None:
    if not FINDINGS.exists():
        return
    asyncs = ",".join(sorted(set((row.get("google_async_status") or {}).values()))) or "—"
    line = (f"| {row['checked_at'][:19].replace('T', ' ')}Z | {row['check_index']} | "
            f"{asyncs} | "
            f"{row['our_conversions']:.2f} | ${row['our_value']:,.2f} | "
            f"{row['account_conversions']:.2f} | {row['delta_conversions']:+.2f} | "
            f"{row['delta_value']:+,.2f} | "
            f"{('yes' if row['our_conversions'] > 0 else 'no')} |\n")
    with FINDINGS.open("a") as f:
        f.write(line)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="ignore the 3h gate")
    ap.add_argument("--baseline", action="store_true", help="record pre-upload baseline and exit")
    ap.add_argument("--print", dest="show", action="store_true", help="print the full table")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    state = read_state()
    now = dt.datetime.now(dt.timezone.utc)

    if a.baseline:
        rows = search_stream(REPORT_QUERY, ads_token())
        s = summarize(rows)
        BASELINE_FILE.write_text(json.dumps(
            {**s, "captured_at": now.isoformat(), "query": REPORT_QUERY.strip()},
            indent=2))
        log(f"baseline captured: our-action conversions={s['our_conversions']} "
            f"value=${s['our_value']:,.2f} across {s['our_rows']} campaign rows "
            f"(account total {s['account_conversions']:.2f}) -> {BASELINE_FILE}")
        return 0

    # ---- gate: nothing to do until 3h after the real upload -----------------
    if not a.force:
        if not state.get("recheck_after"):
            if not a.quiet:
                log(f"gate: no upload state at {STATE_FILE} — nothing to re-check yet")
            return 0
        start = dt.datetime.fromisoformat(state["recheck_after"])
        if now < start:
            if not a.quiet:
                log(f"gate: too early — re-check opens {start.isoformat()} "
                    f"({(start - now).total_seconds() / 3600:.2f}h from now)")
            return 0
        if now > start + dt.timedelta(hours=24):
            if not a.quiet:
                log(f"gate: window closed {start.isoformat()} + 24h — not writing")
            return 0

    rows = search_stream(REPORT_QUERY, ads_token())
    s = summarize(rows)
    base = read_baseline()
    async_states = google_async_states(state)

    delta_c = round(s["our_conversions"] - float(base.get("our_conversions") or 0), 6)
    delta_v = round(s["our_value"] - float(base.get("our_value") or 0), 2)

    n_checks = 0
    if LOG_JSONL.exists():
        n_checks = sum(1 for _ in LOG_JSONL.open())

    row = {
        **s,
        "checked_at": now.isoformat(),
        "check_index": n_checks + 1,
        "delta_conversions": delta_c,
        "delta_value": delta_v,
        "baseline_conversions": base.get("our_conversions"),
        "baseline_captured_at": base.get("captured_at"),
        "uploaded_at": state.get("uploaded_at"),
        "google_async_status": async_states,
        "conversion_action": CONVERSION_ACTION_ID,
        "query": REPORT_QUERY.strip(),
    }
    with LOG_JSONL.open("a") as f:
        f.write(json.dumps(row) + "\n")
    append_findings_row(row)

    if not a.quiet:
        log(f"check #{row['check_index']} @ {row['checked_at'][:19]}Z")
        log(f"  our action ({CONVERSION_ACTION_ID}): "
            f"{s['our_conversions']:.2f} conv / ${s['our_value']:,.2f} "
            f"across {s['our_rows']} campaign rows")
        log(f"  delta vs baseline: {delta_c:+.2f} conv / {delta_v:+,.2f} USD")
        log(f"  account total: {s['account_conversions']:.2f} conv / ${s['account_value']:,.2f}")
        if async_states:
            log(f"  google ingest async: {json.dumps(async_states)}")
        if a.show:
            log("")
            log(f"  {'campaign':<38} {'conversions':>12} {'value':>14}")
            for camp, v in sorted(s["our_campaigns"].items(), key=lambda kv: -kv[1]["conversions"]):
                log(f"  {camp[:38]:<38} {v['conversions']:>12.2f} {v['value']:>14,.2f}")
            if not s["our_campaigns"]:
                log("  (no rows for our conversion action yet — not attributed)")
        log(f"  fingerprint: {json.dumps({k: s[k] for k in ('our_conversions','our_value','account_conversions')}, sort_keys=True)}")

    # machine-readable summary for the cron wrapper (drives "push only on change").
    # Deliberately scoped to OUR action: the account-wide total moves constantly
    # with live ad traffic and would commit every 20 min for no reason.
    print(json.dumps({"our_conversions": s["our_conversions"], "our_value": s["our_value"],
                      "our_rows": s["our_rows"], "check_index": row["check_index"]},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
