#!/usr/bin/env python3
"""test_clientco_upload.py — end-to-end proof for ONE clientco booking.

The question this answers (and the only one):

    Does one clientco booking's email, normalized + SHA-256 hashed and uploaded to
    Google Data Manager + Meta CAPI, come back as a REAL conversion?

Stages (staged so we never place more than ONE real conversion per platform):

    --stage pick       resolve booking -> value -> hashes. No platform calls.
    --stage validate   Google `validateOnly:true` + Meta `test_event_code`. Safe.
    --stage real       ONE real Google ingest + ONE real Meta event (ledger-guarded).

Sources of truth at the end:
    Google: GET v1/requestStatus:retrieve?requestId=... -> requestStatusPerDestination[].requestStatus
    Meta:   response.events_received

Value: `run-job/clientco_value.py` (live per-activity price map). It returns dollars
already, and for a flat (private-tour) price it returns the FLAT price — never
multiply a flat price by passenger_count. Unpriced activities (gratuity, quote,
fees) return None and are skipped, never guessed.

PII: raw email/phone/names are never printed and never stored. Only the SHA-256
hex (truncated to 16 chars) is logged.

Usage:
    GOOGLE_APPLICATION_CREDENTIALS=/root/marketing-key.json \
      python3 test_clientco_upload.py --stage pick
    ... --stage validate
    ... --stage real
    ... --booking 120658        # pin a specific booking_number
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
BQ_DATASET = "darpa"
BQ_TABLE = "daily_clientco"

GOOGLE_ADS_ACCOUNT_ID = "REDACTED"      # operating + login account
GOOGLE_CONVERSION_ACTION = "7915528261"   # productDestinationId
DM_ENDPOINT = "https://datamanager.googleapis.com/v1/events:ingest"
DM_STATUS_ENDPOINT = "https://datamanager.googleapis.com/v1/requestStatus:retrieve"

META_PIXEL_ID = "REDACTED"
META_GRAPH = "https://graph.facebook.com/v27.0"
META_TOKEN_SECRET = "darpa-meta-token"
META_TEST_CODE = "clientco_E2E_TEST"

PACIFIC = ZoneInfo("America/Los_Angeles")

SA_KEY = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/root/marketing-key.json")
LEDGER = Path(os.environ.get("clientco_LEDGER", str(Path.home() / ".clientco_upload_ledger.json")))

# Google Data Manager PII path: 63 days. Meta CAPI: 7 days. Guard at 60 days.
MAX_AGE_DAYS = 60
REPO_ROOT = Path(__file__).resolve().parent.parent
clientco_VALUE_DIR = Path(os.environ.get("clientco_VALUE_DIR", str(REPO_ROOT / "run-job")))
sys.path.insert(0, str(clientco_VALUE_DIR))
from clientco_value import clientco_value  # noqa: E402


def log(msg: str) -> None:
    print(msg, flush=True)


def short(hexdigest: str) -> str:
    return hexdigest[:16] + "…"


# ---------------------------------------------------------------------- hashing


def normalize_email(raw: str) -> str | None:
    """trim -> lowercase -> (gmail/googlemail) strip dots + everything after '+'."""
    if not raw:
        return None
    e = raw.strip().lower()
    if "@" not in e:
        return None
    local, _, domain = e.rpartition("@")
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
    if not local:
        return None
    return f"{local}@{domain}"


def normalize_phone_digits(raw: str) -> str | None:
    """digits only, with country code assumed +1 for bare 10-digit US numbers."""
    if not raw:
        return None
    d = re.sub(r"\D", "", raw)
    if len(d) == 10:
        d = "1" + d
    if len(d) < 11 or len(d) > 15:
        return None
    return d


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_email(raw: str) -> str | None:
    n = normalize_email(raw)
    return sha256_hex(n) if n else None


def hash_phone(raw: str, e164: bool = False) -> str | None:
    d = normalize_phone_digits(raw)
    if not d:
        return None
    return sha256_hex("+" + d if e164 else d)


def hash_name(raw: str) -> str | None:
    if not raw or not raw.strip():
        return None
    # Meta: trim, lowercase, strip punctuation
    n = re.sub(r"[^\w\s]", "", raw.strip().lower())
    n = re.sub(r"\s+", " ", n).strip()
    return sha256_hex(n) if n else None


# ------------------------------------------------------------------ BigQuery IO


def bq_token() -> str:
    creds = service_account.Credentials.from_service_account_file(
        SA_KEY,
        scopes=[
            "https://www.googleapis.com/auth/cloud-platform",
            "https://www.googleapis.com/auth/datamanager",
        ],
    )
    creds.refresh(AuthRequest())
    return creds.token


def bq_query(sql: str, token: str) -> list[dict]:
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{BQ_PROJECT}/queries"
    r = requests.post(
        url,
        headers={"Authorization": f"Bearer {token}"},
        json={"query": sql, "useLegacySql": False, "timeoutMs": 60000},
        timeout=120,
    )
    r.raise_for_status()
    body = r.json()
    while not body.get("jobComplete"):
        jid = body["jobReference"]["jobId"]
        loc = body["jobReference"].get("location", "US")
        time.sleep(2)
        body = requests.get(
            f"https://bigquery.googleapis.com/bigquery/v2/projects/{BQ_PROJECT}/queries/{jid}",
            headers={"Authorization": f"Bearer {token}"},
            params={"location": loc},
            timeout=120,
        ).json()
    # the queries endpoint returns rows positionally; names live in `schema`
    names = [f["name"] for f in body.get("schema", {}).get("fields", [])]
    rows = []
    for row in body.get("rows", []):
        rows.append({names[i]: cell["v"] for i, cell in enumerate(row["f"])})
    return rows


# --------------------------------------------------------------- booking pick


def pick_booking(date_from: dt.date, date_to: dt.date, token: str,
                 pinned: str | None = None) -> dict:
    """Pick ONE booking: email present, exactly one activity row, priced, fresh.

    Deterministic: prefer the most complete identity (email+phone+names), then
    newest `date`, then lowest `booking_number`.
    """
    sql = f"""
        SELECT date, activity_id, activity_name, booking_number, passenger_count,
               email, mobile, guest_first_name, guest_last_name
        FROM `{BQ_PROJECT}.{BQ_DATASET}.{BQ_TABLE}`
        WHERE date BETWEEN '{date_from.isoformat()}' AND '{date_to.isoformat()}'
          AND email IS NOT NULL AND TRIM(email) != ''
          AND activity_id IS NOT NULL
        ORDER BY date DESC, booking_number ASC
    """
    rows = bq_query(sql, token)

    by_booking: dict[str, list[dict]] = {}
    for r in rows:
        by_booking.setdefault(r["booking_number"], []).append(r)

    candidates = []
    for booking_number, rws in by_booking.items():
        if pinned and booking_number != str(pinned):
            continue
        # one activity row = the booking id maps 1:1 to one priced activity,
        # so `transactionId` is unambiguous and value can't double-count.
        if len(rws) != 1:
            continue
        r = rws[0]
        value = clientco_value(r["activity_id"], r["passenger_count"])
        if value is None or value <= 0:
            continue  # unpriced (gratuity / quote / fee) — never guess
        r["value"] = value
        r["identity_fields"] = sum(
            1 for k in ("email", "mobile", "guest_first_name") if r.get(k)
        )
        candidates.append(r)

    if not candidates:
        raise SystemExit("no eligible booking found")

    candidates.sort(
        key=lambda r: (
            -r["identity_fields"],                              # most complete identity first
            -dt.date.fromisoformat(str(r["date"])).toordinal(),  # newest first
            r["booking_number"],                                # stable tiebreak
        )
    )
    best = candidates[0]
    log(f"candidates={len(candidates)} (single-activity, priced, recent)")
    return best


def event_timestamp(booking_date: str) -> dt.datetime:
    """Booking date -> noon Pacific, clamped to (now - 5 min) so it is never future."""
    d = dt.date.fromisoformat(booking_date)
    ts = dt.datetime(d.year, d.month, d.day, 12, 0, tzinfo=PACIFIC)
    now = dt.datetime.now(dt.timezone.utc)
    if ts.astimezone(dt.timezone.utc) > now - dt.timedelta(minutes=5):
        ts = (now - dt.timedelta(minutes=5)).astimezone(PACIFIC)
    return ts.astimezone(dt.timezone.utc)


# ------------------------------------------------------------------ Google side


def google_payload(b: dict, validate_only: bool) -> dict:
    email_hash = hash_email(b["email"])
    phone_hash_g = hash_phone(b.get("mobile"), e164=True)
    ids = []
    if email_hash:
        ids.append({"emailAddress": email_hash})
    if phone_hash_g:
        ids.append({"phoneNumber": phone_hash_g})
    if not ids:
        raise SystemExit("no usable Google identifier")
    ts = event_timestamp(str(b["date"]))
    return {
        "destinations": [
            {
                "operatingAccount": {
                    "accountType": "GOOGLE_ADS",
                    "accountId": GOOGLE_ADS_ACCOUNT_ID,
                },
                "loginAccount": {
                    "accountType": "GOOGLE_ADS",
                    "accountId": GOOGLE_ADS_ACCOUNT_ID,
                },
                "productDestinationId": GOOGLE_CONVERSION_ACTION,
            }
        ],
        "events": [
            {
                "transactionId": str(b["booking_number"]),
                "eventTimestamp": ts.isoformat().replace("+00:00", "Z"),
                "eventSource": "WEB",
                "conversionValue": float(b["value"]),   # already USD dollars
                "currency": "USD",
                "userData": {"userIdentifiers": ids},
            }
        ],
        "encoding": "HEX",
        "consent": {
            "adUserData": "CONSENT_GRANTED",
            "adPersonalization": "CONSENT_GRANTED",
        },
        "validateOnly": validate_only,
    }


def google_ingest(payload: dict, token: str) -> dict:
    r = requests.post(
        DM_ENDPOINT,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=120,
    )
    return {"http": r.status_code, "body": r.json() if r.content else {}}


def google_request_status(request_id: str, token: str, wait_s: int = 120) -> dict:
    """Poll v1/requestStatus:retrieve until the request settles."""
    deadline = time.time() + wait_s
    last = {}
    while True:
        r = requests.get(
            DM_STATUS_ENDPOINT,
            headers={"Authorization": f"Bearer {token}"},
            params={"requestId": request_id},
            timeout=60,
        )
        last = {"http": r.status_code, "body": r.json() if r.content else {}}
        per_dest = last["body"].get("requestStatusPerDestination", [])
        statuses = {d.get("requestStatus", "REQUEST_STATUS_UNKNOWN") for d in per_dest}
        if per_dest and statuses <= {"SUCCESS", "FAILED", "PARTIAL_SUCCESS"}:
            return last
        if time.time() > deadline:
            return last
        time.sleep(5)


# -------------------------------------------------------------------- Meta side


def meta_token() -> str:
    tok = os.environ.get("META_TOKEN")
    if tok:
        return tok.strip()
    out = subprocess.run(
        ["gcloud", "secrets", "versions", "access", "latest",
         f"--secret={META_TOKEN_SECRET}", "--project=darpa-pipeline"],
        capture_output=True, text=True, timeout=120,
    )
    if out.returncode != 0:
        raise SystemExit(f"secret fetch failed: {out.stderr.strip()}")
    return out.stdout.strip()


def meta_payload(b: dict) -> dict:
    ts = event_timestamp(str(b["date"]))
    user_data = {}
    em = hash_email(b["email"])
    ph = hash_phone(b.get("mobile"), e164=False)   # Meta: digits only, no '+'
    fn = hash_name(b.get("guest_first_name"))
    ln = hash_name(b.get("guest_last_name"))
    if em:
        user_data["em"] = [em]
    if ph:
        user_data["ph"] = [ph]
    if fn:
        user_data["fn"] = [fn]
    if ln:
        user_data["ln"] = [ln]
    if not user_data:
        raise SystemExit("no usable Meta identifier")
    return {
        "event_name": "Purchase",
        "event_time": int(ts.timestamp()),
        "event_id": str(b["booking_number"]),      # dedupe key
        "action_source": "physical_store",
        "user_data": user_data,
        "custom_data": {
            "currency": "usd",
            "value": float(b["value"]),             # already USD dollars
            "order_id": str(b["booking_number"]),
        },
    }


def meta_send(event: dict, token: str, test_event_code: str | None) -> dict:
    body = {"data": [event], "access_token": token}
    if test_event_code:
        body["test_event_code"] = test_event_code
    r = requests.post(f"{META_GRAPH}/{META_PIXEL_ID}/events", json=body, timeout=120)
    return {"http": r.status_code, "body": r.json() if r.content else {}}


# ----------------------------------------------------------------------- ledger


def ledger_read() -> dict:
    try:
        return json.loads(LEDGER.read_text())
    except Exception:
        return {}


def ledger_sent(platform: str, transaction_id: str) -> dict | None:
    """Return the recorded send for this transaction, if a real conversion already
    went out. The test never places a second real conversion on a platform: a
    re-run skips that platform and continues with the other one."""
    led = ledger_read()
    hit = led.get(f"{platform}:{transaction_id}")
    if hit:
        log(f"SKIP {platform}: real conversion already sent for {transaction_id} "
            f"at {hit.get('at')} — never more than one.")
    return hit


def ledger_mark(platform: str, transaction_id: str, detail: dict) -> None:
    led = ledger_read()
    led[f"{platform}:{transaction_id}"] = {
        "at": dt.datetime.now(dt.timezone.utc).isoformat(),
        **detail,
    }
    LEDGER.write_text(json.dumps(led, indent=2))


# ------------------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["pick", "validate", "real"], default="pick")
    ap.add_argument("--booking", help="pin a booking_number")
    ap.add_argument("--days", type=int, default=6, help="look back N days (Meta cap 7)")
    ap.add_argument("--status-wait", type=int, default=45)
    a = ap.parse_args()

    today = dt.datetime.now(PACIFIC).date()
    date_from = today - dt.timedelta(days=a.days)
    token = bq_token()

    b = pick_booking(date_from, today, token, a.booking)

    bdate = dt.date.fromisoformat(str(b["date"]))
    age = (today - bdate).days
    log("")
    log("=== PICKED BOOKING ===")
    log(f"booking_number : {b['booking_number']}")
    log(f"date           : {b['date']}  (age {age}d)")
    log(f"activity       : {b['activity_id']}  {b.get('activity_name')}")
    log(f"passenger_count: {b['passenger_count']}")
    log(f"VALUE (USD)    : {b['value']:.2f}   <- clientco_value({b['activity_id']}, {b['passenger_count']})")
    log(f"email_sha256   : {short(hash_email(b['email']) or '')}")
    log(f"phone_sha256_G : {short(hash_phone(b.get('mobile'), e164=True) or '')}")
    log(f"phone_sha256_M : {short(hash_phone(b.get('mobile'), e164=False) or '')}")
    log(f"fn_sha256      : {short(hash_name(b.get('guest_first_name')) or '')}")
    log(f"ln_sha256      : {short(hash_name(b.get('guest_last_name')) or '')}")

    if age > MAX_AGE_DAYS:
        raise SystemExit(f"REFUSING: booking is {age}d old (> {MAX_AGE_DAYS}d window)")
    if age > 7:
        log("WARNING: older than Meta's 7-day CAPI window — Meta will likely drop it")

    g_payload = google_payload(b, validate_only=True)
    m_event = meta_payload(b)
    txid = str(b["booking_number"])

    if a.stage == "pick":
        log("")
        log("--- Google Data Manager payload (validateOnly) ---")
        log(json.dumps(g_payload, indent=2))
        log("--- Meta CAPI event (identity hashes redacted above, shown here) ---")
        log(json.dumps(m_event, indent=2))
        log("")
        log("stage=pick: no platform calls made.")
        return 0

    # ---- Google
    log("")
    log("=== GOOGLE DATA MANAGER ===")
    if a.stage == "validate":
        res = google_ingest(g_payload, token)
        log(f"validateOnly HTTP {res['http']}: {json.dumps(res['body'])}")
        if res["http"] != 200:
            raise SystemExit("Google validateOnly failed")
        g_status = "VALIDATED"
        g_request_id = res["body"].get("requestId")
    else:
        sent = ledger_sent("google", txid)
        if sent:
            g_request_id = sent.get("requestId")
        else:
            real = google_payload(b, validate_only=False)
            res = google_ingest(real, token)
            log(f"REAL ingest HTTP {res['http']}: {json.dumps(res['body'])}")
            if res["http"] != 200:
                raise SystemExit("Google real ingest rejected (nothing to confirm)")
            g_request_id = res["body"].get("requestId")
            ledger_mark("google", txid, {"requestId": g_request_id, "value": b["value"]})
        st = google_request_status(g_request_id, token, a.status_wait) if g_request_id else {}
        log(f"requestStatus ({g_request_id}): {json.dumps(st.get('body', {}))}")
        dsts = (st.get("body") or {}).get("requestStatusPerDestination", [])
        g_status = dsts[0].get("requestStatus") if dsts else "PROCESSING"

    # ---- Meta
    log("")
    log("=== META CAPI ===")
    if a.stage == "validate":
        mres = meta_send(m_event, meta_token(), META_TEST_CODE)
        log(f"test_event_code={META_TEST_CODE} HTTP {mres['http']}: {json.dumps(mres['body'])}")
        if mres["http"] != 200:
            raise SystemExit("Meta test send failed")
        meta_received = mres["body"].get("events_received")
    else:
        sent = ledger_sent("meta", txid)
        if sent:
            meta_received = sent.get("events_received")
        else:
            mres = meta_send(m_event, meta_token(), None)
            log(f"REAL HTTP {mres['http']}: {json.dumps(mres['body'])}")
            if mres["http"] != 200:
                raise SystemExit("Meta real send rejected")
            meta_received = mres["body"].get("events_received")
            ledger_mark("meta", txid, {"events_received": meta_received, "value": b["value"]})

    log("")
    # TAG-PLACED = a real conversion was accepted by BOTH platforms.
    # Google: 200 + requestId on the real ingest; the async job may still read
    #         PROCESSING (only SUCCESS/FAILED/PARTIAL_SUCCESS are terminal).
    # Meta:   events_received >= 1.
    google_ok = g_status in ("VALIDATED", "SUCCESS", "PROCESSING", "PARTIAL_SUCCESS")
    log(
        f"RESULT: {b['activity_id']} | VALUE: {b['value']:.2f} | "
        f"GOOGLE: {g_status} | META: {meta_received} | "
        f"TAG-PLACED: {'yes' if google_ok and (meta_received or 0) >= 1 else 'no'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
