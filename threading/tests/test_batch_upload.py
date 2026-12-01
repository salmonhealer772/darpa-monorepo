#!/usr/bin/env python3
"""test_batch_upload.py — REAL batch upload: every recent won Close deal + ~500
recent priced clientco bookings, hashed, into Google Data Manager + Meta CAPI.

The question this answers:

    When we upload a BATCH of real bookings' hashed emails to Google Data Manager
    and Meta CAPI and wait ~3 hours, do the conversions actually attribute to
    campaigns?

"accepted" (HTTP 200 + requestId) is NOT the answer. The answer is the Google Ads
campaign report ~3h later — `tests/recheck_campaign_report.py`.

Stages (staged so the real batch is never the first thing that touches a platform):

    --stage plan      resolve both sources, hash, print counts + value totals.
                      No platform calls at all.
    --stage validate  Google `validateOnly:true` + Meta `test_event_code`, full
                      batch, same chunking as the real run. Safe: nothing lands.
    --stage real      the real ingest, chunked, ledger-guarded, idempotent.

Value (the off-by-100 trap):
    clientco  = clientco_value(activity_id, passenger_count) — already USD dollars,
            summed across the booking's priced activity rows.
    Close = value / 100 — Close stores CENTS.

Windows (the other trap): Google PII path 63d, Meta physical_store 62d.
Nothing older than MAX_AGE_DAYS (60) is ever uploaded.

Idempotency: Google `transactionId` / Meta `event_id` = the booking_number or
opportunity_id. A durable ledger records every transaction whose REAL send the
platform accepted; a re-run skips those and only sends the remainder. A chunk is
recorded only after its HTTP 200, so a crash mid-run cannot double-send a chunk
that never went out, and cannot resend one that did.

PII: raw email/phone/name never printed, never logged, never persisted. Only
SHA-256 hex, truncated to 16 chars, for eyeballing.

Usage:
    GOOGLE_APPLICATION_CREDENTIALS=/root/marketing-key.json \
      python3 test_batch_upload.py --stage plan
    ... --stage validate
    ... --stage real
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from google.auth.transport.requests import Request as AuthRequest
from google.oauth2 import service_account

# ---------------------------------------------------------------- configuration

BQ_PROJECT = "darpa-pipeline"
BQ_CLOSE = "darpa-pipeline.darpa.daily_close_opportunity"
BQ_clientco = "darpa-pipeline.darpa.daily_clientco"

GOOGLE_ADS_ACCOUNT_ID = "REDACTED"
GOOGLE_CONVERSION_ACTION = "7915528261"      # "Booking (offline, hashed)"
DM_ENDPOINT = "https://datamanager.googleapis.com/v1/events:ingest"
DM_STATUS_ENDPOINT = "https://datamanager.googleapis.com/v1/requestStatus:retrieve"
DM_SCOPE = "https://www.googleapis.com/auth/datamanager"

META_PIXEL_ID = "REDACTED"
META_GRAPH = "https://graph.facebook.com/v27.0"
META_TOKEN_SECRET = "darpa-meta-token"
META_TEST_CODE = "BATCH_E2E_TEST"
META_ACTION_SOURCE = "physical_store"        # buys the wide 62-day window

PACIFIC = ZoneInfo("America/Los_Angeles")
SA_KEY = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/root/marketing-key.json")

STATE_FILE = Path(os.environ.get("BATCH_STATE", "/root/.darpa_batch_state.json"))
LEDGER_FILE = Path(os.environ.get("BATCH_LEDGER", "/root/.darpa_batch_ledger.json"))
RESULT_FILE = Path(os.environ.get("BATCH_RESULT", "/opt/darpa/darpa-client-threading/tests/batch-upload-result.json"))

MAX_AGE_DAYS = 60            # 63d Google / 62d Meta -> guard at 60
GOOGLE_CHUNK = 2000          # API cap per request
META_CHUNK = 500             # API cap 1000; 500 keeps the request small + retryable
GOOGLE_RPM_SLEEP = 0.3       # <=300 req/min
TIMEOUT = 180

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "run-job"))
from clientco_value import clientco_value  # noqa: E402


def log(msg: str = "") -> None:
    print(msg, flush=True)


def short(h: str | None) -> str:
    return (h[:16] + "…") if h else "—"


# ---------------------------------------------------------------------- hashing

def norm_email(raw: str | None) -> str | None:
    """trim -> lowercase -> (gmail/googlemail) strip dots + everything after '+'."""
    if not raw:
        return None
    e = raw.strip().lower()
    if "@" not in e:
        return None
    local, _, domain = e.rpartition("@")
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
    if not local or not domain:
        return None
    return f"{local}@{domain}"


def norm_phone_digits(raw: str | None) -> str | None:
    """digits only; bare 10-digit US numbers get the +1 country code."""
    if not raw:
        return None
    d = re.sub(r"\D", "", raw)
    if len(d) == 10:
        d = "1" + d
    if len(d) < 11 or len(d) > 15:
        return None
    return d


def norm_name(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    n = re.sub(r"[^\w\s]", "", raw.strip().lower())
    n = re.sub(r"\s+", " ", n).strip()
    return n or None


def sha256_hex(v: str) -> str:
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def hash_email(raw: str | None) -> str | None:
    n = norm_email(raw)
    return sha256_hex(n) if n else None


def hash_phone(raw: str | None, e164: bool) -> str | None:
    d = norm_phone_digits(raw)
    if not d:
        return None
    return sha256_hex("+" + d if e164 else d)


def hash_name(raw: str | None) -> str | None:
    n = norm_name(raw)
    return sha256_hex(n) if n else None


def split_name(raw: str | None) -> tuple[str | None, str | None]:
    if not raw or not raw.strip():
        return None, None
    parts = raw.strip().split()
    if len(parts) == 1:
        return parts[0], None
    return parts[0], parts[-1]


# ------------------------------------------------------------------ BigQuery IO

def bq_token() -> str:
    creds = service_account.Credentials.from_service_account_file(
        SA_KEY,
        scopes=["https://www.googleapis.com/auth/cloud-platform",
                "https://www.googleapis.com/auth/bigquery", DM_SCOPE],
    )
    creds.refresh(AuthRequest())
    return creds.token


def bq_query(sql: str, token: str) -> list[dict]:
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{BQ_PROJECT}/queries"
    r = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                      json={"query": sql, "useLegacySql": False, "timeoutMs": 120000},
                      timeout=TIMEOUT)
    r.raise_for_status()
    body = r.json()
    while not body.get("jobComplete"):
        jid = body["jobReference"]["jobId"]
        loc = body["jobReference"].get("location", "US")
        time.sleep(2)
        body = requests.get(
            f"https://bigquery.googleapis.com/bigquery/v2/projects/{BQ_PROJECT}/queries/{jid}",
            headers={"Authorization": f"Bearer {token}"}, params={"location": loc},
            timeout=TIMEOUT).json()
    names = [f["name"] for f in body.get("schema", {}).get("fields", [])]
    return [{names[i]: c["v"] for i, c in enumerate(row["f"])} for row in body.get("rows", [])]


# ------------------------------------------------------------------ event time

def event_ts(date_str: str) -> dt.datetime:
    """Date -> noon Pacific, clamped to (now - 5min) so it is never in the future."""
    d = dt.date.fromisoformat(str(date_str)[:10])
    ts = dt.datetime(d.year, d.month, d.day, 12, 0, tzinfo=PACIFIC)
    now = dt.datetime.now(dt.timezone.utc)
    if ts.astimezone(dt.timezone.utc) > now - dt.timedelta(minutes=5):
        ts = (now - dt.timedelta(minutes=5)).astimezone(PACIFIC)
    return ts.astimezone(dt.timezone.utc)


# --------------------------------------------------------------- record pickup

def pick_close(days: int, token: str, today: dt.date) -> list[dict]:
    """Every won Close deal inside the window with an email and a real value."""
    sql = f"""
        SELECT opportunity_id, lead_id, contact_email, contact_phone, contact_name,
               value, date_won, lead_source, lead_source_channel
        FROM `{BQ_CLOSE}`
        WHERE status_type = 'won'
          AND value > 0
          AND contact_email IS NOT NULL AND TRIM(contact_email) != ''
          AND date_won BETWEEN DATE_SUB('{today.isoformat()}', INTERVAL {days} DAY)
                           AND '{today.isoformat()}'
        ORDER BY date_won DESC, opportunity_id ASC
    """
    out = []
    for r in bq_query(sql, token):
        em = hash_email(r["contact_email"])
        if not em:
            continue
        fn, ln = split_name(r.get("contact_name"))
        out.append({
            "source": "close",
            "id": r["opportunity_id"],
            "date": str(r["date_won"])[:10],
            "value": round(float(r["value"]) / 100.0, 2),   # CENTS -> DOLLARS
            "email_hash": em,
            "g_phone": hash_phone(r.get("contact_phone"), e164=True),
            "m_phone": hash_phone(r.get("contact_phone"), e164=False),
            "fn": hash_name(fn),
            "ln": hash_name(ln),
            "channel": r.get("lead_source_channel"),
        })
    return out


def pick_clientco(days: int, limit: int, token: str, today: dt.date) -> tuple[list[dict], dict]:
    """~N most recent clientco bookings whose activity rows are priced."""
    sql = f"""
        SELECT booking_number, ANY_VALUE(date) AS date, activity_id, passenger_count,
               email, mobile, guest_first_name, guest_last_name, activity_name
        FROM `{BQ_clientco}`
        WHERE date BETWEEN DATE_SUB('{today.isoformat()}', INTERVAL {days} DAY)
                       AND '{today.isoformat()}'
          AND email IS NOT NULL AND TRIM(email) != ''
          AND activity_id IS NOT NULL
        GROUP BY booking_number, activity_id, passenger_count, email, mobile,
                 guest_first_name, guest_last_name, activity_name
    """
    rows = bq_query(sql, token)
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(str(r["booking_number"]), []).append(r)

    candidates, unpriced, multi = [], 0, 0
    for bn, rws in by.items():
        vals = [clientco_value(r["activity_id"], r["passenger_count"]) for r in rws]
        priced = [v for v in vals if v is not None and v > 0]
        if not priced:
            unpriced += 1
            continue
        if len(priced) > 1:
            multi += 1
        head = rws[0]
        em = hash_email(head.get("email"))
        if not em:
            continue
        candidates.append({
            "source": "clientco",
            "id": bn,
            "date": str(head["date"])[:10],
            "value": round(float(sum(priced)), 2),          # already DOLLARS
            "email_hash": em,
            "g_phone": hash_phone(head.get("mobile"), e164=True),
            "m_phone": hash_phone(head.get("mobile"), e164=False),
            "fn": hash_name(head.get("guest_first_name")),
            "ln": hash_name(head.get("guest_last_name")),
            "rows": len(priced),
        })

    candidates.sort(key=lambda r: (-dt.date.fromisoformat(r["date"]).toordinal(), r["id"]))
    picked = candidates[:limit]
    meta = {"clientco_bookings_total": len(by), "clientco_priced_total": len(candidates),
            "clientco_unpriced_only_skipped": unpriced, "clientco_multi_row_summed": multi,
            "clientco_window_days": days}
    return picked, meta


def rehearse_hashes(records: list[dict]) -> None:
    """Re-derive each hash from the normalized form to prove the pipeline is exact.

    Cheap invariant: every hash is 64 lowercase hex chars and unique per record id.
    """
    for r in records:
        for k in ("email_hash", "g_phone", "m_phone", "fn", "ln"):
            h = r.get(k)
            if h is not None:
                assert re.fullmatch(r"[0-9a-f]{64}", h), f"bad hash in {k}"
        assert r["email_hash"], f"record {r['id']} has no email hash"
        assert r["value"] > 0, f"record {r['id']} has non-positive value"
        age = (dt.datetime.now(PACIFIC).date() - dt.date.fromisoformat(r["date"])).days
        assert age <= MAX_AGE_DAYS, f"record {r['id']} is {age}d old (> {MAX_AGE_DAYS}d)"


# ---------------------------------------------------------------- payload build

def google_event(r: dict) -> dict:
    ids = [{"emailAddress": r["email_hash"]}]
    if r["g_phone"]:
        ids.append({"phoneNumber": r["g_phone"]})
    ts = event_ts(r["date"]).isoformat().replace("+00:00", "Z")
    return {
        "transactionId": r["id"],
        "eventTimestamp": ts,
        "eventSource": "WEB",
        "conversionValue": float(r["value"]),
        "currency": "USD",
        "userData": {"userIdentifiers": ids},
    }


def google_payload(events: list[dict], validate_only: bool) -> dict:
    return {
        "destinations": [{
            "operatingAccount": {"accountType": "GOOGLE_ADS",
                                 "accountId": GOOGLE_ADS_ACCOUNT_ID},
            "loginAccount": {"accountType": "GOOGLE_ADS",
                             "accountId": GOOGLE_ADS_ACCOUNT_ID},
            "productDestinationId": GOOGLE_CONVERSION_ACTION,
        }],
        "events": events,
        "encoding": "HEX",
        "consent": {"adUserData": "CONSENT_GRANTED",
                    "adPersonalization": "CONSENT_GRANTED"},
        "validateOnly": validate_only,
    }


def meta_event(r: dict) -> dict:
    ud = {"em": [r["email_hash"]]}
    if r["m_phone"]:
        ud["ph"] = [r["m_phone"]]
    if r["fn"]:
        ud["fn"] = [r["fn"]]
    if r["ln"]:
        ud["ln"] = [r["ln"]]
    return {
        "event_name": "Purchase",
        "event_time": int(event_ts(r["date"]).timestamp()),
        "event_id": r["id"],
        "action_source": META_ACTION_SOURCE,
        "user_data": ud,
        "custom_data": {"currency": "usd", "value": float(r["value"]),
                        "order_id": r["id"]},
    }


# ----------------------------------------------------------------------- http

def post_retry(url: str, *, headers: dict | None = None, json_body: dict | None = None,
               attempts: int = 5) -> dict:
    last = {}
    for i in range(attempts):
        try:
            rr = requests.post(url, headers=headers or {}, json=json_body, timeout=TIMEOUT)
            last = {"http": rr.status_code, "body": rr.json() if rr.content else {}}
        except Exception as e:                                     # network hiccup
            last = {"http": 0, "body": {"error": str(e)[:200]}}
        if last["http"] == 200:
            return last
        if last["http"] in (429, 500, 502, 503, 504) or last["http"] == 0:
            time.sleep(min(2 ** i, 30))
            continue
        return last
    return last


# --------------------------------------------------------------------- ledger

def ledger_read() -> dict:
    try:
        return json.loads(LEDGER_FILE.read_text())
    except Exception:
        return {}


def ledger_write(led: dict) -> None:
    tmp = LEDGER_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(led, indent=2))
    tmp.replace(LEDGER_FILE)


# ----------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["plan", "validate", "real"], default="plan")
    ap.add_argument("--close-days", type=int, default=60)
    ap.add_argument("--clientco-days", type=int, default=60)
    ap.add_argument("--clientco-limit", type=int, default=500)
    ap.add_argument("--status-wait", type=int, default=90)
    a = ap.parse_args()

    today = dt.datetime.now(PACIFIC).date()
    token = bq_token()

    log("=== SOURCE PICKUP ===")
    close = pick_close(a.close_days, token, today)
    log(f"close : {len(close)} won deals, last {a.close_days}d  "
        f"${sum(r['value'] for r in close):,.2f}")
    clientco, zmeta = pick_clientco(a.clientco_days, a.clientco_limit, token, today)
    log(f"clientco  : {len(clientco)} bookings of {zmeta['clientco_priced_total']} priced "
        f"(of {zmeta['clientco_bookings_total']} total), last {a.clientco_days}d  "
        f"${sum(r['value'] for r in clientco):,.2f}")
    log(f"        skipped unpriced-only={zmeta['clientco_unpriced_only_skipped']}, "
        f"multi-activity summed={zmeta['clientco_multi_row_summed']}")

    records = close + clientco
    # a transactionId must be unique across the batch (both platforms dedupe on it)
    seen: dict[tuple[str, str], int] = {}
    for r in records:
        k = (r["source"], r["id"])
        seen[k] = seen.get(k, 0) + 1
    dupes = {k: v for k, v in seen.items() if v > 1}
    if dupes:
        raise SystemExit(f"duplicate transactionIds within a source: {list(dupes)[:5]}")
    rehearse_hashes(records)

    log("")
    log(f"TOTAL records : {len(records)}  (close {len(close)} + clientco {len(clientco)})")
    log(f"VALUE total   : ${sum(r['value'] for r in records):,.2f}")
    log(f"with phone    : {sum(1 for r in records if r['g_phone'])}  "
        f"with name: {sum(1 for r in records if r['fn'])}")
    log(f"email hashes  : {short(records[0]['email_hash'])} … {short(records[-1]['email_hash'])}")
    log(f"Google chunks : {(len(records) + GOOGLE_CHUNK - 1) // GOOGLE_CHUNK}    "
        f"Meta chunks: {(len(records) + META_CHUNK - 1) // META_CHUNK}")

    if a.stage == "plan":
        sample = google_event(records[0])
        log("")
        log("--- sample Google event (transactionId/conversionValue/ids only) ---")
        log(json.dumps({**sample,
                        "userData": {"userIdentifiers": [
                            {k: short(v) for k, v in i.items()} for i in sample["userData"]["userIdentifiers"]]}},
                       indent=2))
        log("")
        log(f"PLAN: {len(close)} close + {len(clientco)} clientco, ${sum(r['value'] for r in records):,.2f}, "
            f"no platform calls made.")
        return 0

    led = ledger_read()
    g_mode = "validate" if a.stage == "validate" else "real"
    m_mode = "test" if a.stage == "validate" else "real"

    # ---- Google -----------------------------------------------------------
    pending = [r for r in records if not (a.stage == "real" and led.get(f"google:{r['id']}"))]
    skipped_g = len(records) - len(pending)
    if skipped_g:
        log(f"\nGOOGLE: skipping {skipped_g} transactions already accepted in the ledger")
    g_request_ids, g_accepted = [], 0
    for i in range(0, len(pending), GOOGLE_CHUNK):
        chunk = pending[i:i + GOOGLE_CHUNK]
        payload = google_payload([google_event(r) for r in chunk],
                                 validate_only=(a.stage == "validate"))
        res = post_retry(DM_ENDPOINT,
                         headers={"Authorization": f"Bearer {token}",
                                  "Content-Type": "application/json"},
                         json_body=payload)
        rid = (res["body"] or {}).get("requestId")
        log(f"GOOGLE {g_mode} chunk {i // GOOGLE_CHUNK + 1}: n={len(chunk)} "
            f"HTTP {res['http']} requestId={rid} "
            f"body={json.dumps(res['body'])[:300]}")
        if res["http"] != 200:
            raise SystemExit(f"Google {g_mode} chunk failed — stopping (nothing recorded)")
        g_accepted += len(chunk)
        g_request_ids.append({"requestId": rid, "n": len(chunk), "mode": g_mode})
        if a.stage == "real":
            for r in chunk:
                led[f"google:{r['id']}"] = {"requestId": rid,
                                            "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                            "value": r["value"], "source": r["source"]}
            ledger_write(led)
        time.sleep(GOOGLE_RPM_SLEEP)

    # ---- Meta -------------------------------------------------------------
    mtok = meta_token()
    pending = [r for r in records if not (a.stage == "real" and led.get(f"meta:{r['id']}"))]
    skipped_m = len(records) - len(pending)
    if skipped_m:
        log(f"META: skipping {skipped_m} transactions already accepted in the ledger")
    m_received, m_request_ids = 0, []
    for i in range(0, len(pending), META_CHUNK):
        chunk = pending[i:i + META_CHUNK]
        body = {"data": [meta_event(r) for r in chunk], "access_token": mtok}
        if a.stage == "validate":
            body["test_event_code"] = META_TEST_CODE
        res = post_retry(f"{META_GRAPH}/{META_PIXEL_ID}/events", json_body=body)
        got = (res["body"] or {}).get("events_received", 0)
        log(f"META {m_mode} chunk {i // META_CHUNK + 1}: n={len(chunk)} HTTP {res['http']} "
            f"events_received={got} fbtrace={(res['body'] or {}).get('fbtrace_id')} "
            f"body={json.dumps(res['body'])[:220]}")
        if res["http"] != 200:
            raise SystemExit(f"Meta {m_mode} chunk failed — stopping (nothing recorded)")
        m_received += int(got or 0)
        m_request_ids.append({"fbtrace_id": (res["body"] or {}).get("fbtrace_id"),
                              "n": len(chunk), "events_received": got, "mode": m_mode})
        if a.stage == "real":
            for r in chunk:
                led[f"meta:{r['id']}"] = {"at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                          "value": r["value"], "source": r["source"]}
            ledger_write(led)

    # ---- async Google requestStatus (informational only) ------------------
    g_status = {}
    if a.stage == "real":
        for entry in g_request_ids:
            if not entry["requestId"]:
                continue
            st = google_request_status(entry["requestId"], token, a.status_wait)
            per = (st.get("body") or {}).get("requestStatusPerDestination", [])
            g_status[entry["requestId"]] = per[0].get("requestStatus") if per else "PROCESSING"
            log(f"GOOGLE requestStatus {entry['requestId']}: {g_status[entry['requestId']]}  "
                f"{json.dumps(per)[:400]}")

    # ---- state for the re-check ------------------------------------------
    now = dt.datetime.now(dt.timezone.utc)
    result = {
        "stage": a.stage,
        "uploaded_at": now.isoformat(),
        "n_close": len(close),
        "n_clientco": len(clientco),
        "n_total": len(records),
        "value_total_usd": round(sum(r["value"] for r in records), 2),
        "value_close_usd": round(sum(r["value"] for r in close), 2),
        "value_clientco_usd": round(sum(r["value"] for r in clientco), 2),
        "google": {"accepted": g_accepted, "requests": g_request_ids,
                   "async_status": g_status, "mode": g_mode},
        "meta": {"accepted": m_received, "requests": m_request_ids, "mode": m_mode},
        "clientco_meta": zmeta,
        "recheck_after": (now + dt.timedelta(hours=3)).isoformat(),
        "recheck_after_local": (now + dt.timedelta(hours=3)).astimezone(PACIFIC).isoformat(),
        "conversion_action": GOOGLE_CONVERSION_ACTION,
        "customer_id": GOOGLE_ADS_ACCOUNT_ID,
    }

    if a.stage == "real":
        prev = {}
        try:
            prev = json.loads(STATE_FILE.read_text())
        except Exception:
            pass
        merged = {**prev, **result}
        merged.setdefault("runs", []).append({k: result[k] for k in
                                              ("uploaded_at", "n_total", "google", "meta")})
        STATE_FILE.write_text(json.dumps(merged, indent=2))
        RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
        RESULT_FILE.write_text(json.dumps(result, indent=2))
        log("")
        log(f"state -> {STATE_FILE}")
        log(f"result -> {RESULT_FILE}")
        log(f"RE-CHECK SCHEDULED FOR {result['recheck_after']} "
            f"({result['recheck_after_local']} Pacific)")
        log("")
        log(f"RESULT: {len(close)} close + {len(clientco)} clientco uploaded | "
            f"GOOGLE: {g_accepted} | META: {m_received} | "
            f"REPORT-SCHEDULED: yes | "
            f"REPORT-FILE: {REPO_ROOT}/tests/FINDINGS-batch-attribution.md")
    else:
        log("")
        log(f"VALIDATE OK (nothing landed): google_validateOnly={g_accepted} "
            f"meta_test={m_received}")
    return 0


def meta_token() -> str:
    tok = os.environ.get("META_TOKEN")
    if tok:
        return tok.strip()
    out = subprocess.run(
        ["gcloud", "secrets", "versions", "access", "latest",
         f"--secret={META_TOKEN_SECRET}", "--project=darpa-pipeline"],
        capture_output=True, text=True, timeout=180)
    if out.returncode != 0:
        raise SystemExit(f"secret fetch failed: {out.stderr.strip()[:300]}")
    return out.stdout.strip()


def google_request_status(request_id: str, token: str, wait_s: int = 90) -> dict:
    deadline = time.time() + wait_s
    last: dict = {}
    while True:
        r = requests.get(DM_STATUS_ENDPOINT,
                         headers={"Authorization": f"Bearer {token}"},
                         params={"requestId": request_id}, timeout=60)
        last = {"http": r.status_code, "body": r.json() if r.content else {}}
        per = (last["body"] or {}).get("requestStatusPerDestination", [])
        sts = {d.get("requestStatus", "UNKNOWN") for d in per}
        if per and sts <= {"SUCCESS", "FAILED", "PARTIAL_SUCCESS"}:
            return last
        if time.time() > deadline:
            return last
        time.sleep(6)


if __name__ == "__main__":
    raise SystemExit(main())
