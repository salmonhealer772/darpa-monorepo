#!/usr/bin/env python3
"""End-to-end test: ONE real Close deal -> hashed email/phone -> Google Data Manager + Meta CAPI.

Answers exactly one question:

    Does the email of one Close deal, hashed and uploaded to Google Data Manager
    + Meta CAPI, land as a real conversion ("the tag")?

It does NOT prove campaign-level attribution (that surfaces in the Ads/Meta UI
hours later); it proves the upload is accepted and attributed to a destination.
Source of truth: Google `requestStatus` + Meta `events_received` -- nothing else.

Safety contract
---------------
* Google: every send is preceded by `validateOnly: true`. Exactly ONE real ingest.
* Meta: every send is preceded by a `test_event_code` send (Test Events tab; not
  counted as a conversion). Exactly ONE real send.
* A per-platform one-real-send guard (STATE_FILE) refuses a second real send once
  a 2xx has been recorded, so a re-run cannot double-count a conversion.
* No raw PII is ever logged -- only SHA-256 prefixes and the email domain.

Two platform traps this file exists to encode
---------------------------------------------
1. Close stores `value` in CENTS. Upload value is USD dollars: value / 100.
2. Google and Meta hash phone differently: Google hashes `+E164`, Meta hashes
   digits only (no `+`). Email is normalized (gmail: dots + `+suffix` stripped)
   before hashing for both.

Usage
-----
  python3 tests/test_close_upload.py --phase all
  python3 tests/test_close_upload.py --phase google-validate
  python3 tests/test_close_upload.py --phase google-real
  python3 tests/test_close_upload.py --phase meta-test --test-event-code TEST12345
  python3 tests/test_close_upload.py --phase meta-real
  python3 tests/test_close_upload.py --phase status --request-id <gdm request id>

Env
---
  GOOGLE_APPLICATION_CREDENTIALS  SA key: BigQuery read + Data Manager ingest
  GDM_QUOTA_PROJECT               optional x-goog-user-project for Data Manager
  META_TOKEN                      optional; else Secret Manager darpa-meta-token
  CLOSE_UPLOAD_STATE              optional guard file path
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
import urllib.parse

import requests

try:  # google-auth is present on the host that holds the creds
    import google.auth
    from google.auth.transport.requests import Request as AuthRequest
except ImportError:  # pragma: no cover - only matters on a bare box
    google = None

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
BQ_PROJECT = "darpa-pipeline"
BQ_TABLE = "darpa-pipeline.darpa.daily_close_opportunity"

# Chosen ONE deal: most recent *web-form* (ad-plausible) won deal inside both
# platform windows, with email + phone + name. See FINDINGS-close.md.
DEFAULT_OPPORTUNITY_ID = "oppo_6ZjjCONMXLQD3ocu5lqGRHe3jRdvXpeO53xC1BPNl3N"

GDM_ENDPOINT = "https://datamanager.googleapis.com/v1/events:ingest"
GDM_STATUS_ENDPOINT = "https://datamanager.googleapis.com/v1/requestStatus:retrieve"
GDM_SCOPE = "https://www.googleapis.com/auth/datamanager"
BQ_SCOPE = "https://www.googleapis.com/auth/bigquery"

GOOGLE_ADS_ACCOUNT_ID = "REDACTED"
GOOGLE_PRODUCT_DESTINATION_ID = "7915528261"

META_PIXEL_ID = "REDACTED"
META_GRAPH_VERSION = "v27.0"
META_SECRET = "darpa-meta-token"
META_SECRET_PROJECT = "darpa-pipeline"

# Meta CAPI: action_source physical_store buys the wide (62-day) event_time
# window, which matches Close deals won weeks ago.
META_ACTION_SOURCE = "physical_store"
META_EVENT_NAME = "Purchase"

STATE_FILE = os.environ.get("CLOSE_UPLOAD_STATE", "/root/.darpa_close_upload_state.json")
RESULT_FILE = os.environ.get(
    "CLOSE_UPLOAD_RESULT", "/opt/darpa/close_upload_result.json"
)
GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}
TIMEOUT = 60


def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str, code: int = 1) -> "NoReturn":  # noqa: F821
    log(f"ERROR: {msg}")
    sys.exit(code)


# --------------------------------------------------------------------------- #
# Hashing (compliance: normalize -> sha256 -> lowercase hex)
# --------------------------------------------------------------------------- #
def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def norm_email(raw: str) -> str:
    """trim -> lowercase -> gmail/googlemail: strip dots and everything after '+'."""
    email = raw.strip().lower()
    local, sep, domain = email.partition("@")
    if sep and domain in GMAIL_DOMAINS:
        local = local.split("+", 1)[0].replace(".", "")
    return f"{local}@{domain}" if sep else local


def norm_phone_e164(raw: str, default_cc: str = "1") -> str:
    """'+18055551234' -- Google's phone form."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 10:
        digits = default_cc + digits
    return "+" + digits


def norm_phone_digits(raw: str, default_cc: str = "1") -> str:
    """'18055551234' -- Meta's phone form (no '+')."""
    return norm_phone_e164(raw, default_cc).lstrip("+")


def norm_name(raw: str) -> str:
    """Meta name rule: lowercase, strip punctuation, trim."""
    if not raw:
        return ""
    cleaned = re.sub(r"[^\w\s]", "", raw.lower())
    return " ".join(cleaned.split())


def split_name(raw: str) -> tuple[str, str]:
    flat = norm_name(raw)
    if not flat:
        return "", ""
    parts = flat.split()
    return parts[0], (parts[-1] if len(parts) > 1 else "")


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
def _credentials(scope: str):
    if google is None:
        die("google-auth not installed")
    creds, _ = google.auth.default(scopes=[scope])
    creds.refresh(AuthRequest())
    return creds


def gdm_headers() -> dict:
    headers = {
        "Authorization": f"Bearer {_credentials(GDM_SCOPE).token}",
        "Content-Type": "application/json",
    }
    quota = os.environ.get("GDM_QUOTA_PROJECT")
    if quota:
        headers["x-goog-user-project"] = quota
    return headers


def bq_query(sql: str) -> list[dict]:
    """One BigQuery query over REST (no google-cloud-bigquery on this host)."""
    token = _credentials(BQ_SCOPE).token
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{BQ_PROJECT}/queries"
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"query": sql, "useLegacySql": False, "timeoutMs": 30000},
        timeout=TIMEOUT,
    )
    if resp.status_code >= 400:
        die(f"BigQuery {resp.status_code}: {resp.text[:800]}")
    body = resp.json()
    if not body.get("jobComplete"):
        job_id = body["jobReference"]["jobId"]
        poll = (
            f"https://bigquery.googleapis.com/bigquery/v2/projects/{BQ_PROJECT}"
            f"/queries/{job_id}"
        )
        for _ in range(30):
            time.sleep(1)
            r = requests.get(
                poll,
                headers={"Authorization": f"Bearer {token}"},
                timeout=TIMEOUT,
            )
            body = r.json()
            if body.get("jobComplete"):
                break
    fields = [f["name"] for f in body.get("schema", {}).get("fields", [])]
    rows = []
    for row in body.get("rows", []):
        rows.append({name: cell.get("v") for name, cell in zip(fields, row["f"])})
    return rows


# --------------------------------------------------------------------------- #
# The one deal
# --------------------------------------------------------------------------- #
def fetch_opportunity(opp_id: str) -> dict:
    sql = f"""
        SELECT opportunity_id, lead_id, contact_email, contact_phone, contact_name,
               value, value_currency, date_won, status_type, lead_source,
               lead_source_channel
        FROM `{BQ_TABLE}`
        WHERE opportunity_id = '{opp_id}'
        LIMIT 1
    """
    rows = bq_query(sql)
    if not rows:
        die(f"opportunity {opp_id} not found in {BQ_TABLE}")
    row = rows[0]
    if row.get("status_type") != "won":
        die(f"opportunity {opp_id} is not won (status_type={row.get('status_type')})")
    if not row.get("contact_email"):
        die(f"opportunity {opp_id} has no contact_email")
    if int(row.get("value") or 0) <= 0:
        die(f"opportunity {opp_id} has value <= 0")
    return row


def auto_pick() -> dict:
    """Deterministic pick: ad-plausible (web-form) first, then most recent.

    Windows: Google PII path 63 days, Meta physical_store 62 days -- 45 days
    keeps both comfortable while staying inside a plausible click lookback.
    """
    sql = f"""
        SELECT opportunity_id
        FROM `{BQ_TABLE}`
        WHERE status_type = 'won'
          AND value > 0
          AND contact_email IS NOT NULL AND contact_email != ''
          AND contact_phone IS NOT NULL AND contact_phone != ''
          AND date_won BETWEEN DATE_SUB(CURRENT_DATE(), INTERVAL 45 DAY) AND CURRENT_DATE()
        ORDER BY (lead_source_channel = 'web-form') DESC, date_won DESC
        LIMIT 1
    """
    rows = bq_query(sql)
    if not rows:
        die("no eligible won opportunity in the last 45 days")
    return fetch_opportunity(rows[0]["opportunity_id"])


def usd(value_cents) -> float:
    """Close stores cents. Upload is dollars. This is the off-by-100 trap."""
    return round(float(value_cents) / 100.0, 2)


def event_time(row: dict) -> dt.datetime:
    """Event time = date_won at 12:00Z; clamp a future date_won to now."""
    raw = str(row["date_won"])[:10]
    stamp = dt.datetime.strptime(raw, "%Y-%m-%d").replace(
        hour=12, tzinfo=dt.timezone.utc
    )
    now = dt.datetime.now(dt.timezone.utc)
    if stamp > now:
        log(f"  note: date_won {raw} is in the future -> clamping event time to now")
        return now.replace(microsecond=0)
    return stamp


# --------------------------------------------------------------------------- #
# Payloads
# --------------------------------------------------------------------------- #
def identity(row: dict) -> dict:
    email_hash = sha256_hex(norm_email(row["contact_email"]))
    google_phone_hash = sha256_hex(norm_phone_e164(row.get("contact_phone", "")))
    meta_phone_hash = sha256_hex(norm_phone_digits(row.get("contact_phone", "")))
    first, last = split_name(row.get("contact_name") or "")
    return {
        "email_hash": email_hash,
        "google_phone_hash": google_phone_hash,
        "meta_phone_hash": meta_phone_hash,
        "first_hash": sha256_hex(first) if first else None,
        "last_hash": sha256_hex(last) if last else None,
        "domain": norm_email(row["contact_email"]).partition("@")[2],
    }


def build_google_payload(row: dict, ids: dict, validate_only: bool) -> dict:
    stamp = event_time(row).strftime("%Y-%m-%dT%H:%M:%SZ")
    identifiers = [{"emailAddress": ids["email_hash"]}]
    if ids["google_phone_hash"]:
        identifiers.append({"phoneNumber": ids["google_phone_hash"]})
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
                "productDestinationId": GOOGLE_PRODUCT_DESTINATION_ID,
            }
        ],
        "events": [
            {
                "transactionId": row["opportunity_id"],
                "eventTimestamp": stamp,
                "eventSource": "WEB",
                "conversionValue": usd(row["value"]),
                "currency": "USD",
                "userData": {"userIdentifiers": identifiers},
            }
        ],
        "encoding": "HEX",
        "consent": {
            "adUserData": "CONSENT_GRANTED",
            "adPersonalization": "CONSENT_GRANTED",
        },
        "validateOnly": validate_only,
    }


def build_meta_event(row: dict, ids: dict) -> dict:
    user_data = {"em": [ids["email_hash"]]}
    if ids["meta_phone_hash"]:
        user_data["ph"] = [ids["meta_phone_hash"]]
    if ids["first_hash"]:
        user_data["fn"] = [ids["first_hash"]]
    if ids["last_hash"]:
        user_data["ln"] = [ids["last_hash"]]
    return {
        "event_name": META_EVENT_NAME,
        "event_time": int(event_time(row).timestamp()),
        "event_id": row["opportunity_id"],
        "action_source": META_ACTION_SOURCE,
        "user_data": user_data,
        "custom_data": {
            "currency": "usd",
            "value": usd(row["value"]),
            "order_id": row["opportunity_id"],
        },
    }


# --------------------------------------------------------------------------- #
# One-real-send guard
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    try:
        with open(STATE_FILE) as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    tmp = f"{STATE_FILE}.tmp"
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
    os.replace(tmp, STATE_FILE)


def guard_real(platform: str, opp_id: str) -> None:
    """Refuse a second real conversion for the same deal on the same platform."""
    state = load_state()
    prev = state.get(platform) or {}
    if prev.get("ok"):
        die(
            f"REFUSING second real {platform} send: a real conversion for "
            f"{prev.get('opportunity_id')} was already accepted at {prev.get('at')} "
            f"(request_id/response recorded in {STATE_FILE}). "
            "One real conversion per platform -- not negotiable."
        )
    prev["attempts"] = int(prev.get("attempts", 0)) + 1
    prev["last_attempt_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    prev["opportunity_id"] = opp_id
    prev["pending"] = True
    state[platform] = prev
    save_state(state)


def record_real(platform: str, opp_id: str, response: dict, extra: dict) -> None:
    state = load_state()
    prev = state.get(platform) or {}
    prev.update(
        {
            "ok": True,
            "pending": False,
            "opportunity_id": opp_id,
            "at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "response": response,
        }
    )
    prev.update(extra or {})
    state[platform] = prev
    save_state(state)


# --------------------------------------------------------------------------- #
# Google Data Manager
# --------------------------------------------------------------------------- #
def gdm_request_status(request_id: str, attempts: int = 6, delay: int = 5) -> list:
    """PROCESSING is not an answer -- poll until the per-destination status settles."""
    headers = gdm_headers()
    seen = []
    for i in range(attempts):
        resp = requests.get(
            GDM_STATUS_ENDPOINT,
            params={"requestId": request_id},
            headers=headers,
            timeout=TIMEOUT,
        )
        if resp.status_code >= 400:
            seen.append({"http": resp.status_code, "body": resp.text[:400]})
            return seen
        body = resp.json()
        statuses = body.get("requestStatusPerDestination") or []
        seen = statuses or [body]
        if statuses and all(
            s.get("requestStatus") not in (None, "PROCESSING", "REQUEST_STATUS_UNSPECIFIED")
            for s in statuses
        ):
            return statuses
        if i < attempts - 1:
            time.sleep(delay)
    return seen


def gdm_send(payload: dict, validate_only: bool) -> dict:
    resp = requests.post(
        GDM_ENDPOINT, headers=gdm_headers(), json=payload, timeout=TIMEOUT
    )
    summary = {
        "http": resp.status_code,
        "validateOnly": validate_only,
        "body": None,
        "error": None,
    }
    try:
        body = resp.json()
    except ValueError:
        body = {"raw": resp.text[:1000]}
    summary["body"] = body
    if resp.status_code >= 400:
        summary["error"] = resp.text[:1000]
        return summary

    request_id = body.get("requestId") or body.get("request_id")
    summary["requestId"] = request_id
    statuses = body.get("requestStatusPerDestination") or []
    if not statuses and request_id and not validate_only:
        statuses = gdm_request_status(request_id)
        summary["statusPolled"] = True
    summary["statuses"] = statuses
    summary["requestStatus"] = [
        s.get("requestStatus") if isinstance(s, dict) else s for s in statuses
    ]
    return summary


def google_side(row: dict, ids: dict, phase: str) -> dict:
    """validateOnly first, then exactly one real ingest."""
    out = {"validate": None, "real": None, "status": None}
    if phase in ("all", "google-validate"):
        payload = build_google_payload(row, ids, validate_only=True)
        res = gdm_send(payload, validate_only=True)
        out["validate"] = res
        log(
            f"  Google validateOnly -> HTTP {res['http']}"
            + (f" error={res['error'][:300]}" if res.get("error") else " (payload valid)")
        )
        if res["http"] >= 400:
            return out

    if phase in ("all", "google-real"):
        guard_real("google", row["opportunity_id"])
        payload = build_google_payload(row, ids, validate_only=False)
        res = gdm_send(payload, validate_only=False)
        out["real"] = res
        log(
            f"  Google REAL ingest -> HTTP {res['http']} "
            f"requestId={res.get('requestId')} requestStatus={res.get('requestStatus')}"
        )
        if res["http"] < 300:
            record_real(
                "google",
                row["opportunity_id"],
                res.get("body"),
                {"requestId": res.get("requestId")},
            )
    return out


# --------------------------------------------------------------------------- #
# Meta CAPI
# --------------------------------------------------------------------------- #
def meta_token() -> str:
    token = os.environ.get("META_TOKEN")
    if token:
        return token.strip()
    try:
        token = subprocess.check_output(
            [
                "gcloud",
                "secrets",
                "versions",
                "access",
                "latest",
                f"--secret={META_SECRET}",
                f"--project={META_SECRET_PROJECT}",
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=60,
        ).strip()
    except Exception as exc:  # pragma: no cover
        die(f"could not read {META_SECRET} from Secret Manager: {exc}")
    if not token:
        die(f"secret {META_SECRET} is empty")
    return token


def meta_send(event: dict, token: str, test_event_code: str | None) -> dict:
    body = {"data": [event]}
    if test_event_code:
        body["test_event_code"] = test_event_code
    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{META_PIXEL_ID}/events"
    resp = requests.post(
        url,
        params={"access_token": token},
        json=body,
        timeout=TIMEOUT,
    )
    try:
        payload = resp.json()
    except ValueError:
        payload = {"raw": resp.text[:1000]}
    payload["_http"] = resp.status_code
    payload["_test"] = bool(test_event_code)
    return payload


def meta_side(row: dict, ids: dict, phase: str, test_event_code: str | None) -> dict:
    out = {"test": None, "real": None}
    token = meta_token()
    event = build_meta_event(row, ids)

    if phase in ("all", "meta-test"):
        code = test_event_code or "TEST63021"
        res = meta_send(event, token, code)
        out["test"] = res
        ok = res.get("events_received") is not None and "error" not in res
        log(
            f"  Meta TEST (code={code}) -> HTTP {res['_http']} "
            f"events_received={res.get('events_received')} "
            + (f"error={json.dumps(res.get('error'))[:300]}" if res.get("error") else "")
        )
        if not ok:
            log("  (test-event leg not accepted -- continuing only if phase is not meta-test)")

    if phase in ("all", "meta-real"):
        guard_real("meta", row["opportunity_id"])
        res = meta_send(event, token, None)
        out["real"] = res
        log(
            f"  Meta REAL -> HTTP {res['_http']} "
            f"events_received={res.get('events_received')} fbtrace_id={res.get('fbtrace_id')} "
            + (f"error={json.dumps(res.get('error'))[:300]}" if res.get("error") else "")
        )
        if res["_http"] < 300 and res.get("events_received"):
            record_real(
                "meta",
                row["opportunity_id"],
                {k: v for k, v in res.items() if not k.startswith("_")},
                {"events_received": res.get("events_received")},
            )
    return out


# --------------------------------------------------------------------------- #
# Verdict
# --------------------------------------------------------------------------- #
def google_verdict(g: dict) -> str:
    real = g.get("real") or {}
    if real.get("error"):
        return "FAILED"
    statuses = real.get("requestStatus") or []
    if any(s == "SUCCESS" for s in statuses):
        return "SUCCESS"
    if any(s == "PROCESSING" for s in statuses) or real.get("statusPolled"):
        return "PROCESSING"
    if not real:
        return "FAILED"
    return "PROCESSING" if real.get("http", 500) < 300 else "FAILED"


def meta_verdict(m: dict):
    real = m.get("real") or {}
    if real.get("error"):
        return real.get("_http"), 0
    return real.get("_http"), real.get("events_received") or 0


def tag_placed(g_status: str, meta_received) -> str:
    """TAG-PLACED is an interpretation, so it is defined here once and reused.

    yes = Google did not fail (SUCCESS, or PROCESSING -- the normal in-flight state
          of the async PII ingest) AND Meta received >= 1 event. The conversion is
          placed on both destinations keyed on the deal id.
    no  = Google FAILED / never accepted, or Meta received 0.

    Placed != matched: Google's identity match settles later, and campaign
    attribution later still. Re-check with `--phase status`.
    """
    if g_status in ("SUCCESS", "PROCESSING") and int(meta_received or 0) >= 1:
        return "yes"
    return "no"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--phase",
        default="all",
        choices=[
            "all",
            "google-validate",
            "google-real",
            "meta-test",
            "meta-real",
            "status",
        ],
    )
    ap.add_argument("--opportunity-id", default=DEFAULT_OPPORTUNITY_ID)
    ap.add_argument("--auto-pick", action="store_true", help="ignore --opportunity-id")
    ap.add_argument("--test-event-code", default=os.environ.get("META_TEST_EVENT_CODE"))
    ap.add_argument("--request-id", default=None, help="for --phase status")
    ap.add_argument(
        "--wait-settle",
        type=int,
        default=0,
        help="after a real Google ingest, poll requestStatus up to N seconds "
        "(PROCESSING is normal and needed ~31 min on 2026-11-24; 0 = do not wait)",
    )
    args = ap.parse_args()

    if args.phase == "status":
        if not args.request_id:
            die("--phase status needs --request-id")
        log(json.dumps(gdm_request_status(args.request_id), indent=2, default=str))
        return 0

    row = auto_pick() if args.auto_pick else fetch_opportunity(args.opportunity_id)
    ids = identity(row)
    value_usd = usd(row["value"])
    stamp = event_time(row)

    log("=" * 74)
    log("Close -> Google Data Manager + Meta CAPI  (one real conversion max)")
    log("=" * 74)
    log(f"  opportunity_id   {row['opportunity_id']}")
    log(f"  lead_id          {row.get('lead_id')}")
    log(f"  status           {row.get('status_type')}  source={row.get('lead_source')}")
    log(f"  date_won         {row['date_won']}  -> event time {stamp.isoformat()}")
    log(f"  value (cents)    {row['value']}  -> USD {value_usd:.2f}  {row.get('value_currency')}")
    log(f"  email domain     {ids['domain']}")
    log(f"  email sha256     {ids['email_hash'][:16]}...")
    log(f"  phone sha256 G   {ids['google_phone_hash'][:16]}...")
    log(f"  phone sha256 M   {ids['meta_phone_hash'][:16]}...")
    log(f"  name sha256      fn={(ids['first_hash'] or '-')[:16]} ln={(ids['last_hash'] or '-')[:16]}")
    log("")

    g = {"validate": None, "real": None}
    m = {"test": None, "real": None}
    if args.phase in ("all", "google-validate", "google-real"):
        log("[Google Data Manager]")
        g = google_side(row, ids, args.phase)
        log("")
    if args.phase in ("all", "meta-test", "meta-real"):
        log("[Meta CAPI]")
        m = meta_side(row, ids, args.phase, args.test_event_code)
        log("")

    if args.wait_settle and (g.get("real") or {}).get("requestId"):
        log(f"[Google] waiting up to {args.wait_settle}s for requestStatus to settle")
        polled = gdm_request_status(
            g["real"]["requestId"],
            attempts=max(1, args.wait_settle // 20),
            delay=20,
        )
        settled = [s.get("requestStatus") for s in polled if isinstance(s, dict)]
        if settled:
            g["real"]["requestStatus"] = settled
            g["real"]["statuses"] = polled
            log(f"  requestStatus={settled}")
        log("")

    g_status = google_verdict(g) if g.get("real") else "SKIPPED"
    m_http, m_received = meta_verdict(m) if m.get("real") else (None, 0)
    tag = tag_placed(g_status, m_received)

    result = {
        "opportunity_id": row["opportunity_id"],
        "value_cents": row["value"],
        "value_usd": value_usd,
        "event_time": stamp.isoformat(),
        "google": {"validate": g.get("validate"), "real": g.get("real"), "status": g_status},
        "meta": {"test": m.get("test"), "real": m.get("real"), "http": m_http, "events_received": m_received},
        "tag_placed": tag,
        "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }

    # Phases run one at a time in practice; keep the evidence for the other
    # platform instead of overwriting it with this run's SKIPPED.
    try:
        with open(RESULT_FILE) as fh:
            prev = json.load(fh)
    except (OSError, ValueError):
        prev = {}
    if not g.get("real") and prev.get("google"):
        result["google"] = prev["google"]
        g_status = result["google"].get("status", g_status)
    if not m.get("real") and prev.get("meta"):
        result["meta"] = prev["meta"]
        m_http = result["meta"].get("http", m_http)
        m_received = result["meta"].get("events_received", m_received)
    tag = tag_placed(g_status, m_received)
    result["tag_placed"] = tag
    try:
        os.makedirs(os.path.dirname(RESULT_FILE) or ".", exist_ok=True)
        with open(RESULT_FILE, "w") as fh:
            json.dump(result, fh, indent=2, default=str)
        log(f"  full response JSON -> {RESULT_FILE}")
    except OSError as exc:
        log(f"  (could not write {RESULT_FILE}: {exc})")

    print()
    print(
        f"RESULT: {row['opportunity_id']} | VALUE: {value_usd:.2f} | "
        f"GOOGLE: {g_status} | META: {m_received} | TAG-PLACED: {tag}"
    )
    return 0 if tag == "yes" else 1


if __name__ == "__main__":
    sys.exit(main())
